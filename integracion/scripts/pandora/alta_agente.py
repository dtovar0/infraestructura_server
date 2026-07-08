#!/usr/bin/env python3
"""
alta_agente.py — Crea un agente en Pandora FMS cuando se da de alta un
dispositivo con status=active en NetBox.

Uso desde webhook_dispatcher:
    from pandora.alta_agente import crear_agente_pandora
    crear_agente_pandora(payload)

Uso manual:
    python -m scripts.pandora.alta_agente --name servidor01 --ip 10.0.0.5
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import requests
from common.config import IntegrationConfig

logger = logging.getLogger("integracion.pandora.alta_agente")


def _pandora_api_call(api_url, api_pass, user, password, op, op2="", params=None):
    """
    Realiza una llamada a la API de Pandora FMS.

    La API de Pandora usa parámetros GET con formato:
    api.php?op=<op>&op2=<op2>&apipass=<pass>&user=<user>&pass=<pass>&...
    """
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


def crear_agente_pandora(payload, config=None):
    """
    Crea un agente en Pandora FMS a partir de un webhook de NetBox
    (modelo dcim.device, evento created con status=active).

    Args:
        payload: dict con los datos del webhook.
        config: IntegrationConfig opcional.

    Returns:
        str agent_id si se creó, o None.
    """
    cfg = config or IntegrationConfig()

    data = payload.get("data", payload)
    hostname = data.get("name", "")
    if not hostname:
        logger.warning("Payload sin nombre de dispositivo, ignorando.")
        return None

    # Obtener IP primaria
    primary_ip = data.get("primary_ip", {}) or data.get("primary_ip4", {})
    ip_str = ""
    if primary_ip:
        ip_raw = primary_ip.get("address", "")
        ip_str = ip_raw.split("/")[0] if ip_raw else ""

    # Determinar grupo
    site = data.get("site", {})
    site_name = site.get("name", "") if site else ""
    group_name = f"NetBox-{site_name}" if site_name else cfg.pandora_default_group

    # Verificar si el agente ya existe
    existing = _pandora_api_call(
        cfg.pandora_api_url, cfg.pandora_api_pass,
        cfg.pandora_user, cfg.pandora_password,
        op="get", op2="agent_name_by_alias",
        params={"other": hostname}
    )
    if existing and existing != "" and "not found" not in existing.lower():
        logger.info("Agente %s ya existe en Pandora FMS: %s", hostname, existing)
        return existing

    # Primero, obtener o crear el grupo
    groups_resp = _pandora_api_call(
        cfg.pandora_api_url, cfg.pandora_api_pass,
        cfg.pandora_user, cfg.pandora_password,
        op="get", op2="all_groups"
    )
    group_id = "0"
    if groups_resp:
        # Buscar el grupo por nombre en la respuesta
        for line in groups_resp.split("\n"):
            if group_name.lower() in line.lower():
                parts = line.split(";")
                if parts:
                    group_id = parts[0]
                    break

    if group_id == "0":
        # Crear el grupo
        new_group = _pandora_api_call(
            cfg.pandora_api_url, cfg.pandora_api_pass,
            cfg.pandora_user, cfg.pandora_password,
            op="set", op2="create_group",
            params={"other": f"{group_name}|||||"}
        )
        if new_group and new_group.isdigit():
            group_id = new_group
            logger.info("Grupo '%s' creado en Pandora (id=%s).", group_name, group_id)

    # Crear el agente
    # Formato other: alias|ip|id_group|interval|id_os|...
    os_id = "1"  # 1 = Generic/Other en Pandora
    interval = "300"  # 5 minutos
    description = f"Importado desde NetBox (device_id={data.get('id', 'N/A')})"

    other_params = f"{hostname}|{ip_str}|{group_id}|{interval}|{os_id}|||||{description}"

    result = _pandora_api_call(
        cfg.pandora_api_url, cfg.pandora_api_pass,
        cfg.pandora_user, cfg.pandora_password,
        op="set", op2="create_agent",
        params={
            "other": other_params,
            "other_mode": "url_encode_separator_|",
        }
    )

    if result and result.isdigit():
        logger.info("Agente creado en Pandora FMS: %s (id=%s)", hostname, result)
        return result

    logger.error("Error al crear agente %s en Pandora: %s", hostname, result)
    return None


def main():
    parser = argparse.ArgumentParser(description="Crear agente en Pandora FMS")
    parser.add_argument("--name", required=True, help="Nombre del agente")
    parser.add_argument("--ip", default="", help="IP del agente")
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)

    payload = {
        "data": {
            "name": args.name,
            "primary_ip4": {"address": args.ip} if args.ip else None,
        }
    }
    agent_id = crear_agente_pandora(payload, cfg)
    if agent_id:
        print(f"Agente creado: id={agent_id}")
    sys.exit(0 if agent_id else 1)


if __name__ == "__main__":
    main()
