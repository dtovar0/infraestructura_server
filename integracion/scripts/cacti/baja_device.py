#!/usr/bin/env python3
"""
baja_device.py — Deshabilita o elimina un device en Cacti cuando un
dispositivo pasa a status decommissioning/offline en NetBox.

Uso desde webhook_dispatcher:
    from cacti.baja_device import baja_device_cacti
    baja_device_cacti(payload)

Uso manual:
    python -m scripts.cacti.baja_device --name servidor01 --action disable
"""

import argparse
import logging
import subprocess
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import requests
from common.config import IntegrationConfig

logger = logging.getLogger("integracion.cacti.baja_device")


def _cacti_api_call(cacti_url, user, password, endpoint, method="GET", data=None):
    """Llamada a la API REST de Cacti."""
    url = f"{cacti_url}/{endpoint}"
    auth = (user, password)
    try:
        if method == "GET":
            resp = requests.get(url, auth=auth, timeout=30)
        elif method == "DELETE":
            resp = requests.delete(url, auth=auth, timeout=30)
        else:
            resp = requests.post(url, auth=auth, json=data, timeout=30)
        resp.raise_for_status()
        return resp.json() if resp.text.strip() else {}
    except requests.RequestException as exc:
        logger.debug("API REST de Cacti: %s", exc)
        return None


def _find_device(cfg, hostname):
    """Busca un device en Cacti por nombre o descripción."""
    result = _cacti_api_call(
        cfg.cacti_url, cfg.cacti_user, cfg.cacti_password,
        "api/v0/devices"
    )
    if result is None:
        return None
    devices = result if isinstance(result, list) else result.get("data", [])
    for dev in devices:
        if dev.get("description", "") == hostname or dev.get("hostname", "") == hostname:
            return dev
    return None


def _cli_remove_device(cli_path, device_id):
    """Elimina un device usando el CLI de Cacti."""
    cmd = [
        "php", os.path.join(cli_path, "remove_device.php"),
        "--device-id", str(device_id),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode == 0:
            logger.info("Device eliminado vía CLI: %s", result.stdout.strip())
            return True
        logger.error("Error CLI remove_device: %s", result.stderr.strip())
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        logger.error("Error CLI: %s", exc)
    return False


def baja_device_cacti(payload, config=None, action="disable"):
    """
    Deshabilita o elimina un device en Cacti.

    Args:
        payload: dict con los datos del webhook.
        config: IntegrationConfig opcional.
        action: 'disable' o 'delete'.

    Returns:
        True si la operación fue exitosa.
    """
    cfg = config or IntegrationConfig()

    data = payload.get("data", {})
    snapshots = payload.get("snapshots", {})
    prechange = snapshots.get("prechange", {}) if snapshots else {}
    effective = data if data.get("name") else prechange

    hostname = effective.get("name", "")
    if not hostname:
        logger.warning("Payload sin nombre de dispositivo, ignorando.")
        return False

    # Si es update, verificar status
    event = payload.get("event", "")
    if event == "updated":
        status = data.get("status", {})
        status_value = status.get("value", "") if isinstance(status, dict) else status
        if status_value not in ("decommissioning", "offline"):
            logger.info("Status '%s' no requiere baja.", status_value)
            return True

    device = _find_device(cfg, hostname)
    if not device:
        logger.info("Device %s no encontrado en Cacti, nada que hacer.", hostname)
        return True

    device_id = device.get("id", "")

    if action == "delete":
        # Intentar API primero
        result = _cacti_api_call(
            cfg.cacti_url, cfg.cacti_user, cfg.cacti_password,
            f"api/v0/devices/{device_id}", method="DELETE"
        )
        if result is not None:
            logger.info("Device %s eliminado de Cacti (id=%s).", hostname, device_id)
            return True
        # Fallback CLI
        return _cli_remove_device(cfg.cacti_cli_path, device_id)
    else:
        # Deshabilitar: poner disabled=on
        result = _cacti_api_call(
            cfg.cacti_url, cfg.cacti_user, cfg.cacti_password,
            f"api/v0/devices/{device_id}", method="POST",
            data={"disabled": "on"}
        )
        if result is not None:
            logger.info("Device %s deshabilitado en Cacti (id=%s).", hostname, device_id)
            return True
        logger.error("Error al deshabilitar device %s.", hostname)
        return False


def main():
    parser = argparse.ArgumentParser(description="Dar de baja device en Cacti")
    parser.add_argument("--name", required=True, help="Nombre del device")
    parser.add_argument(
        "--action", choices=["disable", "delete"], default="disable",
        help="Acción: disable (default) o delete"
    )
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)

    payload = {"data": {"name": args.name}}
    ok = baja_device_cacti(payload, cfg, args.action)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
