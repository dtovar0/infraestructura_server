# Playbooks para Rocky Linux 9

Proyecto nuevo para construir la infraestructura paso a paso sobre Rocky Linux
9.x (probado inicialmente para Rocky Linux 9.8).

## Pasos

1. [`00-dependencias`](00-dependencias/README.md): script Bash de arranque que
   actualiza el sistema e instala herramientas base, Ansible y Docker CE
   (MySQL, PHP 8.5 y el servidor web los provee el instalador de Pandora FMS).
2. [`01-pandora`](01-pandora/README.md): instala Pandora Open (consola,
   servidor, Tentacle y agente) con el instalador oficial (`make install`,
   que trae MySQL, PHP 8.5 y Apache) y luego reemplaza Apache por Nginx,
   publicando la consola en `/pandora_console/`.
3. [`02-cacti`](02-cacti/README.md): instala y configura únicamente Cacti,
   incluyendo su base de datos local, Nginx, PHP-FPM y la compilación de Spine,
   todo mediante un único script.
4. [`03-powerdns`](03-powerdns/README.md): instala PowerDNS Authoritative,
   Recursor, dnsdist y Poweradmin con MySQL local.
5. [`04-zabbix`](04-zabbix/README.md): instala Zabbix 7.0 LTS Server, frontend
   y Agent 2.
6. [`05-grafana`](05-grafana/README.md): instala Grafana OSS publicado con
   Nginx en `/grafana/`.
7. [`06-netbox`](06-netbox/README.md): instala NetBox con PostgreSQL 16,
   Redis y gunicorn, publicado con Nginx en `/netbox/`.
8. [`07-graylog`](07-graylog/README.md): instala Graylog con MongoDB y
   OpenSearch, publicado con Nginx en `/graylog/`.
9. [`08-docker-services`](08-docker-services/README.md): despliega Authelia,
   TACACS+, Vaultwarden y WireGuard con Docker Compose.
10. [`09-dns`](09-dns/README.md): da de alta el dominio (por defecto
    `prueba.local`) y los registros A de todos los servicios en PowerDNS.

## Uso

```bash
cd rocky9-playbooks
sudo ./00-dependencias/install.sh
sudo ./01-pandora/install.sh
sudo ./02-cacti/install.sh
sudo ./03-powerdns/install.sh
sudo ./04-zabbix/install.sh
sudo ./05-grafana/install.sh
sudo ./06-netbox/install.sh
sudo ./07-graylog/install.sh
sudo ./08-docker-services/install.sh
sudo ./09-dns/install.sh            # o: sudo ./09-dns/install.sh midominio.local
```

O todo de una vez con `install_all.sh`:

```bash
sudo ./install_all.sh                     # dominio por defecto: prueba.local
sudo ./install_all.sh midominio.com       # con dominio propio
sudo ./install_all.sh midominio.com --skip-step zabbix --skip-docker wireguard
```

- `--skip-step <paso>` omite un paso completo; acepta el nombre corto o la
  carpeta (`zabbix` o `04-zabbix`). Repetible.
- `--skip-docker <servicio>` omite un servicio del paso 08
  (`authelia`, `tacacs`, `vaultwarden`, `wireguard`). Repetible.
