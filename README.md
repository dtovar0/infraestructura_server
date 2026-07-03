# infraestructura_server

Playbooks de Ansible para instalar servicios de infraestructura en local,
compatibles con **RHEL/Rocky 8-9** y **Ubuntu Server 22.04/24.04**.

| Carpeta | Servicio | Acceso por defecto |
|---|---|---|
| [graylog-install](graylog-install/) | Graylog (MongoDB + OpenSearch) | `http://<ip>:9000` |
| [netbox-install](netbox-install/) | NetBox (PostgreSQL + Redis + nginx) | `http://<ip>/` |
| [powerdns-install](powerdns-install/) | PowerDNS autoritativo + recursor (MariaDB) + Poweradmin | DNS `:53`, web `http://<ip>/` |
| [grafana-install](grafana-install/) | Grafana OSS | `http://<ip>:3000` |
| [docker-services](docker-services/) | Authelia, TACACS+, Vaultwarden y WireGuard (Docker) | ver su README |

## Configuración central

Todas las variables de instalación (versiones, contraseñas, puertos, zonas…)
se definen en **[config.yml](config.yml)**, en la raíz del repo. Todos los
playbooks lo cargan y lo que definas ahí prevalece sobre sus valores por
defecto — no hace falta tocar los playbooks uno a uno.

```bash
# 1. Edita la configuración
vim config.yml

# 2. Ejecuta el playbook del servicio que quieras
cd grafana-install
ansible-playbook -i inventory.ini playbook.yml -K
```

Cualquier variable puede sobrescribirse puntualmente con `-e variable=valor`.

## Requisitos comunes

- Ansible 2.14+ en la máquina de control
- Colecciones (instala todas de una vez):

```bash
ansible-galaxy collection install ansible.posix community.general \
  community.postgresql community.mysql community.docker
```

## Secretos

Los secretos autogenerados (contraseñas de BD, claves de API, session keys…)
se generan la primera vez y quedan en el directorio `credentials/` de cada
playbook, en la máquina de control, para que las ejecuciones sean
idempotentes. Esos directorios están en `.gitignore` — **no subirlos a git**.

Las contraseñas de administrador web por defecto son `admin` — cámbialas en
`config.yml` para cualquier instalación que no sea de pruebas.
