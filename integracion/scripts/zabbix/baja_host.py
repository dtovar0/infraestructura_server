#!/usr/bin/env python3
"""
baja_host.py — Deshabilita o elimina un host en Zabbix cuando un dispositivo
pasa a status decommissioning/offline en NetBox, o se elimina.

Uso desde webhook_dispatcher:
    from zabbix.baja_host import baja_host_zabbix
    baja_host_zabbix(payload)

Uso manual:
    python -m scripts.zabbix.baja_host --name servidor01 --action disable
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
from pyzabbix import ZabbixAPI, ZabbixAPIException
from common.config import IntegrationConfig

logger = logging.getLogger("integracion.zabbix.baja_host")


def baja_host_zabbix(payload, config=None, action="disable"):
    """
    Deshabilita o elimina un host en Zabbix.

    Args:
        payload: dict con los datos del webhook de NetBox.
        config: IntegrationConfig opcional.
        action: 'disable' para deshabilitar, 'delete' para eliminar.

    Returns:
        True si la operación fue exitosa.
    """
    cfg = config or IntegrationConfig()

    # En evento delete, los datos pueden venir en prechange
    data = payload.get("data", {})
    snapshots = payload.get("snapshots", {})
    prechange = snapshots.get("prechange", {}) if snapshots else {}
    effective = data if data.get("name") else prechange

    hostname = effective.get("name", "")
    if not hostname:
        logger.warning("Payload sin nombre de dispositivo, ignorando.")
        return False

    # Si es un update, verificar que el status justifica la baja
    event = payload.get("event", "")
    if event == "updated":
        status = data.get("status", {})
        status_value = status.get("value", "") if isinstance(status, dict) else status
        if status_value not in ("decommissioning", "offline"):
            logger.info(
                "Status del dispositivo %s es '%s', no requiere baja.",
                hostname, status_value
            )
            return True

    try:
        zapi = ZabbixAPI(cfg.zabbix_api_url)
        zapi.login(cfg.zabbix_user, cfg.zabbix_password)
    except ZabbixAPIException as exc:
        logger.error("Error de autenticación con Zabbix: %s", exc)
        return False

    try:
        hosts = zapi.host.get(filter={"host": hostname}, output=["hostid", "host"])
        if not hosts:
            logger.info("Host %s no existe en Zabbix, nada que hacer.", hostname)
            return True

        hostid = hosts[0]["hostid"]

        if action == "delete":
            zapi.host.delete(hostid)
            logger.info("Host %s eliminado de Zabbix (hostid=%s).", hostname, hostid)
        else:
            zapi.host.update(hostid=hostid, status=1)  # 1 = deshabilitado
            logger.info("Host %s deshabilitado en Zabbix (hostid=%s).", hostname, hostid)

        return True

    except ZabbixAPIException as exc:
        logger.error("Error al dar de baja host %s: %s", hostname, exc)
        return False


def main():
    parser = argparse.ArgumentParser(description="Dar de baja host en Zabbix")
    parser.add_argument("--name", required=True, help="Nombre del host")
    parser.add_argument(
        "--action", choices=["disable", "delete"], default="disable",
        help="Acción: disable (default) o delete"
    )
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)

    payload = {"data": {"name": args.name}}
    ok = baja_host_zabbix(payload, cfg, args.action)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
