#!/usr/bin/env python3
"""
cambio_host.py — Actualiza un host en Zabbix cuando cambia el nombre, IP,
rol o site de un dispositivo en NetBox.

Uso desde webhook_dispatcher:
    from zabbix.cambio_host import actualizar_host_zabbix
    actualizar_host_zabbix(payload)

Uso manual:
    python -m scripts.zabbix.cambio_host --old-name srv01 --new-name srv01-new --ip 10.0.0.6
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
from pyzabbix import ZabbixAPI, ZabbixAPIException
from common.config import IntegrationConfig
from zabbix.alta_host import _get_or_create_hostgroup

logger = logging.getLogger("integracion.zabbix.cambio_host")


def actualizar_host_zabbix(payload, config=None):
    """
    Actualiza un host en Zabbix a partir de un webhook de NetBox
    (modelo dcim.device, evento updated).

    Args:
        payload: dict con snapshots.prechange y data.
        config: IntegrationConfig opcional.

    Returns:
        True si la actualización fue exitosa.
    """
    cfg = config or IntegrationConfig()

    snapshots = payload.get("snapshots", {})
    prechange = snapshots.get("prechange", {}) if snapshots else {}
    postchange = payload.get("data", {})

    old_name = prechange.get("name", "")
    new_name = postchange.get("name", "")
    hostname = old_name or new_name

    if not hostname:
        logger.warning("Payload sin nombre de dispositivo, ignorando.")
        return False

    try:
        zapi = ZabbixAPI(cfg.zabbix_api_url)
        zapi.login(cfg.zabbix_user, cfg.zabbix_password)
    except ZabbixAPIException as exc:
        logger.error("Error de autenticación con Zabbix: %s", exc)
        return False

    try:
        # Buscar host por nombre anterior
        hosts = zapi.host.get(
            filter={"host": hostname},
            output=["hostid", "host"],
            selectInterfaces=["interfaceid", "ip"]
        )
        if not hosts:
            logger.warning(
                "Host %s no encontrado en Zabbix, no se puede actualizar.", hostname
            )
            return False

        host = hosts[0]
        hostid = host["hostid"]
        update_params = {"hostid": hostid}

        # Actualizar nombre si cambió
        if new_name and new_name != old_name:
            update_params["host"] = new_name
            update_params["name"] = new_name
            logger.info("Renombrando host %s → %s", old_name, new_name)

        # Actualizar IP si cambió
        new_primary_ip = postchange.get("primary_ip", {}) or postchange.get("primary_ip4", {})
        if new_primary_ip:
            new_ip_raw = new_primary_ip.get("address", "")
            new_ip = new_ip_raw.split("/")[0] if new_ip_raw else ""
            if new_ip and host.get("interfaces"):
                interface = host["interfaces"][0]
                try:
                    zapi.hostinterface.update(
                        interfaceid=interface["interfaceid"],
                        ip=new_ip
                    )
                    logger.info("IP actualizada: %s → %s", interface["ip"], new_ip)
                except ZabbixAPIException as exc:
                    logger.error("Error al actualizar interfaz: %s", exc)

        # Actualizar grupo si cambió el site/role
        new_site = postchange.get("site", {})
        new_role = postchange.get("role", {}) or postchange.get("device_role", {})
        new_site_name = new_site.get("name", "") if new_site else ""
        new_role_name = new_role.get("name", "") if new_role else ""

        if new_site_name or new_role_name:
            if new_site_name and new_role_name:
                group_name = f"NetBox/{new_site_name}/{new_role_name}"
            elif new_site_name:
                group_name = f"NetBox/{new_site_name}"
            else:
                group_name = cfg.zabbix_default_group

            group_id = _get_or_create_hostgroup(zapi, group_name)
            if group_id:
                update_params["groups"] = [{"groupid": group_id}]

        # Actualizar tags
        tags = []
        if new_site_name:
            tags.append({"tag": "netbox_site", "value": new_site_name})
        if new_role_name:
            tags.append({"tag": "netbox_role", "value": new_role_name})
        device_type = postchange.get("device_type", {})
        if device_type:
            type_name = device_type.get("display", device_type.get("model", ""))
            if type_name:
                tags.append({"tag": "netbox_device_type", "value": type_name})
        tags.append({"tag": "netbox_id", "value": str(postchange.get("id", ""))})
        if tags:
            update_params["tags"] = tags

        # Aplicar actualización
        if len(update_params) > 1:  # Más que solo hostid
            zapi.host.update(**update_params)
            logger.info("Host actualizado en Zabbix: hostid=%s", hostid)
        else:
            logger.info("No hay cambios relevantes para el host %s.", hostname)

        return True

    except ZabbixAPIException as exc:
        logger.error("Error al actualizar host %s: %s", hostname, exc)
        return False


def main():
    parser = argparse.ArgumentParser(description="Actualizar host en Zabbix")
    parser.add_argument("--old-name", required=True, help="Nombre actual del host")
    parser.add_argument("--new-name", help="Nuevo nombre (si cambió)")
    parser.add_argument("--ip", help="Nueva IP")
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)

    payload = {
        "snapshots": {"prechange": {"name": args.old_name}},
        "data": {
            "name": args.new_name or args.old_name,
            "primary_ip4": {"address": args.ip} if args.ip else None,
        },
    }
    ok = actualizar_host_zabbix(payload, cfg)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
