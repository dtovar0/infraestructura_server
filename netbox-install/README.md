# Instalación local de NetBox con Ansible

Playbook que instala NetBox completo en un solo nodo, siguiendo la
[instalación oficial](https://netboxlabs.com/docs/netbox/installation/):

- **PostgreSQL** (16 en RHEL/Rocky vía módulo dnf; el de la distro en Ubuntu)
- **Redis** (colas y caché)
- **NetBox** desde el tarball oficial de GitHub, con su venv, gunicorn y
  servicios systemd (`netbox` y `netbox-rq`)
- **nginx** como proxy inverso en el puerto 80

## Sistemas soportados

- RHEL / Rocky Linux 8.10+ y 9
- Ubuntu Server 22.04 (jammy) y 24.04 (noble)

## Requisitos

- Ansible 2.14+ en la máquina de control
- Colecciones: `ansible.posix`, `community.general` y `community.postgresql`

```bash
ansible-galaxy collection install ansible.posix community.general community.postgresql
```

- Mínimo recomendado en el nodo destino: 2 GB de RAM y 2 vCPU.
- NetBox 4.6 requiere **Python 3.12+**: en Ubuntu 22.04 el playbook lo instala
  desde el PPA `deadsnakes` (en 24.04 y RHEL/Rocky viene en los repos
  oficiales).

## Uso

```bash
cd netbox-install

# Instalación local (localhost):
ansible-playbook -i inventory.ini playbook.yml -K

# Cambiando la contraseña del admin de la web:
ansible-playbook -i inventory.ini playbook.yml -K \
  -e netbox_admin_password='MiPasswordSegura'
```

Al terminar, la interfaz web queda en `http://<ip-del-servidor>/` con el
usuario `admin` y la contraseña definida en `netbox_admin_password`
(por defecto `admin` — cámbiala en cualquier instalación que no sea de pruebas).

## Variables principales

| Variable | Por defecto | Descripción |
|---|---|---|
| `netbox_version` | `4.6.4` | Versión de NetBox ([releases](https://github.com/netbox-community/netbox/releases)) |
| `netbox_admin_user` | `admin` | Superusuario de la web |
| `netbox_admin_password` | `admin` | Contraseña del superusuario |
| `netbox_admin_email` | `admin@example.com` | Email del superusuario |
| `netbox_allowed_hosts` | `["*"]` | `ALLOWED_HOSTS` de Django |
| `netbox_db_name` / `netbox_db_user` | `netbox` | Base de datos y usuario de PostgreSQL |

## Notas

- La contraseña de la base de datos y el `SECRET_KEY` se generan
  automáticamente la primera vez y se guardan en `credentials/` (en la máquina
  de control) para que ejecuciones posteriores sean idempotentes. **Ese
  directorio está en `.gitignore` — no lo subas a git.**
- **Actualizar NetBox**: cambia `netbox_version` y vuelve a ejecutar el
  playbook — descarga la nueva versión, mueve el symlink `/opt/netbox` y
  ejecuta `upgrade.sh` (migraciones incluidas). Las versiones antiguas quedan
  en `/opt/netbox-X.Y.Z` por si necesitas volver atrás.
- La primera ejecución tarda varios minutos: `upgrade.sh` crea el venv y
  compila/instala todas las dependencias de Python.
- En RHEL/Rocky con SELinux `enforcing` el playbook ya activa
  `httpd_can_network_connect` y etiqueta los estáticos para nginx.
- El proxy sirve HTTP plano en el puerto 80 (instalación local). Para exponer
  NetBox fuera de un entorno de laboratorio, añade TLS al server de nginx.
- Si `firewalld` (RHEL/Rocky) o `ufw` (Ubuntu) están activos, se abre el
  puerto 80/tcp automáticamente.
