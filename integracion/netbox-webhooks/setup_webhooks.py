#!/usr/bin/env python3
"""
setup_webhooks.py — Crea las Event Rules y Webhooks en NetBox para que los
cambios en dispositivos e IPs disparen llamadas al dispatcher.

Uso:
    python setup_webhooks.py --netbox-url http://netbox.local --token <API_TOKEN>
    python setup_webhooks.py --netbox-url http://netbox.local --token <API_TOKEN> --dispatcher http://127.0.0.1:5000/webhook
"""

import argparse
import logging
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir, "scripts"))
import requests

logger = logging.getLogger("integracion.setup_webhooks")

# Modelos y eventos que queremos monitorear
WEBHOOK_DEFINITIONS = [
    {
        "name": "NetBox→Integración: Device Created",
        "content_types": ["dcim.device"],
        "type_create": True,
        "type_update": False,
        "type_delete": False,
    },
    {
        "name": "NetBox→Integración: Device Updated",
        "content_types": ["dcim.device"],
        "type_create": False,
        "type_update": True,
        "type_delete": False,
    },
    {
        "name": "NetBox→Integración: Device Deleted",
        "content_types": ["dcim.device"],
        "type_create": False,
        "type_update": False,
        "type_delete": True,
    },
    {
        "name": "NetBox→Integración: IP Created",
        "content_types": ["ipam.ipaddress"],
        "type_create": True,
        "type_update": False,
        "type_delete": False,
    },
    {
        "name": "NetBox→Integración: IP Updated",
        "content_types": ["ipam.ipaddress"],
        "type_create": False,
        "type_update": True,
        "type_delete": False,
    },
    {
        "name": "NetBox→Integración: IP Deleted",
        "content_types": ["ipam.ipaddress"],
        "type_create": False,
        "type_update": False,
        "type_delete": True,
    },
]


def _headers(token):
    return {
        "Authorization": f"Token {token}",
        "Content-Type": "application/json",
    }


def _get_content_type_ids(netbox_url, token, content_types):
    """Obtiene los IDs de los content types por su app_label.model."""
    ids = []
    for ct in content_types:
        app_label, model = ct.split(".")
        url = f"{netbox_url}/api/extras/content-types/"
        params = {"app_label": app_label, "model": model}
        try:
            resp = requests.get(url, headers=_headers(token), params=params, timeout=10)
            resp.raise_for_status()
            results = resp.json().get("results", [])
            if results:
                ids.append(results[0]["id"])
            else:
                logger.warning("Content type %s no encontrado.", ct)
        except requests.RequestException as exc:
            logger.error("Error al buscar content type %s: %s", ct, exc)
    return ids


def _create_webhook(netbox_url, token, name, dispatcher_url):
    """Crea un webhook en NetBox (el destino HTTP)."""
    url = f"{netbox_url}/api/extras/webhooks/"

    # Verificar si ya existe
    try:
        resp = requests.get(
            url, headers=_headers(token),
            params={"name": name}, timeout=10
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])
        if results:
            logger.info("Webhook '%s' ya existe (id=%s).", name, results[0]["id"])
            return results[0]["id"]
    except requests.RequestException:
        pass

    # Crear
    payload = {
        "name": name,
        "payload_url": dispatcher_url,
        "http_method": "POST",
        "http_content_type": "application/json",
        "ssl_verification": False,
    }
    try:
        resp = requests.post(
            url, headers=_headers(token),
            json=payload, timeout=10
        )
        resp.raise_for_status()
        webhook_id = resp.json()["id"]
        logger.info("Webhook creado: %s (id=%s)", name, webhook_id)
        return webhook_id
    except requests.RequestException as exc:
        logger.error("Error al crear webhook %s: %s", name, exc)
        return None


def _create_event_rule(netbox_url, token, definition, webhook_id):
    """Crea una Event Rule en NetBox que apunta al webhook."""
    url = f"{netbox_url}/api/extras/event-rules/"
    name = definition["name"]

    # Verificar si ya existe
    try:
        resp = requests.get(
            url, headers=_headers(token),
            params={"name": name}, timeout=10
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])
        if results:
            logger.info("Event Rule '%s' ya existe (id=%s).", name, results[0]["id"])
            return results[0]["id"]
    except requests.RequestException:
        pass

    # Obtener content type IDs
    ct_ids = _get_content_type_ids(netbox_url, token, definition["content_types"])
    if not ct_ids:
        logger.error("No se encontraron content types para %s.", name)
        return None

    # Construir event types
    event_types = []
    if definition.get("type_create"):
        event_types.append("object_created")
    if definition.get("type_update"):
        event_types.append("object_updated")
    if definition.get("type_delete"):
        event_types.append("object_deleted")

    payload = {
        "name": name,
        "content_types": ct_ids,
        "type_create": definition.get("type_create", False),
        "type_update": definition.get("type_update", False),
        "type_delete": definition.get("type_delete", False),
        "event_types": event_types,
        "action_type": "webhook",
        "action_object_type": "extras.webhook",
        "action_object_id": webhook_id,
        "enabled": True,
    }

    try:
        resp = requests.post(
            url, headers=_headers(token),
            json=payload, timeout=10
        )
        resp.raise_for_status()
        rule_id = resp.json()["id"]
        logger.info("Event Rule creada: %s (id=%s)", name, rule_id)
        return rule_id
    except requests.RequestException as exc:
        logger.error("Error al crear Event Rule %s: %s %s", name, exc,
                      getattr(exc.response, 'text', '') if hasattr(exc, 'response') else '')
        return None


def setup_webhooks(netbox_url, token, dispatcher_url):
    """
    Configura todos los webhooks y Event Rules en NetBox.

    Returns:
        dict con contadores {created, existing, errors}.
    """
    counters = {"created": 0, "existing": 0, "errors": 0}

    # Crear el webhook destino
    webhook_name = "Integración Dispatcher"
    webhook_id = _create_webhook(netbox_url, token, webhook_name, dispatcher_url)
    if not webhook_id:
        logger.error("No se pudo crear el webhook destino.")
        counters["errors"] += 1
        return counters

    # Crear las Event Rules
    for definition in WEBHOOK_DEFINITIONS:
        rule_id = _create_event_rule(netbox_url, token, definition, webhook_id)
        if rule_id:
            counters["created"] += 1
        else:
            counters["errors"] += 1

    logger.info(
        "Setup completado: %d reglas creadas, %d errores.",
        counters["created"], counters["errors"]
    )
    return counters


def main():
    parser = argparse.ArgumentParser(
        description="Configurar webhooks y Event Rules en NetBox"
    )
    parser.add_argument(
        "--netbox-url", required=True,
        help="URL base de NetBox (e.g. http://192.168.1.50)"
    )
    parser.add_argument(
        "--token", required=True,
        help="API Token de NetBox con permisos de escritura"
    )
    parser.add_argument(
        "--dispatcher", default="http://127.0.0.1:5000/webhook",
        help="URL del dispatcher (default: http://127.0.0.1:5000/webhook)"
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    result = setup_webhooks(args.netbox_url, args.token, args.dispatcher)
    print(f"\nResultado: {result}")
    sys.exit(0 if result["errors"] == 0 else 1)


if __name__ == "__main__":
    main()
