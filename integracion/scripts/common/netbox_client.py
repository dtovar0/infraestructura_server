#!/usr/bin/env python3
"""
Wrapper sobre pynetbox para operaciones frecuentes de la integración.

Proporciona métodos de alto nivel para consultar y modificar dispositivos,
IPs e interfaces en NetBox, con manejo de errores y logging.
"""

import logging
import pynetbox

logger = logging.getLogger(__name__)


class NetBoxClient:
    """Cliente de alto nivel para la API de NetBox."""

    def __init__(self, url, token):
        self._api = pynetbox.api(url, token=token)
        logger.info("Conectado a NetBox en %s", url)

    @property
    def api(self):
        """Acceso directo al objeto pynetbox.api para consultas avanzadas."""
        return self._api

    # ------------------------------------------------------------------
    # Dispositivos
    # ------------------------------------------------------------------
    def get_device(self, device_id=None, name=None):
        """Obtiene un dispositivo por ID o nombre."""
        try:
            if device_id:
                return self._api.dcim.devices.get(device_id)
            if name:
                return self._api.dcim.devices.get(name=name)
        except pynetbox.RequestError as exc:
            logger.error("Error al obtener dispositivo: %s", exc)
        return None

    def list_devices(self, **filters):
        """Lista dispositivos con filtros opcionales (status, site, role…)."""
        try:
            return list(self._api.dcim.devices.filter(**filters))
        except pynetbox.RequestError as exc:
            logger.error("Error al listar dispositivos: %s", exc)
            return []

    def create_device(self, data):
        """Crea un dispositivo en NetBox. Retorna el objeto creado o None."""
        try:
            device = self._api.dcim.devices.create(data)
            logger.info("Dispositivo creado: %s (id=%s)", device.name, device.id)
            return device
        except pynetbox.RequestError as exc:
            logger.error("Error al crear dispositivo: %s", exc)
            return None

    def update_device(self, device_id, data):
        """Actualiza un dispositivo existente."""
        try:
            device = self._api.dcim.devices.get(device_id)
            if device:
                result = device.update(data)
                logger.info("Dispositivo actualizado: id=%s", device_id)
                return result
        except pynetbox.RequestError as exc:
            logger.error("Error al actualizar dispositivo %s: %s", device_id, exc)
        return False

    # ------------------------------------------------------------------
    # Direcciones IP
    # ------------------------------------------------------------------
    def get_ip(self, ip_id=None, address=None):
        """Obtiene una IP por ID o dirección (e.g. '10.0.0.1/24')."""
        try:
            if ip_id:
                return self._api.ipam.ip_addresses.get(ip_id)
            if address:
                results = list(self._api.ipam.ip_addresses.filter(address=address))
                return results[0] if results else None
        except pynetbox.RequestError as exc:
            logger.error("Error al obtener IP: %s", exc)
        return None

    def list_ips(self, **filters):
        """Lista IPs con filtros opcionales."""
        try:
            return list(self._api.ipam.ip_addresses.filter(**filters))
        except pynetbox.RequestError as exc:
            logger.error("Error al listar IPs: %s", exc)
            return []

    def create_ip(self, data):
        """Crea una IP en NetBox."""
        try:
            ip = self._api.ipam.ip_addresses.create(data)
            logger.info("IP creada: %s (id=%s)", ip.address, ip.id)
            return ip
        except pynetbox.RequestError as exc:
            logger.error("Error al crear IP: %s", exc)
            return None

    # ------------------------------------------------------------------
    # Interfaces
    # ------------------------------------------------------------------
    def get_interfaces(self, device_id):
        """Lista las interfaces de un dispositivo."""
        try:
            return list(self._api.dcim.interfaces.filter(device_id=device_id))
        except pynetbox.RequestError as exc:
            logger.error("Error al listar interfaces del device %s: %s", device_id, exc)
            return []

    # ------------------------------------------------------------------
    # Prefijos
    # ------------------------------------------------------------------
    def get_prefix(self, prefix):
        """Busca un prefijo por su CIDR."""
        try:
            results = list(self._api.ipam.prefixes.filter(prefix=prefix))
            return results[0] if results else None
        except pynetbox.RequestError as exc:
            logger.error("Error al buscar prefijo %s: %s", prefix, exc)
            return None

    def create_prefix(self, data):
        """Crea un prefijo en NetBox."""
        try:
            prefix = self._api.ipam.prefixes.create(data)
            logger.info("Prefijo creado: %s (id=%s)", prefix.prefix, prefix.id)
            return prefix
        except pynetbox.RequestError as exc:
            logger.error("Error al crear prefijo: %s", exc)
            return None

    # ------------------------------------------------------------------
    # Sites y Roles (lectura)
    # ------------------------------------------------------------------
    def list_sites(self):
        """Lista todos los sites."""
        try:
            return list(self._api.dcim.sites.all())
        except pynetbox.RequestError as exc:
            logger.error("Error al listar sites: %s", exc)
            return []

    def list_device_roles(self):
        """Lista todos los roles de dispositivo."""
        try:
            return list(self._api.dcim.device_roles.all())
        except pynetbox.RequestError as exc:
            logger.error("Error al listar roles: %s", exc)
            return []

    def list_device_types(self):
        """Lista todos los tipos de dispositivo."""
        try:
            return list(self._api.dcim.device_types.all())
        except pynetbox.RequestError as exc:
            logger.error("Error al listar tipos: %s", exc)
            return []
