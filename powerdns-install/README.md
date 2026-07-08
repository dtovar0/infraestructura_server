# Instalación local de PowerDNS + Poweradmin con Ansible

Playbook que instala en un solo nodo el stack DNS completo:

- **PowerDNS Authoritative** con backend MySQL (**MariaDB**, esquema `gmysql`),
  escuchando en `127.0.0.1:5300`
- **PowerDNS Recursor** escuchando en el puerto **53** para los clientes, que
  reenvía las zonas locales al autoritativo y resuelve el resto contra Internet
- **Poweradmin** (interfaz web de administración de PowerDNS) servido con
  nginx + PHP-FPM en el puerto 80, contra la misma base de datos
- API HTTP del autoritativo activada en `127.0.0.1:8081` (la usa Poweradmin y
  sirve para automatizar)

```
clientes ──▶ recursor :53 ──┬─▶ zonas locales ──▶ authoritative 127.0.0.1:5300 ──▶ MariaDB
                            └─▶ resto ──▶ Internet (resolución recursiva)
admin web ──▶ nginx :80 ──▶ Poweradmin ──▶ MariaDB / API pdns
```

## Sistemas soportados

- RHEL / Rocky Linux 8.10+ y 9 (PowerDNS desde EPEL)
- Ubuntu Server 22.04 (jammy) y 24.04 (noble)

## Requisitos

- Ansible 2.14+ en la máquina de control
- Colecciones: `ansible.posix`, `community.general` y `community.mysql`

```bash
ansible-galaxy collection install ansible.posix community.general community.mysql
```

- Poweradmin 4.x requiere **PHP 8.2+**: en Ubuntu 22.04 se instala desde el PPA
  `ondrej/php`; en 24.04 y RHEL/Rocky viene en los repos oficiales.

## Uso

```bash
cd powerdns-install

ansible-playbook -i inventory.ini playbook.yml -K

# Con tus zonas y contraseña del admin de Poweradmin:
ansible-playbook -i inventory.ini playbook.yml -K \
  -e '{"pdns_zones": ["midominio.local", "otro.local"]}' \
  -e poweradmin_admin_password='MiPasswordSegura'
```

Al terminar:

- DNS de clientes: `<ip-del-servidor>:53` (prueba: `dig @<ip> lab.local SOA`)
- Poweradmin: `http://<ip-del-servidor>/` con el usuario `admin` y la
  contraseña de `poweradmin_admin_password` (por defecto `admin` — cámbiala en
  cualquier instalación que no sea de pruebas)

## Variables principales

| Variable | Por defecto | Descripción |
|---|---|---|
| `pdns_zones` | `[lab.local]` | Zonas autoritativas: se crean con `pdnsutil` y el recursor las reenvía |
| `pdns_auth_port` | `5300` | Puerto del autoritativo (loopback) |
| `recursor_listen_address` | `0.0.0.0` | Dirección de escucha del recursor |
| `recursor_allow_from` | RFC1918 + loopback | Redes autorizadas a consultar el recursor |
| `pdns_manage_resolved` | `true` | En Ubuntu, desactiva el stub de systemd-resolved para liberar el puerto 53 |
| `poweradmin_version` | `4.2.4` | Versión de Poweradmin ([releases](https://github.com/poweradmin/poweradmin/releases)) |
| `poweradmin_admin_user` / `poweradmin_admin_password` | `admin` / `admin` | Usuario web de Poweradmin |

## Notas

- La contraseña de la base de datos, la clave de la API y la `session_key` de
  Poweradmin se generan la primera vez y se guardan en `credentials/` en la
  máquina de control. **Ese directorio está en `.gitignore`.**
- **Cada ejecución reinstala desde cero**: detiene los servicios, elimina la
  base de datos `powerdns`, su usuario y las instalaciones previas de
  Poweradmin, y lo recrea todo con las credenciales actuales. Las zonas de
  `pdns_zones` y los registros de `service_dns_records` se regeneran; los
  registros creados a mano en Poweradmin **se pierden** al reejecutar.
- El playbook instala tanto `recursor.conf` (recursor 4.x, Ubuntu 22.04) como
  `recursor.yml` (recursor 5.x, Ubuntu 24.04 / EPEL recientes): cada versión
  lee el suyo e ignora el otro.
- En Ubuntu, `systemd-resolved` ocupa el puerto 53 con su stub: el playbook lo
  desactiva con un drop-in, apunta el sistema al recursor local (`DNS=127.0.0.1`)
  y repunta `/etc/resolv.conf`. Desactívalo con `-e pdns_manage_resolved=false`
  (pero entonces el recursor no podrá arrancar en el puerto 53).
- El esquema MySQL de PowerDNS va incluido en `files/schema.mysql.sql`
  (esquema oficial 4.x) para no depender de rutas de documentación que cambian
  entre distros.
- Las versiones de PowerDNS son las de los repos de cada distro (EPEL en
  RHEL/Rocky). Si necesitas una versión concreta, PowerDNS publica repos
  oficiales en https://repo.powerdns.com/.
- El usuario `admin` de Poweradmin se crea directamente en la base de datos
  (hash bcrypt), por lo que el asistente `/install` no es necesario y se
  elimina.
