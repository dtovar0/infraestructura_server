#!/usr/bin/env python3
"""
baja_dns.py — Elimina registros A/AAAA y PTR de PowerDNS cuando se borra
una IP de NetBox.

Uso desde webhook_dispatcher:
    from powerdns.baja_dns import eliminar_registro_dns
    eliminar_registro_dns(payload)

Uso manual:
    python -m scripts.powerdns.baja_dns --ip 10.0.0.5 --hostname servidor01 --zone lab.local
"""

import argparse
import ipaddress
import json
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import requests
from common.config import IntegrationConfig

logger = logging.getLogger("integracion.powerdns.baja_dns")


def _headers(api_key):
    return {
        "X-API-Key": api_key,
        "Content-Type": "application/json",
    }


def _delete_rrset(api_url, server_id, zone_name, api_key, name, rtype):
    """Elimina un RRset de una zona."""
    url = f"{api_url}/servers/{server_id}/zones/{zone_name}"
    payload = {
        "rrsets": [{
            "name": name,
            "type": rtype,
            "changetype": "DELETE",
        }]
    }
    try:
        resp = requests.patch(
            url, headers=_headers(api_key),
            data=json.dumps(payload), timeout=10
        )
        if resp.status_code in (200, 204):
            logger.info("Registro %s %s eliminado de zona %s", rtype, name, zone_name)
            return True
        if resp.status_code == 422:
            logger.info("Registro %s %s no existía en zona %s", rtype, name, zone_name)
            return True
        logger.error(
            "Error al eliminar %s %s de %s: %s %s",
            rtype, name, zone_name, resp.status_code, resp.text
        )
    except requests.RequestException as exc:
        logger.error("Error DELETE %s %s: %s", rtype, name, exc)
    return False


def eliminar_registro_dns(payload, config=None):
    """
    Elimina registros A/AAAA + PTR a partir de un payload de webhook de NetBox
    (modelo ipam.ipaddress, evento deleted).

    Args:
        payload: dict con los datos del webhook (pre-change snapshot).
        config: IntegrationConfig opcional.

    Returns:
        True si los registros se eliminaron correctamente.
    """
    cfg = config or IntegrationConfig()
    api_url = cfg.pdns_api_url
    api_key = cfg.pdns_api_key
    server_id = cfg.pdns_server_id
    zone = cfg.integration_dns_zone

    # En evento delete, los datos vienen en snapshots.prechange o data
    data = payload.get("data", {})
    snapshots = payload.get("snapshots", {})
    prechange = snapshots.get("prechange", {}) if snapshots else {}
    effective = prechange if prechange else data

    address_raw = effective.get("address", "")
    if not address_raw:
        logger.warning("Payload sin dirección IP, ignorando.")
        return False

    ip_str = address_raw.split("/")[0]
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        logger.error("Dirección IP inválida: %s", ip_str)
        return False

    hostname = effective.get("dns_name", "")
    if not hostname:
        assigned = effective.get("assigned_object", {})
        device = assigned.get("device", {}) if assigned else {}
        hostname = device.get("name", "")

    zone_dot = zone if zone.endswith(".") else zone + "."
    ok_a = True
    ok_ptr = True

    # --- Eliminar registro A/AAAA ---
    if hostname:
        fqdn = hostname if hostname.endswith(".") else f"{hostname}.{zone}."
        if not fqdn.endswith("."):
            fqdn += "."
        rtype = "A" if ip_obj.version == 4 else "AAAA"
        ok_a = _delete_rrset(api_url, server_id, zone_dot, api_key, fqdn, rtype)
    else:
        logger.warning(
            "IP %s sin hostname, solo se eliminará el PTR.", ip_str
        )

    # --- Eliminar registro PTR ---
    ptr_name = ip_obj.reverse_pointer + "."
    reverse_zone = ip_obj.reverse_pointer.split(".", 1)[1] + "."
    ok_ptr = _delete_rrset(api_url, server_id, reverse_zone, api_key, ptr_name, "PTR")

    return ok_a and ok_ptr


def main():
    parser = argparse.ArgumentParser(description="Eliminar registros A+PTR de PowerDNS")
    parser.add_argument("--ip", required=True, help="Dirección IP a eliminar")
    parser.add_argument("--hostname", default="", help="Hostname asociado")
    parser.add_argument("--zone", help="Zona DNS")
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)
    if args.zone:
        cfg._data["integration_dns_zone"] = args.zone

    payload = {
        "data": {
            "address": args.ip,
            "dns_name": args.hostname,
        }
    }
    ok = eliminar_registro_dns(payload, cfg)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
