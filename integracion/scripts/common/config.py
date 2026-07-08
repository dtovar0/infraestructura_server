#!/usr/bin/env python3
"""
Módulo de configuración central para los scripts de integración.

Carga las variables desde config.yml (la misma fuente de verdad del repositorio)
y las expone como propiedades tipadas para cada subsistema.
"""

import os
import sys
import logging
import yaml

logger = logging.getLogger(__name__)

# Ruta por defecto al config.yml (dos niveles arriba de scripts/common/)
_DEFAULT_CONFIG_PATH = os.path.join(
    os.path.dirname(__file__), os.pardir, os.pardir, os.pardir, "config.yml"
)


class IntegrationConfig:
    """Carga y expone la configuración central del repositorio."""

    def __init__(self, config_path=None):
        self._path = os.path.abspath(config_path or _DEFAULT_CONFIG_PATH)
        self._data = {}
        self._load()

    def _load(self):
        """Lee config.yml y almacena los datos."""
        try:
            with open(self._path, "r", encoding="utf-8") as fh:
                self._data = yaml.safe_load(fh) or {}
            logger.info("Configuración cargada desde %s", self._path)
        except FileNotFoundError:
            logger.error("No se encontró el archivo de configuración: %s", self._path)
            sys.exit(1)
        except yaml.YAMLError as exc:
            logger.error("Error al parsear %s: %s", self._path, exc)
            sys.exit(1)

    def get(self, key, default=None):
        """Obtiene un valor de la configuración con valor por defecto opcional."""
        return self._data.get(key, default)

    # ------------------------------------------------------------------
    # NetBox
    # ------------------------------------------------------------------
    @property
    def netbox_url(self):
        return self.get("netbox_url", "http://127.0.0.1")

    @property
    def netbox_token(self):
        return self.get("netbox_api_token", "")

    # ------------------------------------------------------------------
    # PowerDNS
    # ------------------------------------------------------------------
    @property
    def pdns_api_url(self):
        port = self.get("pdns_api_port", 8081)
        return f"http://127.0.0.1:{port}/api/v1"

    @property
    def pdns_api_key(self):
        """Lee la API key desde credentials/ si existe, o de config.yml."""
        creds_path = os.path.join(
            os.path.dirname(self._path),
            "powerdns-install", "credentials", "pdns_api_key"
        )
        try:
            with open(creds_path, "r", encoding="utf-8") as fh:
                return fh.read().strip()
        except FileNotFoundError:
            return self.get("pdns_api_key", "")

    @property
    def pdns_server_id(self):
        return "localhost"

    @property
    def integration_dns_zone(self):
        zones = self.get("pdns_zones", ["lab.local"])
        return self.get("integration_dns_zone", zones[0] if zones else "lab.local")

    # ------------------------------------------------------------------
    # Zabbix
    # ------------------------------------------------------------------
    @property
    def zabbix_api_url(self):
        return self.get("zabbix_api_url", "http://127.0.0.1/api_jsonrpc.php")

    @property
    def zabbix_user(self):
        return self.get("zabbix_admin_user", "Admin")

    @property
    def zabbix_password(self):
        return self.get("zabbix_admin_password", "admin")

    @property
    def zabbix_default_group(self):
        return self.get("zabbix_default_group", "NetBox Devices")

    @property
    def zabbix_default_template(self):
        return self.get("zabbix_default_template", "ICMP Ping")

    # ------------------------------------------------------------------
    # Pandora FMS
    # ------------------------------------------------------------------
    @property
    def pandora_api_url(self):
        return self.get(
            "pandora_api_url",
            "http://127.0.0.1/pandora_console/include/api.php"
        )

    @property
    def pandora_user(self):
        return self.get("pandora_admin_user", "admin")

    @property
    def pandora_password(self):
        return self.get("pandora_admin_password", "admin")

    @property
    def pandora_api_pass(self):
        return self.get("pandora_api_pass", "")

    @property
    def pandora_default_group(self):
        return self.get("pandora_default_group", "NetBox")

    # ------------------------------------------------------------------
    # Cacti
    # ------------------------------------------------------------------
    @property
    def cacti_url(self):
        return self.get("cacti_url", "http://127.0.0.1/cacti")

    @property
    def cacti_user(self):
        return self.get("cacti_admin_user", "admin")

    @property
    def cacti_password(self):
        return self.get("cacti_admin_password", "admin")

    @property
    def cacti_cli_path(self):
        return self.get("cacti_cli_path", "/var/www/cacti/cli")

    # ------------------------------------------------------------------
    # Sistema de monitoreo activo
    # ------------------------------------------------------------------
    @property
    def monitoring_system(self):
        return self.get("monitoring_system", "zabbix")

    # ------------------------------------------------------------------
    # Dispatcher
    # ------------------------------------------------------------------
    @property
    def dispatcher_port(self):
        return int(self.get("dispatcher_port", 5000))

    @property
    def dispatcher_bind(self):
        return self.get("dispatcher_bind", "127.0.0.1")
