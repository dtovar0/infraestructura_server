#!/usr/bin/env python3
"""
sync_to_netbox_pandora.py — Sincroniza agentes de Pandora FMS hacia NetBox.

Lee todos los agentes de Pandora y crea los dispositivos correspondientes
en NetBox si no existen.

Uso:
    python -m scripts.pandora.sync_to_netbox_pandora
    python -m scripts.pandora.sync_to_netbox_pandora --group NetBox --dry-run
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import requests
from common.config import IntegrationConfig
from common.netbox_client import NetBoxClient

logger = logging.getLogger("integracion.pandora.sync_to_netbox")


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


def _parse_agents_response(text):
    """
    Parsea la respuesta de la API de Pandora para listar agentes.
    Formato: id;name;ip;...  (separado por líneas)
    """
    agents = []
    if not text:
        return agents
    for line in text.strip().split("\n"):
        parts = line.split(";")
        if len(parts) >= 3:
            agents.append({
                "id": parts[0].strip(),
                "name": parts[1].strip(),
                "ip": parts[2].strip() if len(parts) > 2 else "",
            })
    return agents


def _ensure_netbox_prerequisites(nb):
    """Crea site, role y device_type genéricos si no existen."""
    prereqs = {}

    sites = nb.list_sites()
    default_site = next((s for s in sites if s.name == "Pandora-Import"), None)
    if not default_site:
        try:
            default_site = nb.api.dcim.sites.create(
                name="Pandora-Import", slug="pandora-import",
                description="Site para agentes importados desde Pandora FMS"
            )
        except Exception as exc:
            logger.error("Error al crear site: %s", exc)
            return None
    prereqs["site_id"] = default_site.id

    roles = nb.list_device_roles()
    default_role = next((r for r in roles if r.name == "Pandora-Agent"), None)
    if not default_role:
        try:
            default_role = nb.api.dcim.device_roles.create(
                name="Pandora-Agent", slug="pandora-agent", color="ff9800",
                description="Rol para agentes importados desde Pandora FMS"
            )
        except Exception as exc:
            logger.error("Error al crear role: %s", exc)
            return None
    prereqs["role_id"] = default_role.id

    types = nb.list_device_types()
    default_type = next((t for t in types if t.model == "Pandora-Generic"), None)
    if not default_type:
        try:
            manufacturers = list(nb.api.dcim.manufacturers.filter(name="Pandora"))
            if not manufacturers:
                manufacturer = nb.api.dcim.manufacturers.create(
                    name="Pandora", slug="pandora"
                )
            else:
                manufacturer = manufacturers[0]
            default_type = nb.api.dcim.device_types.create(
                model="Pandora-Generic", slug="pandora-generic",
                manufacturer=manufacturer.id,
            )
        except Exception as exc:
            logger.error("Error al crear device type: %s", exc)
            return None
    prereqs["device_type_id"] = default_type.id

    return prereqs


def sync_pandora_to_netbox(group_filter=None, dry_run=False, config=None):
    """
    Sincroniza agentes de Pandora FMS → dispositivos en NetBox.

    Returns:
        dict con contadores {created, skipped, errors}.
    """
    cfg = config or IntegrationConfig()
    nb = NetBoxClient(cfg.netbox_url, cfg.netbox_token)

    counters = {"created": 0, "skipped": 0, "errors": 0}

    # Obtener todos los agentes
    result = _pandora_api_call(
        cfg.pandora_api_url, cfg.pandora_api_pass,
        cfg.pandora_user, cfg.pandora_password,
        op="get", op2="all_agents",
        params={"return_type": "csv"}
    )

    if not result:
        logger.warning("No se pudieron obtener agentes de Pandora.")
        return counters

    agents = _parse_agents_response(result)
    logger.info("Encontrados %d agentes en Pandora FMS.", len(agents))

    if not dry_run:
        prereqs = _ensure_netbox_prerequisites(nb)
        if not prereqs:
            return counters

    for agent in agents:
        name = agent["name"]
        ip_str = agent.get("ip", "")

        existing = nb.get_device(name=name)
        if existing:
            logger.debug("Device %s ya existe en NetBox, skip.", name)
            counters["skipped"] += 1
            continue

        if dry_run:
            logger.info("[DRY-RUN] Crearía device '%s' (IP: %s)", name, ip_str or "N/A")
            counters["created"] += 1
            continue

        try:
            device = nb.create_device({
                "name": name,
                "device_type": prereqs["device_type_id"],
                "role": prereqs["role_id"],
                "site": prereqs["site_id"],
                "status": "active",
                "description": f"Importado desde Pandora FMS (id={agent['id']})",
            })
            if device:
                if ip_str and ip_str not in ("", "0.0.0.0"):
                    nb.create_ip({
                        "address": f"{ip_str}/32",
                        "dns_name": name,
                        "description": f"Importada de Pandora (agent_id={agent['id']})",
                    })
                counters["created"] += 1
            else:
                counters["errors"] += 1
        except Exception as exc:
            logger.error("Error al crear device %s: %s", name, exc)
            counters["errors"] += 1

    logger.info(
        "Sincronización completada: %d creados, %d ya existentes, %d errores",
        counters["created"], counters["skipped"], counters["errors"]
    )
    return counters


def main():
    parser = argparse.ArgumentParser(
        description="Sincronizar agentes de Pandora FMS hacia NetBox"
    )
    parser.add_argument("--group", help="Grupo de Pandora a filtrar")
    parser.add_argument("--dry-run", action="store_true", help="Solo mostrar, no crear")
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config) if args.config else None
    result = sync_pandora_to_netbox(
        group_filter=args.group, dry_run=args.dry_run, config=cfg
    )
    print(f"\nResultado: {result}")
    sys.exit(0 if result["errors"] == 0 else 1)


if __name__ == "__main__":
    main()
