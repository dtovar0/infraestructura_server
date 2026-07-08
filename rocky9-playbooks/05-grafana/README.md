# Paso 05: Grafana OSS

Instala Grafana OSS desde el repositorio oficial de Grafana Labs para Rocky
Linux/RHEL 9. Grafana escucha solo en `127.0.0.1:3000` y Nginx lo publica en
`/grafana/`, conviviendo con Cacti, Poweradmin y Zabbix.

La contraseña del usuario `admin` se genera automáticamente, se guarda en
`credentials/grafana.yml` y se restablece en cada ejecución para que siempre
coincida con ese archivo.

```bash
sudo ./05-grafana/install.sh
```
