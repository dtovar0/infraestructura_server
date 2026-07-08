# zabbix-install

Playbook de Ansible para instalar **Zabbix Server 7.0 LTS** en local, compatible
con **RHEL/Rocky 8-9** y **Ubuntu Server 22.04/24.04**.

## Componentes instalados

- Zabbix Server 7.0 (backend MariaDB)
- Zabbix Frontend (nginx + PHP-FPM)
- Zabbix Agent 2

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
| Zabbix Web | `http://<ip>/` | Admin / zabbix (default de Zabbix) |
| Zabbix Agent | Puerto 10050 | — |
| Zabbix Server | Puerto 10051 | — |

## Variables

Las variables se definen en [`../config.yml`](../config.yml) (sección Zabbix).
Los secretos autogenerados (contraseña de BD) se guardan en `credentials/`.
