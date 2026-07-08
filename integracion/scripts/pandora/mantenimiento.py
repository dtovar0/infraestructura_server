#!/usr/bin/env python3
"""
mantenimiento.py — Activa o desactiva el modo silencioso de un agente
en Pandora FMS cuando un dispositivo pasa a status planned/staged en NetBox.

Uso desde webhook_dispatcher:
    from pandora.mantenimiento import gestionar_mantenimiento_pandora
    gestionar_mantenimiento_pandora(payload)

Uso manual:
    python -m scripts.pandora.mantenimiento --name servidor01 --action silence
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import requests
from common.config import IntegrationConfig

logger = logging.getLogger("integracion.pandora.mantenimiento")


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


def gestionar_mantenimiento_pandora(payload, config=None):
    """
    Activa/desactiva modo silencioso en Pandora FMS según el status del
    dispositivo en NetBox.

    - planned/staged → activar modo silencioso (quiet=1)
    - active → desactivar modo silencioso (quiet=0)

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

    agent_id = _get_agent_id(cfg, hostname)
    if not agent_id:
        logger.warning("Agente %s no encontrado en Pandora.", hostname)
        return False

    if status_value in ("planned", "staged"):
        # Activar modo silencioso
        # En Pandora, el campo quiet=1 silencia las alertas del agente
        result = _pandora_api_call(
            cfg.pandora_api_url, cfg.pandora_api_pass,
            cfg.pandora_user, cfg.pandora_password,
            op="set", op2="update_agent",
            params={
                "id": agent_id,
                "other": "||||||||||1||",  # quiet=1 (posición 10)
                "other_mode": "url_encode_separator_|",
            }
        )
        if result is not None:
            logger.info(
                "Modo silencioso ACTIVADO para agente %s (id=%s).",
                hostname, agent_id
            )
            return True

    elif status_value == "active":
        # Desactivar modo silencioso
        result = _pandora_api_call(
            cfg.pandora_api_url, cfg.pandora_api_pass,
            cfg.pandora_user, cfg.pandora_password,
            op="set", op2="update_agent",
            params={
                "id": agent_id,
                "other": "||||||||||0||",  # quiet=0
                "other_mode": "url_encode_separator_|",
            }
        )
        if result is not None:
            logger.info(
                "Modo silencioso DESACTIVADO para agente %s (id=%s).",
                hostname, agent_id
            )
            return True

    else:
        logger.info("Status '%s' no requiere acción de mantenimiento.", status_value)
        return True

    return False


def main():
    parser = argparse.ArgumentParser(description="Modo silencioso en Pandora FMS")
    parser.add_argument("--name", required=True, help="Nombre del agente")
    parser.add_argument(
        "--action", choices=["silence", "unsilence"], default="silence",
        help="Acción: silence (default) o unsilence"
    )
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)

    status_value = "planned" if args.action == "silence" else "active"
    payload = {
        "data": {
            "name": args.name,
            "status": {"value": status_value},
        }
    }
    ok = gestionar_mantenimiento_pandora(payload, cfg)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
