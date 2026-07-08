#!/usr/bin/env python3
"""
sync_to_netbox_cacti.py — Sincroniza devices de Cacti hacia NetBox.

Lee todos los devices de Cacti (vía API REST o CLI) y crea los dispositivos
correspondientes en NetBox si no existen.

Uso:
    python -m scripts.cacti.sync_to_netbox_cacti
    python -m scripts.cacti.sync_to_netbox_cacti --dry-run
"""

import argparse
import logging
import subprocess
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import requests
from common.config import IntegrationConfig
from common.netbox_client import NetBoxClient

logger = logging.getLogger("integracion.cacti.sync_to_netbox")


def _cacti_api_call(cacti_url, user, password, endpoint):
    """Llamada GET a la API REST de Cacti."""
    url = f"{cacti_url}/{endpoint}"
    try:
        resp = requests.get(url, auth=(user, password), timeout=30)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as exc:
        logger.debug("API Cacti: %s", exc)
        return None


def _cli_list_devices(cli_path):
    """Lista devices usando el CLI de Cacti."""
    cmd = ["php", os.path.join(cli_path, "host_list.php")]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            logger.error("Error CLI host_list: %s", result.stderr.strip())
            return []
        devices = []
        for line in result.stdout.strip().split("\n")[1:]:  # skip header
            parts = line.split()
            if len(parts) >= 3:
                devices.append({
                    "id": parts[0],
                    "description": parts[1],
                    "hostname": parts[2],
                })
        return devices
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        logger.error("Error CLI: %s", exc)
        return []


def _ensure_netbox_prerequisites(nb):
    """Crea site, role y device_type genéricos si no existen."""
    prereqs = {}

    sites = nb.list_sites()
    default_site = next((s for s in sites if s.name == "Cacti-Import"), None)
    if not default_site:
        try:
            default_site = nb.api.dcim.sites.create(
                name="Cacti-Import", slug="cacti-import",
                description="Site para devices importados desde Cacti"
            )
        except Exception as exc:
            logger.error("Error al crear site: %s", exc)
            return None
    prereqs["site_id"] = default_site.id

    roles = nb.list_device_roles()
    default_role = next((r for r in roles if r.name == "Cacti-Device"), None)
    if not default_role:
        try:
            default_role = nb.api.dcim.device_roles.create(
                name="Cacti-Device", slug="cacti-device", color="4caf50",
                description="Rol para devices importados desde Cacti"
            )
        except Exception as exc:
            logger.error("Error al crear role: %s", exc)
            return None
    prereqs["role_id"] = default_role.id

    types = nb.list_device_types()
    default_type = next((t for t in types if t.model == "Cacti-Generic"), None)
    if not default_type:
        try:
            manufacturers = list(nb.api.dcim.manufacturers.filter(name="Cacti"))
            if not manufacturers:
                manufacturer = nb.api.dcim.manufacturers.create(
                    name="Cacti", slug="cacti"
                )
            else:
                manufacturer = manufacturers[0]
            default_type = nb.api.dcim.device_types.create(
                model="Cacti-Generic", slug="cacti-generic",
                manufacturer=manufacturer.id,
            )
        except Exception as exc:
            logger.error("Error al crear device type: %s", exc)
            return None
    prereqs["device_type_id"] = default_type.id

    return prereqs


def sync_cacti_to_netbox(dry_run=False, config=None):
    """
    Sincroniza devices de Cacti → dispositivos en NetBox.

    Returns:
        dict con contadores {created, skipped, errors}.
    """
    cfg = config or IntegrationConfig()
    nb = NetBoxClient(cfg.netbox_url, cfg.netbox_token)

    counters = {"created": 0, "skipped": 0, "errors": 0}

    # Intentar API REST primero
    api_result = _cacti_api_call(
        cfg.cacti_url, cfg.cacti_user, cfg.cacti_password,
        "api/v0/devices"
    )

    if api_result is not None:
        devices = api_result if isinstance(api_result, list) else api_result.get("data", [])
    else:
        # Fallback: CLI
        logger.info("API no disponible, usando CLI de Cacti...")
        devices = _cli_list_devices(cfg.cacti_cli_path)

    logger.info("Encontrados %d devices en Cacti.", len(devices))

    if not dry_run:
        prereqs = _ensure_netbox_prerequisites(nb)
        if not prereqs:
            return counters

    for dev in devices:
        name = dev.get("description", dev.get("hostname", ""))
        ip_str = dev.get("hostname", "")

        if not name:
            continue

        existing = nb.get_device(name=name)
        if existing:
            logger.debug("Device %s ya existe en NetBox, skip.", name)
            counters["skipped"] += 1
            continue

        if dry_run:
            logger.info("[DRY-RUN] Crearía device '%s' (IP: %s)", name, ip_str)
            counters["created"] += 1
            continue

        try:
            device = nb.create_device({
                "name": name,
                "device_type": prereqs["device_type_id"],
                "role": prereqs["role_id"],
                "site": prereqs["site_id"],
                "status": "active",
                "description": f"Importado desde Cacti (id={dev.get('id', 'N/A')})",
            })
            if device:
                if ip_str and ip_str not in ("", "0.0.0.0"):
                    nb.create_ip({
                        "address": f"{ip_str}/32",
                        "dns_name": name,
                        "description": f"Importada de Cacti (device_id={dev.get('id', 'N/A')})",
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
        description="Sincronizar devices de Cacti hacia NetBox"
    )
    parser.add_argument("--dry-run", action="store_true", help="Solo mostrar, no crear")
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config) if args.config else None
    result = sync_cacti_to_netbox(dry_run=args.dry_run, config=cfg)
    print(f"\nResultado: {result}")
    sys.exit(0 if result["errors"] == 0 else 1)


if __name__ == "__main__":
    main()
