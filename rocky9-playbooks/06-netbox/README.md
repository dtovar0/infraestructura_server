# Paso 06: NetBox

Instala NetBox con gunicorn para Rocky Linux/RHEL 9, incluyendo sus
dependencias: PostgreSQL 16 (módulo AppStream), Redis y Python 3.12. Usa
`netboxdb`, el usuario local `usr_netbox` y guarda las credenciales
(base de datos, `SECRET_KEY`, pepper de tokens y superusuario `admin`) en
`credentials/netbox.yml`.

El frontend queda disponible en `/netbox/` (mediante `BASE_PATH`) detrás del
Nginx existente, conviviendo con Cacti, Poweradmin, Zabbix y Grafana. Gunicorn
solo escucha en `127.0.0.1:8001`.

```bash
sudo ./06-netbox/install.sh
```
