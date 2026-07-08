# Paso 04: Zabbix 7.0 LTS

Instala Zabbix Server con MySQL, frontend PHP y Agent 2 desde el repositorio
oficial para Rocky Linux 9. Usa `zabbixdb`, el usuario local `usr_zabbix` y
guarda las credenciales en `credentials/zabbix.yml`.

El frontend queda disponible en `/zabbix/` y convive con Cacti y Poweradmin.
Cada ejecución reconstruye automáticamente la base y vuelve a importar el
esquema oficial.

```bash
sudo ./04-zabbix/install.sh
```
