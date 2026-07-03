# Instalación local de Graylog con Ansible

Playbook que instala el stack completo de Graylog en un solo nodo:

- **MongoDB 7.0** (base de datos de configuración)
- **OpenSearch 2.x** (almacén de logs, modo nodo único, plugin de seguridad desactivado)
- **graylog-server 6.1** (trae su propia JVM, no hace falta instalar Java)

## Sistemas soportados

- RHEL / Rocky Linux 8 y 9
- Ubuntu Server 22.04 (jammy) y 24.04 (noble)

## Requisitos

- Ansible 2.14+ en la máquina de control
- Colecciones: `ansible.posix` y `community.general`

```bash
ansible-galaxy collection install ansible.posix community.general
```

- Mínimo recomendado en el nodo destino: 4 GB de RAM (OpenSearch usa 1 GB de heap por defecto, ajustable con `opensearch_heap`).

## Uso

```bash
cd graylog-install

# Instalación local (localhost):
ansible-playbook -i inventory.ini playbook.yml -K

# Cambiando la contraseña del admin de la web:
ansible-playbook -i inventory.ini playbook.yml -K \
  -e graylog_root_password='MiPasswordSegura'
```

Al terminar, la interfaz web queda en `http://<ip-del-servidor>:9000` con el
usuario `admin` y la contraseña definida en `graylog_root_password`
(por defecto `admin` — cámbiala en cualquier instalación que no sea de pruebas).

## Variables principales

| Variable | Por defecto | Descripción |
|---|---|---|
| `graylog_version` | `6.1` | Rama del repositorio de Graylog (6.1, 6.2, ...) |
| `mongodb_version` | `7.0` | Versión de MongoDB |
| `opensearch_heap` | `1g` | Heap de la JVM de OpenSearch (`-Xms`/`-Xmx`) |
| `graylog_root_password` | `admin` | Contraseña del usuario `admin` de la web |
| `graylog_http_bind` | `0.0.0.0:9000` | Dirección de escucha de la interfaz web |

## Notas

- El `password_secret` de Graylog se genera automáticamente la primera vez y se
  guarda en `credentials/graylog_password_secret` (en la máquina de control)
  para que ejecuciones posteriores sean idempotentes. **No subas ese directorio
  a git.**
- Si `firewalld` (RHEL/Rocky) o `ufw` (Ubuntu) están activos, se abre el puerto
  9000/tcp automáticamente. Los puertos de inputs (p. ej. 1514 para syslog) hay
  que abrirlos aparte cuando crees el input en la web.
- OpenSearch se instala con el plugin de seguridad desactivado y escuchando solo
  en `127.0.0.1`, que es la configuración recomendada por Graylog para
  instalaciones de un solo nodo. No expongas el puerto 9200.
- En RHEL/Rocky con SELinux en modo `enforcing` la instalación estándar funciona
  con los puertos por defecto; si cambias `http_bind_address` a otro puerto,
  puede que necesites `semanage port`.
