#!/usr/bin/env python3
"""
alta_device.py — Crea un device en Cacti cuando se da de alta un dispositivo
con status=active en NetBox.

Cacti utiliza su CLI (add_device.php) para agregar dispositivos programáticamente.
También soporta la API REST (Cacti 1.2.24+).

Uso desde webhook_dispatcher:
    from cacti.alta_device import crear_device_cacti
    crear_device_cacti(payload)

Uso manual:
    python -m scripts.cacti.alta_device --name servidor01 --ip 10.0.0.5
"""

import argparse
import logging
import subprocess
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import requests
from common.config import IntegrationConfig

logger = logging.getLogger("integracion.cacti.alta_device")


def _cacti_api_call(cacti_url, user, password, endpoint, method="GET", data=None):
    """
    Llamada a la API REST de Cacti (si está disponible, 1.2.24+).
    Retorna la respuesta JSON o None.
    """
    url = f"{cacti_url}/{endpoint}"
    auth = (user, password)
    try:
        if method == "GET":
            resp = requests.get(url, auth=auth, timeout=30)
        else:
            resp = requests.post(url, auth=auth, json=data, timeout=30)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as exc:
        logger.debug("API REST de Cacti no disponible: %s", exc)
        return None


def _cacti_cli_add_device(cli_path, hostname, ip_str, description=""):
    """
    Agrega un dispositivo usando el CLI de Cacti (add_device.php).
    Requiere acceso al servidor donde corre Cacti.
    """
    cmd = [
        "php", os.path.join(cli_path, "add_device.php"),
        "--description", description or hostname,
        "--ip", ip_str,
        "--template", "0",        # Template genérico
        "--community", "public",  # SNMP community por defecto
        "--version", "2",         # SNMP v2c
        "--avail", "snmp",        # Método de disponibilidad
    ]

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60
        )
        if result.returncode == 0:
            logger.info("Device creado vía CLI: %s", result.stdout.strip())
            # Intentar extraer el ID del output
            for line in result.stdout.strip().split("\n"):
                if "Success" in line or "device-id" in line.lower():
                    parts = line.split(":")
                    if len(parts) > 1 and parts[-1].strip().isdigit():
                        return parts[-1].strip()
            return "OK"
        logger.error("Error CLI add_device: %s", result.stderr.strip())
        return None
    except FileNotFoundError:
        logger.error(
            "CLI de Cacti no encontrado en %s. "
            "¿El script se ejecuta en el servidor de Cacti?",
            cli_path
        )
        return None
    except subprocess.TimeoutExpired:
        logger.error("Timeout al ejecutar add_device.php")
        return None


def crear_device_cacti(payload, config=None):
    """
    Crea un device en Cacti a partir de un webhook de NetBox.

    Intenta primero la API REST; si no está disponible, usa el CLI.

    Args:
        payload: dict con los datos del webhook.
        config: IntegrationConfig opcional.

    Returns:
        str device_id si se creó, o None.
    """
    cfg = config or IntegrationConfig()

    data = payload.get("data", payload)
    hostname = data.get("name", "")
    if not hostname:
        logger.warning("Payload sin nombre de dispositivo, ignorando.")
        return None

    primary_ip = data.get("primary_ip", {}) or data.get("primary_ip4", {})
    ip_str = ""
    if primary_ip:
        ip_raw = primary_ip.get("address", "")
        ip_str = ip_raw.split("/")[0] if ip_raw else ""
    if not ip_str:
        logger.warning(
            "Dispositivo %s sin IP primaria, no se puede agregar a Cacti.",
            hostname
        )
        return None

    site = data.get("site", {})
    site_name = site.get("name", "") if site else ""
    description = f"{hostname} ({site_name})" if site_name else hostname

    # Intentar vía API REST primero
    api_result = _cacti_api_call(
        cfg.cacti_url, cfg.cacti_user, cfg.cacti_password,
        "api/v0/devices", method="GET"
    )

    if api_result is not None:
        # API disponible: verificar si ya existe
        devices = api_result if isinstance(api_result, list) else api_result.get("data", [])
        for dev in devices:
            if dev.get("hostname", "") == ip_str or dev.get("description", "") == hostname:
                logger.info(
                    "Device %s ya existe en Cacti (id=%s).",
                    hostname, dev.get("id", "?")
                )
                return str(dev.get("id", ""))

        # Crear vía API
        new_device = _cacti_api_call(
            cfg.cacti_url, cfg.cacti_user, cfg.cacti_password,
            "api/v0/devices", method="POST",
            data={
                "description": description,
                "hostname": ip_str,
                "host_template_id": 0,
                "snmp_community": "public",
                "snmp_version": 2,
                "availability_method": 1,
            }
        )
        if new_device:
            dev_id = new_device.get("id", new_device.get("data", {}).get("id", "?"))
            logger.info("Device creado en Cacti vía API: %s (id=%s)", hostname, dev_id)
            return str(dev_id)

    # Fallback: CLI
    logger.info("Usando CLI de Cacti para crear device %s...", hostname)
    result = _cacti_cli_add_device(cfg.cacti_cli_path, hostname, ip_str, description)
    return result


def main():
    parser = argparse.ArgumentParser(description="Crear device en Cacti")
    parser.add_argument("--name", required=True, help="Nombre del device")
    parser.add_argument("--ip", required=True, help="IP del device")
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)

    payload = {
        "data": {
            "name": args.name,
            "primary_ip4": {"address": args.ip},
        }
    }
    dev_id = crear_device_cacti(payload, cfg)
    if dev_id:
        print(f"Device creado: id={dev_id}")
    sys.exit(0 if dev_id else 1)


if __name__ == "__main__":
    main()
