# Instalación local de Grafana con Ansible

Playbook que instala **Grafana OSS** desde los repositorios oficiales de
Grafana Labs y lo deja escuchando en el puerto 3000.

## Sistemas soportados

- RHEL / Rocky Linux 8 y 9
- Ubuntu Server 22.04 (jammy) y 24.04 (noble)

## Requisitos

- Ansible 2.14+ en la máquina de control
- Colecciones: `ansible.posix` y `community.general`

```bash
ansible-galaxy collection install ansible.posix community.general
```

## Uso

```bash
cd grafana-install

ansible-playbook -i inventory.ini playbook.yml -K

# Cambiando la contraseña inicial del admin:
ansible-playbook -i inventory.ini playbook.yml -K \
  -e grafana_admin_password='MiPasswordSegura'
```

Al terminar, la interfaz web queda en `http://<ip-del-servidor>:3000` con el
usuario `admin` y la contraseña de `grafana_admin_password` (por defecto
`admin` — Grafana te pedirá cambiarla en el primer login si la dejas así).

## Variables principales

| Variable | Por defecto | Descripción |
|---|---|---|
| `grafana_http_port` | `3000` | Puerto de la interfaz web |
| `grafana_admin_password` | `admin` | Contraseña inicial del admin |
| `grafana_package` | `grafana` | Paquete a instalar (`grafana` = última estable; `grafana-enterprise` también es válido) |

## Notas

- La `admin_password` de `grafana.ini` **solo aplica en la primera
  inicialización** de la base de datos de Grafana. Para cambiarla después,
  hazlo desde la web o con:
  `sudo grafana-cli admin reset-admin-password 'NuevaPassword'`
- El repositorio oficial publica siempre la última versión estable. Para fijar
  una rama concreta usa `grafana_package` (p. ej. `grafana-11.6.*` en dnf).
- Si `firewalld` (RHEL/Rocky) o `ufw` (Ubuntu) están activos, se abre el
  puerto 3000/tcp automáticamente.
- Grafana OSS incluye de serie los datasources de Prometheus, Loki, MySQL,
  PostgreSQL, Elasticsearch, etc.; se configuran desde la web o aprovisionando
  YAML en `/etc/grafana/provisioning/`.
