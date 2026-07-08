#!/usr/bin/env python3
"""
baja_agente.py — Deshabilita o elimina un agente en Pandora FMS cuando
un dispositivo pasa a status decommissioning/offline en NetBox.

Uso desde webhook_dispatcher:
    from pandora.baja_agente import baja_agente_pandora
    baja_agente_pandora(payload)

Uso manual:
    python -m scripts.pandora.baja_agente --name servidor01 --action disable
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import requests
from common.config import IntegrationConfig

logger = logging.getLogger("integracion.pandora.baja_agente")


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
    # Intentar con alias
    result = _pandora_api_call(
        cfg.pandora_api_url, cfg.pandora_api_pass,
        cfg.pandora_user, cfg.pandora_password,
        op="get", op2="agent_name_by_alias",
        params={"other": hostname}
    )
    if result and ";" in result:
        parts = result.split(";")
        if parts[0].isdigit():
            return parts[0]
    return None


def baja_agente_pandora(payload, config=None, action="disable"):
    """
    Deshabilita o elimina un agente en Pandora FMS.

    Args:
        payload: dict con los datos del webhook de NetBox.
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
            logger.info(
                "Status '%s' no requiere baja del agente %s.",
                status_value, hostname
            )
            return True

    agent_id = _get_agent_id(cfg, hostname)
    if not agent_id:
        logger.info("Agente %s no encontrado en Pandora, nada que hacer.", hostname)
        return True

    if action == "delete":
        result = _pandora_api_call(
            cfg.pandora_api_url, cfg.pandora_api_pass,
            cfg.pandora_user, cfg.pandora_password,
            op="set", op2="delete_agent",
            params={"id": agent_id}
        )
        if result is not None:
            logger.info("Agente %s eliminado de Pandora (id=%s).", hostname, agent_id)
            return True
    else:
        # Deshabilitar: poner en modo disabled
        result = _pandora_api_call(
            cfg.pandora_api_url, cfg.pandora_api_pass,
            cfg.pandora_user, cfg.pandora_password,
            op="set", op2="update_agent",
            params={
                "id": agent_id,
                "other": "||||||||1|||||",  # disabled=1
                "other_mode": "url_encode_separator_|",
            }
        )
        if result is not None:
            logger.info("Agente %s deshabilitado en Pandora (id=%s).", hostname, agent_id)
            return True

    logger.error("Error al dar de baja agente %s.", hostname)
    return False


def main():
    parser = argparse.ArgumentParser(description="Dar de baja agente en Pandora FMS")
    parser.add_argument("--name", required=True, help="Nombre del agente")
    parser.add_argument(
        "--action", choices=["disable", "delete"], default="disable",
        help="Acción: disable (default) o delete"
    )
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)

    payload = {"data": {"name": args.name}}
    ok = baja_agente_pandora(payload, cfg, args.action)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
