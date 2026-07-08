#!/usr/bin/env python3
"""
sync_to_netbox_dns.py — Sincroniza registros DNS de PowerDNS hacia NetBox.

Lee todas las zonas del servidor autoritativo de PowerDNS y, por cada registro
A/AAAA que encuentre, crea la IP correspondiente en NetBox (IPAM) si no existe.

Uso:
    python -m scripts.powerdns.sync_to_netbox_dns
    python -m scripts.powerdns.sync_to_netbox_dns --zone lab.local --dry-run
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import requests
from common.config import IntegrationConfig
from common.netbox_client import NetBoxClient

logger = logging.getLogger("integracion.powerdns.sync_to_netbox")


def _headers(api_key):
    return {"X-API-Key": api_key}


def _get_zones(api_url, server_id, api_key, zone_filter=None):
    """Obtiene la lista de zonas del servidor PowerDNS."""
    url = f"{api_url}/servers/{server_id}/zones"
    try:
        resp = requests.get(url, headers=_headers(api_key), timeout=10)
        resp.raise_for_status()
        zones = resp.json()
        if zone_filter:
            zone_dot = zone_filter if zone_filter.endswith(".") else zone_filter + "."
            zones = [z for z in zones if z["name"] == zone_dot]
        return zones
    except requests.RequestException as exc:
        logger.error("Error al obtener zonas: %s", exc)
        return []


def _get_zone_records(api_url, server_id, api_key, zone_name):
    """Obtiene los registros de una zona."""
    url = f"{api_url}/servers/{server_id}/zones/{zone_name}"
    try:
        resp = requests.get(url, headers=_headers(api_key), timeout=10)
        resp.raise_for_status()
        return resp.json().get("rrsets", [])
    except requests.RequestException as exc:
        logger.error("Error al obtener registros de %s: %s", zone_name, exc)
        return []


def sync_dns_to_netbox(zone_filter=None, dry_run=False, config=None):
    """
    Sincroniza registros A/AAAA de PowerDNS → IPs en NetBox.

    Args:
        zone_filter: si se especifica, solo procesa esa zona.
        dry_run: si True, solo muestra lo que haría sin crear nada.
        config: IntegrationConfig opcional.

    Returns:
        dict con contadores {created, skipped, errors}.
    """
    cfg = config or IntegrationConfig()
    api_url = cfg.pdns_api_url
    api_key = cfg.pdns_api_key
    server_id = cfg.pdns_server_id

    nb = NetBoxClient(cfg.netbox_url, cfg.netbox_token)

    counters = {"created": 0, "skipped": 0, "errors": 0}

    zones = _get_zones(api_url, server_id, api_key, zone_filter)
    if not zones:
        logger.warning("No se encontraron zonas para sincronizar.")
        return counters

    for zone in zones:
        zone_name = zone["name"]
        # Ignorar zonas reversas (se gestionan indirectamente)
        if zone_name.endswith(".in-addr.arpa.") or zone_name.endswith(".ip6.arpa."):
            continue

        logger.info("Procesando zona: %s", zone_name)
        rrsets = _get_zone_records(api_url, server_id, api_key, zone_name)

        for rrset in rrsets:
            rtype = rrset.get("type", "")
            if rtype not in ("A", "AAAA"):
                continue

            fqdn = rrset.get("name", "").rstrip(".")
            for record in rrset.get("records", []):
                if record.get("disabled", False):
                    continue

                ip_str = record.get("content", "")
                if not ip_str:
                    continue

                # Verificar si la IP ya existe en NetBox
                existing = nb.get_ip(address=ip_str)
                if existing:
                    logger.debug("IP %s ya existe en NetBox (id=%s), skip.", ip_str, existing.id)
                    counters["skipped"] += 1
                    continue

                if dry_run:
                    logger.info("[DRY-RUN] Crearía IP %s con dns_name=%s", ip_str, fqdn)
                    counters["created"] += 1
                    continue

                # Crear la IP en NetBox
                ip_data = {
                    "address": ip_str,
                    "dns_name": fqdn,
                    "description": f"Importado desde PowerDNS (zona {zone_name.rstrip('.')})",
                }
                try:
                    result = nb.create_ip(ip_data)
                    if result:
                        counters["created"] += 1
                    else:
                        counters["errors"] += 1
                except Exception as exc:
                    logger.error("Error al crear IP %s: %s", ip_str, exc)
                    counters["errors"] += 1

    logger.info(
        "Sincronización completada: %d creadas, %d ya existentes, %d errores",
        counters["created"], counters["skipped"], counters["errors"]
    )
    return counters


def main():
    parser = argparse.ArgumentParser(
        description="Sincronizar registros DNS de PowerDNS hacia NetBox"
    )
    parser.add_argument("--zone", help="Zona específica a sincronizar")
    parser.add_argument("--dry-run", action="store_true", help="Solo mostrar, no crear")
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config) if args.config else None
    result = sync_dns_to_netbox(
        zone_filter=args.zone, dry_run=args.dry_run, config=cfg
    )
    print(f"\nResultado: {result}")
    sys.exit(0 if result["errors"] == 0 else 1)


if __name__ == "__main__":
    main()
