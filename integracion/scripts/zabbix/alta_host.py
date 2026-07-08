#!/usr/bin/env python3
"""
alta_host.py — Crea un host en Zabbix cuando se da de alta un dispositivo
con status=active en NetBox.

Uso desde webhook_dispatcher:
    from zabbix.alta_host import crear_host_zabbix
    crear_host_zabbix(payload)

Uso manual:
    python -m scripts.zabbix.alta_host --name servidor01 --ip 10.0.0.5
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
from pyzabbix import ZabbixAPI, ZabbixAPIException
from common.config import IntegrationConfig

logger = logging.getLogger("integracion.zabbix.alta_host")


def _get_or_create_hostgroup(zapi, group_name):
    """Obtiene un hostgroup por nombre, lo crea si no existe."""
    groups = zapi.hostgroup.get(filter={"name": group_name})
    if groups:
        return groups[0]["groupid"]
    try:
        result = zapi.hostgroup.create(name=group_name)
        gid = result["groupids"][0]
        logger.info("Hostgroup creado: %s (id=%s)", group_name, gid)
        return gid
    except ZabbixAPIException as exc:
        logger.error("Error al crear hostgroup %s: %s", group_name, exc)
        return None


def _get_template_id(zapi, template_name):
    """Obtiene el ID de un template por nombre."""
    templates = zapi.template.get(filter={"host": template_name})
    if templates:
        return templates[0]["templateid"]
    # Intentar búsqueda por nombre visible
    templates = zapi.template.get(filter={"name": template_name})
    if templates:
        return templates[0]["templateid"]
    logger.warning("Template '%s' no encontrado en Zabbix.", template_name)
    return None


def crear_host_zabbix(payload, config=None):
    """
    Crea un host en Zabbix a partir de un payload de webhook de NetBox
    (modelo dcim.device, evento created con status=active).

    Args:
        payload: dict con los datos del webhook.
        config: IntegrationConfig opcional.

    Returns:
        str hostid del host creado, o None si falló.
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
    if not ip_str:
        logger.warning(
            "Dispositivo %s sin IP primaria, se usará 0.0.0.0 "
            "(host sin monitoreo hasta que se asigne IP).",
            hostname
        )
        ip_str = "0.0.0.0"

    # Determinar grupo: por site y/o role
    site = data.get("site", {})
    role = data.get("role", {}) or data.get("device_role", {})
    site_name = site.get("name", "") if site else ""
    role_name = role.get("name", "") if role else ""
    if site_name and role_name:
        group_name = f"NetBox/{site_name}/{role_name}"
    elif site_name:
        group_name = f"NetBox/{site_name}"
    else:
        group_name = cfg.zabbix_default_group

    try:
        zapi = ZabbixAPI(cfg.zabbix_api_url)
        zapi.login(cfg.zabbix_user, cfg.zabbix_password)
        logger.info("Conectado a Zabbix API v%s", zapi.api_version())
    except ZabbixAPIException as exc:
        logger.error("Error de autenticación con Zabbix: %s", exc)
        return None

    try:
        # Verificar si el host ya existe
        existing = zapi.host.get(filter={"host": hostname})
        if existing:
            logger.info(
                "Host %s ya existe en Zabbix (id=%s), no se crea de nuevo.",
                hostname, existing[0]["hostid"]
            )
            return existing[0]["hostid"]

        # Obtener/crear grupo
        group_id = _get_or_create_hostgroup(zapi, group_name)
        if not group_id:
            return None

        # Buscar template
        template_id = _get_template_id(zapi, cfg.zabbix_default_template)

        # Construir parámetros del host
        host_params = {
            "host": hostname,
            "name": hostname,
            "groups": [{"groupid": group_id}],
            "interfaces": [{
                "type": 1,        # Agent
                "main": 1,        # Interfaz principal
                "useip": 1,       # Usar IP
                "ip": ip_str,
                "dns": "",
                "port": "10050",
            }],
            "description": f"Importado desde NetBox (device_id={data.get('id', 'N/A')})",
        }

        if template_id:
            host_params["templates"] = [{"templateid": template_id}]

        # Tags de NetBox
        tags = []
        if site_name:
            tags.append({"tag": "netbox_site", "value": site_name})
        if role_name:
            tags.append({"tag": "netbox_role", "value": role_name})
        device_type = data.get("device_type", {})
        if device_type:
            type_name = device_type.get("display", device_type.get("model", ""))
            if type_name:
                tags.append({"tag": "netbox_device_type", "value": type_name})
        tags.append({"tag": "netbox_id", "value": str(data.get("id", ""))})
        if tags:
            host_params["tags"] = tags

        result = zapi.host.create(**host_params)
        hostid = result["hostids"][0]
        logger.info("Host creado en Zabbix: %s (hostid=%s)", hostname, hostid)
        return hostid

    except ZabbixAPIException as exc:
        logger.error("Error al crear host %s en Zabbix: %s", hostname, exc)
        return None


def main():
    parser = argparse.ArgumentParser(description="Crear host en Zabbix")
    parser.add_argument("--name", required=True, help="Nombre del host")
    parser.add_argument("--ip", default="0.0.0.0", help="IP del host")
    parser.add_argument("--group", help="Grupo de Zabbix (default: de config)")
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)

    payload = {
        "data": {
            "name": args.name,
            "primary_ip4": {"address": args.ip},
            "site": {"name": args.group.split("/")[0]} if args.group else None,
        }
    }
    hostid = crear_host_zabbix(payload, cfg)
    if hostid:
        print(f"Host creado: hostid={hostid}")
    sys.exit(0 if hostid else 1)


if __name__ == "__main__":
    main()
