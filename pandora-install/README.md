# pandora-install

Playbook de Ansible para instalar **Pandora Open** desde su repositorio oficial
(`https://github.com/pandorafms/pandora-open`), compatible con
**Enterprise Linux 9** y **Ubuntu Server 22.04/24.04**.

## Componentes instalados

- Pandora Open Server + Tentacle Server (puerto 41121)
- Pandora Open Console en `/var/www/html/pandora_console` (servidor web central + PHP-FPM ≥ 8.2)
- Pandora Open Agent (unix) apuntando al servidor local
- MariaDB como backend (la misma instancia compartida del stack)

## Por qué no se usa `make install`

El procedimiento oficial (`git clone` + `make && sudo make install`) ejecuta
`extra/pandora_deploy.sh`, un instalador de tipo *appliance* que en un stack
integrado como este es destructivo:

- Instala y habilita su propio Apache (aborta si no puede arrancar; con el
  nginx central en el puerto 80 fallaría siempre).
- Instala `mysql-server` en Rocky (incompatible con la MariaDB del stack).
- **Desactiva SELinux, ufw y apparmor**, y detiene el servicio Docker
  (pararía Authelia, TACACS+ y Vaultwarden).
- Modifica `php.ini`, `sysctl`, `openssl.cnf` y el banner SSH globales.
- No es idempotente (falla si detecta una instalación previa).

Este playbook clona el mismo repositorio y replica los pasos útiles del
script (dependencias, consola, `pandora_server_installer`,
`pandora_agent_installer`, esquema `pandoradb.sql` + `pandoradb_data.sql`,
`config.php`, cron de la consola) respetando MariaDB, el servidor web central
y SELinux.

## Uso

```bash
# 1. Edita la configuración central (opcional)
vim ../config.yml

# 2. Ejecuta el playbook
ansible-playbook -i inventory.ini playbook.yml -K
```

## Acceso

| Servicio | URL | Credenciales |
| --- | --- | --- |
| Console | `http://<ip>/pandora_console/` | admin / `pandora_admin_password` |
| Data Server (Tentacle) | Puerto 41121 | — |

## Variables

Las variables se definen en [`../config.yml`](../config.yml) (sección Pandora FMS).
Los secretos autogenerados se guardan en `credentials/`.
