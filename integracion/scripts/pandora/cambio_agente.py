#!/usr/bin/env python3
"""
cambio_agente.py — Actualiza un agente en Pandora FMS cuando cambia
el nombre, IP o grupo de un dispositivo en NetBox.

Uso desde webhook_dispatcher:
    from pandora.cambio_agente import actualizar_agente_pandora
    actualizar_agente_pandora(payload)

Uso manual:
    python -m scripts.pandora.cambio_agente --old-name srv01 --new-name srv01-new --ip 10.0.0.6
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import requests
from common.config import IntegrationConfig

logger = logging.getLogger("integracion.pandora.cambio_agente")


def _pandora_api_call(api_url, api_pass, user, password, op, op2="", params=None):
    """Llamada a la API de Pandora FMS."""
    query = {
        "op": op,
        "op2": op2,
        "apipass": api_pass,
        "user": user,
        "pass": password,
    }
    if params:
        query.update(params)
    try:
        resp = requests.get(api_url, params=query, timeout=30)
        resp.raise_for_status()
        text = resp.text.strip()
        if text.startswith("ERROR") or text.startswith("error"):
            logger.error("API Pandora respondió error: %s", text)
            return None
        return text
    except requests.RequestException as exc:
        logger.error("Error en la API de Pandora: %s", exc)
        return None


def _get_agent_id(cfg, hostname):
    """Obtiene el ID del agente por nombre."""
    result = _pandora_api_call(
        cfg.pandora_api_url, cfg.pandora_api_pass,
        cfg.pandora_user, cfg.pandora_password,
        op="get", op2="id_name_agent",
        params={"other": hostname}
    )
    if result and result.isdigit():
        return result
    return None


def actualizar_agente_pandora(payload, config=None):
    """
    Actualiza un agente en Pandora FMS a partir de un webhook de NetBox
    (modelo dcim.device, evento updated).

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

    agent_id = _get_agent_id(cfg, hostname)
    if not agent_id:
        logger.warning(
            "Agente %s no encontrado en Pandora, no se puede actualizar.",
            hostname
        )
        return False

    # Construir campos de actualización
    # Formato other: alias|ip|id_group|interval|id_os|...
    update_parts = []

    # Alias (nombre)
    if new_name and new_name != old_name:
        update_parts.append(new_name)
        logger.info("Renombrando agente %s → %s", old_name, new_name)
    else:
        update_parts.append("")  # No cambiar

    # IP
    new_primary_ip = postchange.get("primary_ip", {}) or postchange.get("primary_ip4", {})
    if new_primary_ip:
        new_ip_raw = new_primary_ip.get("address", "")
        new_ip = new_ip_raw.split("/")[0] if new_ip_raw else ""
        update_parts.append(new_ip)
    else:
        update_parts.append("")

    # Resto de campos vacíos (no cambiar)
    # id_group|interval|id_os|description|...
    for _ in range(10):
        update_parts.append("")

    other_str = "|".join(update_parts)

    result = _pandora_api_call(
        cfg.pandora_api_url, cfg.pandora_api_pass,
        cfg.pandora_user, cfg.pandora_password,
        op="set", op2="update_agent",
        params={
            "id": agent_id,
            "other": other_str,
            "other_mode": "url_encode_separator_|",
        }
    )

    if result is not None:
        logger.info("Agente actualizado en Pandora: id=%s", agent_id)
        return True

    logger.error("Error al actualizar agente %s.", hostname)
    return False


def main():
    parser = argparse.ArgumentParser(description="Actualizar agente en Pandora FMS")
    parser.add_argument("--old-name", required=True, help="Nombre actual")
    parser.add_argument("--new-name", help="Nuevo nombre (si cambió)")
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
    ok = actualizar_agente_pandora(payload, cfg)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
