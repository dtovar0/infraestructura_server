#!/usr/bin/env python3
"""
cambio_dns.py — Actualiza registros A/AAAA y PTR en PowerDNS cuando
se modifica una IP o el hostname de un dispositivo en NetBox.

Estrategia: eliminar los registros antiguos (prechange) y crear los nuevos.

Uso desde webhook_dispatcher:
    from powerdns.cambio_dns import actualizar_registro_dns
    actualizar_registro_dns(payload)

Uso manual:
    python -m scripts.powerdns.cambio_dns --old-ip 10.0.0.5 --old-hostname srv01 \
        --new-ip 10.0.0.6 --new-hostname srv01-new --zone lab.local
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
from common.config import IntegrationConfig
from powerdns.alta_dns import crear_registro_dns
from powerdns.baja_dns import eliminar_registro_dns

logger = logging.getLogger("integracion.powerdns.cambio_dns")


def actualizar_registro_dns(payload, config=None):
    """
    Actualiza registros DNS a partir de un payload de webhook de NetBox
    (modelo ipam.ipaddress, evento updated).

    Compara prechange vs postchange. Si cambia la IP o el hostname,
    elimina los registros antiguos y crea los nuevos.

    Args:
        payload: dict con snapshots.prechange y data (postchange).
        config: IntegrationConfig opcional.

    Returns:
        True si la actualización fue exitosa.
    """
    cfg = config or IntegrationConfig()

    snapshots = payload.get("snapshots", {})
    prechange = snapshots.get("prechange", {}) if snapshots else {}
    postchange = payload.get("data", {})

    if not prechange or not postchange:
        logger.warning("Payload sin prechange o data, ignorando.")
        return False

    # Comparar si realmente cambió algo relevante
    old_ip = prechange.get("address", "").split("/")[0]
    new_ip = postchange.get("address", "").split("/")[0]
    old_host = prechange.get("dns_name", "")
    new_host = postchange.get("dns_name", "")

    # Si no hay hostname en el nuevo, intentar del dispositivo
    if not new_host:
        assigned = postchange.get("assigned_object", {})
        device = assigned.get("device", {}) if assigned else {}
        new_host = device.get("name", "")
    if not old_host:
        assigned = prechange.get("assigned_object", {})
        device = assigned.get("device", {}) if assigned else {}
        old_host = device.get("name", "")

    if old_ip == new_ip and old_host == new_host:
        logger.info(
            "IP y hostname no cambiaron (%s / %s), nada que hacer.",
            new_ip, new_host
        )
        return True

    logger.info(
        "Cambio detectado: %s/%s → %s/%s",
        old_ip, old_host, new_ip, new_host
    )

    # Eliminar registros antiguos
    ok_delete = True
    if old_ip and old_host:
        old_payload = {"data": {"address": old_ip, "dns_name": old_host}}
        ok_delete = eliminar_registro_dns(old_payload, cfg)
    elif old_ip:
        old_payload = {"data": {"address": old_ip, "dns_name": ""}}
        ok_delete = eliminar_registro_dns(old_payload, cfg)

    # Crear registros nuevos
    ok_create = True
    if new_ip and new_host:
        new_payload = {"data": {"address": new_ip, "dns_name": new_host}}
        ok_create = crear_registro_dns(new_payload, cfg)
    else:
        logger.warning(
            "Nuevos datos incompletos (ip=%s, host=%s), no se crean registros.",
            new_ip, new_host
        )

    return ok_delete and ok_create


def main():
    parser = argparse.ArgumentParser(description="Actualizar registros DNS en PowerDNS")
    parser.add_argument("--old-ip", required=True, help="IP anterior")
    parser.add_argument("--old-hostname", default="", help="Hostname anterior")
    parser.add_argument("--new-ip", required=True, help="IP nueva")
    parser.add_argument("--new-hostname", required=True, help="Hostname nuevo")
    parser.add_argument("--zone", help="Zona DNS")
    parser.add_argument("--config", help="Ruta al config.yml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = IntegrationConfig(args.config)
    if args.zone:
        cfg._data["integration_dns_zone"] = args.zone

    payload = {
        "snapshots": {
            "prechange": {
                "address": args.old_ip,
                "dns_name": args.old_hostname,
            },
        },
        "data": {
            "address": args.new_ip,
            "dns_name": args.new_hostname,
        },
    }
    ok = actualizar_registro_dns(payload, cfg)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
