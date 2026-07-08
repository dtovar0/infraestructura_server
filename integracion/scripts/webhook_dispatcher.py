#!/usr/bin/env python3
"""
webhook_dispatcher.py — Servicio Flask que recibe webhooks HTTP POST de NetBox
y ejecuta los scripts correspondientes de PowerDNS y el sistema de monitoreo
activo (Zabbix, Pandora FMS o Cacti).

Funcionamiento:
  1. NetBox envía un POST con el payload JSON del evento.
  2. El dispatcher parsea el modelo, evento y datos.
  3. Según el modelo y evento, invoca las funciones correspondientes.
  4. Logging centralizado a stdout + archivo.

Uso:
    python -m scripts.webhook_dispatcher
    # o como servicio systemd (ver integracion/README.md)
"""

import json
import logging
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))
from flask import Flask, request, jsonify
from common.config import IntegrationConfig

# Importar scripts de cada subsistema
from powerdns.alta_dns import crear_registro_dns
from powerdns.baja_dns import eliminar_registro_dns
from powerdns.cambio_dns import actualizar_registro_dns

from zabbix.alta_host import crear_host_zabbix
from zabbix.baja_host import baja_host_zabbix
from zabbix.cambio_host import actualizar_host_zabbix
from zabbix.mantenimiento import gestionar_mantenimiento_zabbix

from pandora.alta_agente import crear_agente_pandora
from pandora.baja_agente import baja_agente_pandora
from pandora.cambio_agente import actualizar_agente_pandora
from pandora.mantenimiento import gestionar_mantenimiento_pandora

from cacti.alta_device import crear_device_cacti
from cacti.baja_device import baja_device_cacti
from cacti.cambio_device import actualizar_device_cacti

# Configurar logging
LOG_DIR = os.path.join(os.path.dirname(__file__), os.pardir, "logs")
os.makedirs(LOG_DIR, exist_ok=True)
LOG_FILE = os.path.join(LOG_DIR, "dispatcher.log")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_FILE),
    ],
)
logger = logging.getLogger("integracion.dispatcher")

app = Flask(__name__)
cfg = IntegrationConfig()

# Mapeo de funciones de monitoreo por sistema y evento
MONITORING_HANDLERS = {
    "zabbix": {
        "device_created": crear_host_zabbix,
        "device_updated": actualizar_host_zabbix,
        "device_deleted": baja_host_zabbix,
        "device_status_decommissioning": baja_host_zabbix,
        "device_status_offline": baja_host_zabbix,
        "device_status_planned": gestionar_mantenimiento_zabbix,
        "device_status_staged": gestionar_mantenimiento_zabbix,
        "device_status_active": gestionar_mantenimiento_zabbix,
    },
    "pandora": {
        "device_created": crear_agente_pandora,
        "device_updated": actualizar_agente_pandora,
        "device_deleted": baja_agente_pandora,
        "device_status_decommissioning": baja_agente_pandora,
        "device_status_offline": baja_agente_pandora,
        "device_status_planned": gestionar_mantenimiento_pandora,
        "device_status_staged": gestionar_mantenimiento_pandora,
        "device_status_active": gestionar_mantenimiento_pandora,
    },
    "cacti": {
        "device_created": crear_device_cacti,
        "device_updated": actualizar_device_cacti,
        "device_deleted": baja_device_cacti,
        "device_status_decommissioning": baja_device_cacti,
        "device_status_offline": baja_device_cacti,
    },
}

# Mapeo de funciones de DNS por evento
DNS_HANDLERS = {
    "ip_created": crear_registro_dns,
    "ip_updated": actualizar_registro_dns,
    "ip_deleted": eliminar_registro_dns,
}


def _determine_model_event(payload):
    """
    Determina el modelo y evento a partir del payload de NetBox.

    NetBox envía:
    {
        "event": "created|updated|deleted",
        "model": "device|ipaddress|...",
        "data": { ... },
        "snapshots": { "prechange": {...}, "postchange": {...} }
    }
    """
    event = payload.get("event", "")
    model = payload.get("model", "")

    # Normalizar modelo
    model_map = {
        "device": "device",
        "dcim.device": "device",
        "ipaddress": "ip",
        "ip_address": "ip",
        "ipam.ipaddress": "ip",
    }
    normalized_model = model_map.get(model.lower(), model.lower())

    return normalized_model, event


def _get_device_status(payload):
    """Extrae el status del dispositivo del payload."""
    data = payload.get("data", {})
    status = data.get("status", {})
    if isinstance(status, dict):
        return status.get("value", "")
    return str(status)


@app.route("/webhook", methods=["POST"])
def handle_webhook():
    """Endpoint principal que recibe los webhooks de NetBox."""
    try:
        payload = request.get_json(force=True)
    except Exception:
        logger.error("Payload no es JSON válido.")
        return jsonify({"error": "Invalid JSON"}), 400

    model, event = _determine_model_event(payload)
    logger.info(
        "Webhook recibido: model=%s, event=%s, timestamp=%s",
        model, event, datetime.now().isoformat()
    )
    logger.debug("Payload: %s", json.dumps(payload, indent=2, default=str))

    results = {"dns": None, "monitoring": None}
    errors = []

    # --- Procesar DNS (solo para IPs) ---
    if model == "ip":
        handler_key = f"ip_{event}"
        handler = DNS_HANDLERS.get(handler_key)
        if handler:
            try:
                result = handler(payload, cfg)
                results["dns"] = "ok" if result else "failed"
                if not result:
                    errors.append(f"DNS handler {handler_key} falló")
                logger.info("DNS [%s]: %s", handler_key, results["dns"])
            except Exception as exc:
                results["dns"] = "error"
                errors.append(f"DNS error: {exc}")
                logger.error("Error en DNS handler %s: %s", handler_key, exc)
        else:
            logger.debug("Sin handler DNS para: %s", handler_key)

    # --- Procesar Monitoreo (solo para devices) ---
    if model == "device":
        mon_system = cfg.monitoring_system
        handlers = MONITORING_HANDLERS.get(mon_system, {})

        # Determinar handler key
        status = _get_device_status(payload)
        handler_key = f"device_{event}"

        # Para updates, verificar si es un cambio de status especial
        if event == "updated" and status in ("decommissioning", "offline", "planned", "staged", "active"):
            status_key = f"device_status_{status}"
            if status_key in handlers:
                handler_key = status_key

        handler = handlers.get(handler_key)
        if handler:
            try:
                result = handler(payload, cfg)
                results["monitoring"] = "ok" if result else "failed"
                if not result:
                    errors.append(f"Monitoring handler {handler_key} falló")
                logger.info(
                    "Monitoreo [%s/%s]: %s",
                    mon_system, handler_key, results["monitoring"]
                )
            except Exception as exc:
                results["monitoring"] = "error"
                errors.append(f"Monitoring error: {exc}")
                logger.error(
                    "Error en handler %s/%s: %s",
                    mon_system, handler_key, exc
                )
        else:
            logger.debug(
                "Sin handler de monitoreo para: %s/%s",
                mon_system, handler_key
            )

    # Responder
    status_code = 200 if not errors else 207  # 207 = Multi-Status
    response = {
        "status": "ok" if not errors else "partial",
        "model": model,
        "event": event,
        "results": results,
    }
    if errors:
        response["errors"] = errors

    return jsonify(response), status_code


@app.route("/health", methods=["GET"])
def health():
    """Endpoint de health check."""
    return jsonify({
        "status": "ok",
        "monitoring_system": cfg.monitoring_system,
        "timestamp": datetime.now().isoformat(),
    })


@app.route("/", methods=["GET"])
def index():
    """Página informativa."""
    return jsonify({
        "service": "NetBox Integration Dispatcher",
        "version": "1.0.0",
        "endpoints": {
            "POST /webhook": "Recibe webhooks de NetBox",
            "GET /health": "Health check",
        },
        "monitoring_system": cfg.monitoring_system,
    })


def main():
    """Inicia el servidor Flask."""
    logger.info(
        "Iniciando dispatcher en %s:%d (monitoreo: %s)",
        cfg.dispatcher_bind, cfg.dispatcher_port, cfg.monitoring_system
    )
    app.run(
        host=cfg.dispatcher_bind,
        port=cfg.dispatcher_port,
        debug=False,
    )


if __name__ == "__main__":
    main()
