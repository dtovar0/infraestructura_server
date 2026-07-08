#!/usr/bin/env python3
"""
cambio_device.py — Actualiza un device en Cacti cuando cambia el nombre,
IP u otros datos de un dispositivo en NetBox.

Uso desde webhook_dispatcher:
    from cacti.cambio_device import actualizar_device_cacti
    actualizar_device_cacti(payload)

Uso manual:
    python -m scripts.cacti.cambio_device --old-name srv01 --new-name srv01-new --ip 10.0.0.6
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import requests
from common.config import IntegrationConfig

logger = logging.getLogger("integracion.cacti.cambio_device")


def _cacti_api_call(cacti_url, user, password, endpoint, method="GET", data=None):
    """Llamada a la API REST de Cacti."""
    url = f"{cacti_url}/{endpoint}"
    auth = (user, password)
    try:
        if method == "GET":
            resp = requests.get(url, auth=auth, timeout=30)
        else:
            resp = requests.post(url, auth=auth, json=data, timeout=30)
        resp.raise_for_status()
        return resp.json() if resp.text.strip() else {}
    except requests.RequestException as exc:
        logger.debug("API Cacti: %s", exc)
        return None


def _find_device(cfg, hostname):
    """Busca un device en Cacti por nombre."""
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


def actualizar_device_cacti(payload, config=None):
    """
    Actualiza un device en Cacti a partir de un webhook de NetBox.

    Args:
        payload: dict con snapshots.prechange y data.
        config: IntegrationConfig opcional.

    Returns:
        True si la actualización fue exitosa.
    """
    cfg = config or IntegrationConfig()

    snapshots = payload.get("snapshots", {})
    prechange = snapshots.get("prechange", {}) if snapshots else {}
    postchange = payload.get("data", {})

    old_name = prechange.get("name", "")
    new_name = postchange.get("name", "")
    hostname = old_name or new_name

    if not hostname:
        logger.warning("Payload sin nombre de dispositivo, ignorando.")
        return False

    device = _find_device(cfg, hostname)
    if not device:
        logger.warning("Device %s no encontrado en Cacti.", hostname)
        return False

    device_id = device.get("id", "")
    update_data = {}

    # Actualizar descripción si cambió el nombre
    if new_name and new_name != old_name:
        update_data["description"] = new_name
        logger.info("Renombrando device %s → %s", old_name, new_name)

    # Actualizar IP si cambió
    new_primary_ip = postchange.get("primary_ip", {}) or postchange.get("primary_ip4", {})
    if new_primary_ip:
        new_ip_raw = new_primary_ip.get("address", "")
        new_ip = new_ip_raw.split("/")[0] if new_ip_raw else ""
        if new_ip and new_ip != device.get("hostname", ""):
            update_data["hostname"] = new_ip
            logger.info("IP actualizada: %s → %s", device.get("hostname", "?"), new_ip)

    if not update_data:
        logger.info("No hay cambios relevantes para device %s.", hostname)
        return True

    result = _cacti_api_call(
        cfg.cacti_url, cfg.cacti_user, cfg.cacti_password,
        f"api/v0/devices/{device_id}", method="POST",
        data=update_data
    )

    if result is not None:
        logger.info("Device actualizado en Cacti: id=%s", device_id)
        return True

    logger.error("Error al actualizar device %s en Cacti.", hostname)
    return False


def main():
    parser = argparse.ArgumentParser(description="Actualizar device en Cacti")
    parser.add_argument("--old-name", required=True, help="Nombre actual")
    parser.add_argument("--new-name", help="Nuevo nombre")
    parser.add_argument("--ip", help="Nueva IP")
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)

    payload = {
        "snapshots": {"prechange": {"name": args.old_name}},
        "data": {
            "name": args.new_name or args.old_name,
            "primary_ip4": {"address": args.ip} if args.ip else None,
        },
    }
    ok = actualizar_device_cacti(payload, cfg)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
