# cacti-install

Playbook de Ansible para instalar **Cacti 1.2.x desde el tarball oficial**, compatible con
**RHEL/Rocky 8-9** y **Ubuntu Server 22.04/24.04**.

## Componentes instalados

- Cacti descargado desde `files.cacti.net`
- Poller PHP nativo de Cacti ejecutado cada cinco minutos
- MariaDB como backend (con ajustes InnoDB para Cacti)
- SNMP daemon
- RRDTool
- nginx + PHP-FPM
- Cron del poller (cada 5 minutos)

## Uso

```bash
# 1. Edita la configuración central (opcional)
vim ../config.yml

# 2. Ejecuta el playbook
ansible-playbook -i inventory.ini playbook.yml -K
```

## Acceso

| Servicio | URL | Credenciales |
|----------|-----|-------------|
| Cacti Web | `http://<ip>/cacti/` | admin / admin |

## Variables

Las variables se definen en [`../config.yml`](../config.yml) (sección Cacti).
Los secretos autogenerados se guardan en `credentials/`.

`cacti_version` controla la versión descargada (por defecto `1.2.31`) y la
aplicación queda publicada mediante el enlace estable `/var/www/cacti`.
