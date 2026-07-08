#!/usr/bin/env python3
"""
mantenimiento.py — Crea o elimina una ventana de mantenimiento en Zabbix
cuando un dispositivo pasa a status planned/staged en NetBox.

Uso desde webhook_dispatcher:
    from zabbix.mantenimiento import gestionar_mantenimiento_zabbix
    gestionar_mantenimiento_zabbix(payload)

Uso manual:
    python -m scripts.zabbix.mantenimiento --name servidor01 --action create --hours 4
"""

import argparse
import logging
import time
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
from pyzabbix import ZabbixAPI, ZabbixAPIException
from common.config import IntegrationConfig

logger = logging.getLogger("integracion.zabbix.mantenimiento")

# Duración por defecto de la ventana de mantenimiento (en horas)
DEFAULT_MAINTENANCE_HOURS = 24


def gestionar_mantenimiento_zabbix(payload, config=None):
    """
    Crea o elimina ventana de mantenimiento en Zabbix según el status
    del dispositivo en NetBox.

    - planned/staged → crear mantenimiento
    - active → eliminar mantenimiento (si existía)

    Args:
        payload: dict con los datos del webhook.
        config: IntegrationConfig opcional.

    Returns:
        True si la operación fue exitosa.
    """
    cfg = config or IntegrationConfig()

    data = payload.get("data", payload)
    hostname = data.get("name", "")
    if not hostname:
        logger.warning("Payload sin nombre de dispositivo, ignorando.")
        return False

    status = data.get("status", {})
    status_value = status.get("value", "") if isinstance(status, dict) else status

    try:
        zapi = ZabbixAPI(cfg.zabbix_api_url)
        zapi.login(cfg.zabbix_user, cfg.zabbix_password)
    except ZabbixAPIException as exc:
        logger.error("Error de autenticación con Zabbix: %s", exc)
        return False

    maintenance_name = f"NetBox-Maintenance-{hostname}"

    try:
        # Buscar host
        hosts = zapi.host.get(filter={"host": hostname}, output=["hostid"])
        if not hosts:
            logger.warning("Host %s no encontrado en Zabbix.", hostname)
            return False
        hostid = hosts[0]["hostid"]

        # Buscar mantenimiento existente
        existing = zapi.maintenance.get(
            filter={"name": maintenance_name},
            output=["maintenanceid"]
        )

        if status_value in ("planned", "staged"):
            # Crear ventana de mantenimiento
            if existing:
                logger.info(
                    "Mantenimiento '%s' ya existe (id=%s).",
                    maintenance_name, existing[0]["maintenanceid"]
                )
                return True

            now = int(time.time())
            until = now + (DEFAULT_MAINTENANCE_HOURS * 3600)

            result = zapi.maintenance.create(
                name=maintenance_name,
                active_since=now,
                active_till=until,
                hostids=[hostid],
                timeperiods=[{
                    "timeperiod_type": 0,  # One-time
                    "start_date": now,
                    "period": DEFAULT_MAINTENANCE_HOURS * 3600,
                }],
                maintenance_type=0,  # Con recolección de datos
                description=f"Mantenimiento automático desde NetBox (status={status_value})",
            )
            mid = result["maintenanceids"][0]
            logger.info(
                "Ventana de mantenimiento creada: %s (id=%s, %dh).",
                maintenance_name, mid, DEFAULT_MAINTENANCE_HOURS
            )
            return True

        elif status_value == "active":
            # Eliminar mantenimiento si existe
            if existing:
                zapi.maintenance.delete(existing[0]["maintenanceid"])
                logger.info("Mantenimiento '%s' eliminado.", maintenance_name)
            else:
                logger.info("No había mantenimiento para %s.", hostname)
            return True

        else:
            logger.info(
                "Status '%s' no requiere acción de mantenimiento.", status_value
            )
            return True

    except ZabbixAPIException as exc:
        logger.error("Error en mantenimiento de %s: %s", hostname, exc)
        return False


def main():
    parser = argparse.ArgumentParser(description="Gestionar mantenimiento en Zabbix")
    parser.add_argument("--name", required=True, help="Nombre del host")
    parser.add_argument(
        "--action", choices=["create", "remove"], default="create",
        help="Acción: create (default) o remove"
    )
    parser.add_argument(
        "--hours", type=int, default=DEFAULT_MAINTENANCE_HOURS,
        help=f"Duración en horas (default: {DEFAULT_MAINTENANCE_HOURS})"
    )
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)

    status_value = "planned" if args.action == "create" else "active"
    payload = {
        "data": {
            "name": args.name,
            "status": {"value": status_value},
        }
    }
    ok = gestionar_mantenimiento_zabbix(payload, cfg)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
