#!/usr/bin/env python3
"""Crea una sola vez las credenciales usadas por las instalaciones por etapas."""
import json
import secrets
import string
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEST = HERE / "credentials.yml"

def password(length=40):
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))

if DEST.exists():
    print(f"Se conservan las credenciales existentes: {DEST}")
    raise SystemExit(0)

values = {
    "netbox_admin_user": "admin", "netbox_admin_password": password(),
    "netbox_db_password": password(), "netbox_secret_key": password(60),
    "netbox_token_pepper": password(64), "netbox_oidc_secret": password(64),
    "poweradmin_admin_user": "admin", "poweradmin_admin_password": password(),
    "pdns_db_password": password(), "pdns_api_key": password(),
    "poweradmin_session_key": password(46),
    "graylog_root_password": password(), "opensearch_admin_password": "A1!" + password(37),
    "graylog_password_secret": password(96), "grafana_admin_password": password(),
    "authelia_admin_user": "admin", "authelia_admin_password": password(),
    "authelia_jwt_secret": password(64), "authelia_session_secret": password(64),
    "authelia_storage_key": password(64), "authelia_oidc_hmac": password(64),
    "tacacs_admin_user": "admin", "tacacs_admin_password": password(),
    "tacacs_readonly_user": "operador", "tacacs_readonly_password": password(),
    "tacacs_enable_password": password(), "tacacs_key": password(),
    "vaultwarden_admin_token": password(48), "vaultwarden_oidc_secret": password(64),
    "zabbix_admin_password": password(), "zabbix_db_password": password(),
    "pandora_admin_password": password(), "pandora_db_password": password(),
    "cacti_admin_password": password(), "cacti_db_password": password(),
    "force_reinstall": False,
}
DEST.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
DEST.chmod(0o600)
print(f"Credenciales nuevas guardadas con modo 0600: {DEST}")

