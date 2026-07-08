#!/usr/bin/env python3
"""
sync_to_netbox_zabbix.py — Sincroniza hosts de Zabbix hacia NetBox.

Lee todos los hosts de Zabbix y, por cada uno que no exista en NetBox,
crea el dispositivo correspondiente con su IP, site (por grupo) y tags.

Uso:
    python -m scripts.zabbix.sync_to_netbox_zabbix
    python -m scripts.zabbix.sync_to_netbox_zabbix --group "Linux servers" --dry-run
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
from pyzabbix import ZabbixAPI, ZabbixAPIException
from common.config import IntegrationConfig
from common.netbox_client import NetBoxClient

logger = logging.getLogger("integracion.zabbix.sync_to_netbox")


def _ensure_netbox_prerequisites(nb):
    """
    Verifica que existan los objetos mínimos en NetBox para crear dispositivos.
    Crea un site, role y device_type genéricos si no existen.

    Returns:
        dict con {site_id, role_id, device_type_id} o None si falla.
    """
    prereqs = {}

    # Site genérico
    sites = nb.list_sites()
    default_site = next((s for s in sites if s.name == "Zabbix-Import"), None)
    if not default_site:
        try:
            default_site = nb.api.dcim.sites.create(
                name="Zabbix-Import", slug="zabbix-import",
                description="Site para hosts importados desde Zabbix"
            )
            logger.info("Site 'Zabbix-Import' creado en NetBox.")
        except Exception as exc:
            logger.error("Error al crear site: %s", exc)
            return None
    prereqs["site_id"] = default_site.id

    # Role genérico
    roles = nb.list_device_roles()
    default_role = next((r for r in roles if r.name == "Zabbix-Host"), None)
    if not default_role:
        try:
            default_role = nb.api.dcim.device_roles.create(
                name="Zabbix-Host", slug="zabbix-host", color="2196f3",
                description="Rol para hosts importados desde Zabbix"
            )
            logger.info("Role 'Zabbix-Host' creado en NetBox.")
        except Exception as exc:
            logger.error("Error al crear role: %s", exc)
            return None
    prereqs["role_id"] = default_role.id

    # Device Type genérico
    types = nb.list_device_types()
    default_type = next((t for t in types if t.model == "Zabbix-Generic"), None)
    if not default_type:
        try:
            # Necesitamos un manufacturer primero
            manufacturers = list(nb.api.dcim.manufacturers.filter(name="Zabbix"))
            if not manufacturers:
                manufacturer = nb.api.dcim.manufacturers.create(
                    name="Zabbix", slug="zabbix"
                )
            else:
                manufacturer = manufacturers[0]
            default_type = nb.api.dcim.device_types.create(
                model="Zabbix-Generic", slug="zabbix-generic",
                manufacturer=manufacturer.id,
                description="Tipo genérico para hosts importados desde Zabbix"
            )
            logger.info("Device Type 'Zabbix-Generic' creado en NetBox.")
        except Exception as exc:
            logger.error("Error al crear device type: %s", exc)
            return None
    prereqs["device_type_id"] = default_type.id

    return prereqs


def sync_zabbix_to_netbox(group_filter=None, dry_run=False, config=None):
    """
    Sincroniza hosts de Zabbix → dispositivos en NetBox.

    Args:
        group_filter: si se especifica, solo procesa hosts de ese grupo.
        dry_run: si True, solo muestra lo que haría.
        config: IntegrationConfig opcional.

    Returns:
        dict con contadores {created, skipped, errors}.
    """
    cfg = config or IntegrationConfig()
    nb = NetBoxClient(cfg.netbox_url, cfg.netbox_token)

    counters = {"created": 0, "skipped": 0, "errors": 0}

    try:
        zapi = ZabbixAPI(cfg.zabbix_api_url)
        zapi.login(cfg.zabbix_user, cfg.zabbix_password)
    except ZabbixAPIException as exc:
        logger.error("Error de autenticación con Zabbix: %s", exc)
        return counters

    try:
        # Obtener hosts con sus interfaces y grupos
        get_params = {
            "output": ["hostid", "host", "name", "status", "description"],
            "selectInterfaces": ["ip", "dns", "type"],
            "selectGroups": ["name"] if zapi.api_version() < "6.4" else None,
            "selectHostGroups": ["name"] if zapi.api_version() >= "6.4" else None,
        }
        # Limpiar None del dict
        get_params = {k: v for k, v in get_params.items() if v is not None}

        if group_filter:
            groups = zapi.hostgroup.get(filter={"name": group_filter})
            if not groups:
                logger.warning("Grupo '%s' no encontrado en Zabbix.", group_filter)
                return counters
            get_params["groupids"] = [groups[0]["groupid"]]

        hosts = zapi.host.get(**get_params)
        logger.info("Encontrados %d hosts en Zabbix.", len(hosts))

    except ZabbixAPIException as exc:
        logger.error("Error al obtener hosts de Zabbix: %s", exc)
        return counters

    # Prerrequisitos en NetBox
    if not dry_run:
        prereqs = _ensure_netbox_prerequisites(nb)
        if not prereqs:
            logger.error("No se pudieron crear los prerrequisitos en NetBox.")
            return counters

    for host in hosts:
        hostname = host["host"]

        # Verificar si ya existe en NetBox
        existing = nb.get_device(name=hostname)
        if existing:
            logger.debug("Device %s ya existe en NetBox (id=%s), skip.", hostname, existing.id)
            counters["skipped"] += 1
            continue

        # Obtener IP de la primera interfaz
        ip_str = ""
        interfaces = host.get("interfaces", [])
        if interfaces:
            ip_str = interfaces[0].get("ip", "")

        if dry_run:
            logger.info("[DRY-RUN] Crearía device '%s' (IP: %s)", hostname, ip_str or "N/A")
            counters["created"] += 1
            continue

        try:
            device_data = {
                "name": hostname,
                "device_type": prereqs["device_type_id"],
                "role": prereqs["role_id"],
                "site": prereqs["site_id"],
                "status": "active" if host.get("status", "1") == "0" else "offline",
                "description": host.get("description", f"Importado desde Zabbix (hostid={host['hostid']})"),
            }
            device = nb.create_device(device_data)
            if device:
                # Crear la IP si se tiene
                if ip_str and ip_str != "0.0.0.0":
                    nb.create_ip({
                        "address": f"{ip_str}/32",
                        "dns_name": hostname,
                        "description": f"Importada de Zabbix (hostid={host['hostid']})",
                    })
                counters["created"] += 1
            else:
                counters["errors"] += 1
        except Exception as exc:
            logger.error("Error al crear device %s: %s", hostname, exc)
            counters["errors"] += 1

    logger.info(
        "Sincronización completada: %d creados, %d ya existentes, %d errores",
        counters["created"], counters["skipped"], counters["errors"]
    )
    return counters


def main():
    parser = argparse.ArgumentParser(
        description="Sincronizar hosts de Zabbix hacia NetBox"
    )
    parser.add_argument("--group", help="Grupo de Zabbix a filtrar")
    parser.add_argument("--dry-run", action="store_true", help="Solo mostrar, no crear")
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config) if args.config else None
    result = sync_zabbix_to_netbox(
        group_filter=args.group, dry_run=args.dry_run, config=cfg
    )
    print(f"\nResultado: {result}")
    sys.exit(0 if result["errors"] == 0 else 1)


if __name__ == "__main__":
    main()
