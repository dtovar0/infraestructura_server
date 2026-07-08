#!/usr/bin/env python3
"""
alta_dns.py — Crea registros A y PTR en PowerDNS cuando se asigna una IP
a un dispositivo en NetBox.

Uso desde webhook_dispatcher:
    from powerdns.alta_dns import crear_registro_dns
    crear_registro_dns(payload)

Uso manual:
    python -m scripts.powerdns.alta_dns --ip 10.0.0.5 --hostname servidor01 --zone lab.local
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

logger = logging.getLogger("integracion.powerdns.alta_dns")


def _headers(api_key):
    """Headers requeridos por la API de PowerDNS."""
    return {
        "X-API-Key": api_key,
        "Content-Type": "application/json",
    }


def _reverse_zone_name(ip_obj):
    """Genera el nombre de la zona reversa para una IP."""
    return ip_obj.reverse_pointer.split(".", 1)[1] + "."


def _ptr_record_name(ip_obj):
    """Genera el nombre completo del registro PTR."""
    return ip_obj.reverse_pointer + "."


def _ensure_zone_exists(api_url, server_id, zone_name, api_key):
    """Verifica si la zona existe, si no la crea (idempotente)."""
    url = f"{api_url}/servers/{server_id}/zones/{zone_name}"
    try:
        resp = requests.get(url, headers=_headers(api_key), timeout=10)
        if resp.status_code == 200:
            return True
    except requests.RequestException as exc:
        logger.error("Error verificando zona %s: %s", zone_name, exc)
        return False

    # Crear la zona reversa
    try:
        create_url = f"{api_url}/servers/{server_id}/zones"
        payload = {
            "name": zone_name,
            "kind": "Native",
            "nameservers": [f"ns1.{zone_name}"],
        }
        resp = requests.post(
            create_url, headers=_headers(api_key),
            json=payload, timeout=10
        )
        if resp.status_code in (200, 201):
            logger.info("Zona reversa creada: %s", zone_name)
            return True
        logger.error(
            "No se pudo crear la zona reversa %s: %s %s",
            zone_name, resp.status_code, resp.text
        )
    except requests.RequestException as exc:
        logger.error("Error creando zona reversa %s: %s", zone_name, exc)
    return False


def _patch_rrset(api_url, server_id, zone_name, api_key, rrset):
    """Envía un PATCH a la zona para crear/actualizar un RRset."""
    url = f"{api_url}/servers/{server_id}/zones/{zone_name}"
    payload = {"rrsets": [rrset]}
    try:
        resp = requests.patch(
            url, headers=_headers(api_key),
            data=json.dumps(payload), timeout=10
        )
        if resp.status_code in (200, 204):
            logger.info(
                "Registro %s %s → %s creado/actualizado en zona %s",
                rrset["type"], rrset["name"],
                rrset["records"][0]["content"], zone_name
            )
            return True
        logger.error(
            "Error al crear registro en %s: %s %s",
            zone_name, resp.status_code, resp.text
        )
    except requests.RequestException as exc:
        logger.error("Error PATCH %s: %s", zone_name, exc)
    return False


def crear_registro_dns(payload, config=None):
    """
    Crea registros A + PTR a partir de un payload de webhook de NetBox
    (modelo ipam.ipaddress, evento created).

    Args:
        payload: dict con los datos del webhook de NetBox.
        config: IntegrationConfig opcional.

    Returns:
        True si ambos registros se crearon correctamente.
    """
    cfg = config or IntegrationConfig()
    api_url = cfg.pdns_api_url
    api_key = cfg.pdns_api_key
    server_id = cfg.pdns_server_id
    zone = cfg.integration_dns_zone

    # Extraer datos del payload
    data = payload.get("data", payload)
    address_raw = data.get("address", "")
    if not address_raw:
        logger.warning("Payload sin dirección IP, ignorando.")
        return False

    # Separar IP de la máscara
    ip_str = address_raw.split("/")[0]
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        logger.error("Dirección IP inválida: %s", ip_str)
        return False

    # Obtener hostname: del dispositivo asignado o del DNS name
    hostname = data.get("dns_name", "")
    if not hostname:
        assigned = data.get("assigned_object", {})
        device = assigned.get("device", {}) if assigned else {}
        hostname = device.get("name", "")
    if not hostname:
        logger.warning(
            "IP %s sin hostname asignado (dns_name vacío y sin device), ignorando.",
            ip_str
        )
        return False

    # Normalizar: hostname sin dominio → agregar zona
    fqdn = hostname if hostname.endswith(".") else f"{hostname}.{zone}."
    if not fqdn.endswith("."):
        fqdn += "."
    zone_dot = zone if zone.endswith(".") else zone + "."

    ok_a = True
    ok_ptr = True

    # --- Registro A ---
    rrset_a = {
        "name": fqdn,
        "type": "A" if ip_obj.version == 4 else "AAAA",
        "ttl": 3600,
        "changetype": "REPLACE",
        "records": [{"content": ip_str, "disabled": False}],
    }
    ok_a = _patch_rrset(api_url, server_id, zone_dot, api_key, rrset_a)

    # --- Registro PTR ---
    reverse_zone = _reverse_zone_name(ip_obj)
    if _ensure_zone_exists(api_url, server_id, reverse_zone, api_key):
        ptr_name = _ptr_record_name(ip_obj)
        rrset_ptr = {
            "name": ptr_name,
            "type": "PTR",
            "ttl": 3600,
            "changetype": "REPLACE",
            "records": [{"content": fqdn, "disabled": False}],
        }
        ok_ptr = _patch_rrset(api_url, server_id, reverse_zone, api_key, rrset_ptr)
    else:
        logger.warning("No se pudo asegurar la zona reversa para %s", ip_str)
        ok_ptr = False

    return ok_a and ok_ptr


def main():
    """Ejecución manual desde línea de comandos."""
    parser = argparse.ArgumentParser(description="Crear registros A+PTR en PowerDNS")
    parser.add_argument("--ip", required=True, help="Dirección IP (e.g. 10.0.0.5)")
    parser.add_argument("--hostname", required=True, help="Nombre del host")
    parser.add_argument("--zone", help="Zona DNS (por defecto: de config.yml)")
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
    ok = crear_registro_dns(payload, cfg)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
