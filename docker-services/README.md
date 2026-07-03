# Servicios en Docker: Authelia, TACACS+, Vaultwarden y WireGuard

Cada servicio tiene su carpeta con su `docker-compose.yml` (y sus plantillas de
configuración). El playbook instala **Docker Engine + compose plugin** desde
los repositorios oficiales de Docker y despliega cada servicio en
`/opt/docker/<servicio>` en el nodo destino.

```text
docker-services/
├── playbook.yml          # instala Docker y despliega todo
├── authelia/             # SSO / autenticación (puerto 9091)
├── tacacs/               # TACACS+ para equipos de red (puerto 49/tcp)
├── vaultwarden/          # gestor de contraseñas Bitwarden (puerto 8222)
└── wireguard/            # VPN WireGuard (puerto 51820/udp)
```

## Sistemas soportados

- RHEL / Rocky Linux 8 y 9
- Ubuntu Server 22.04 (jammy) y 24.04 (noble)

## Requisitos

- Ansible 2.14+ y la colección `community.docker`:

```bash
ansible-galaxy collection install community.docker
```

## Uso

```bash
cd docker-services

# Todo el stack:
ansible-playbook -i inventory.ini playbook.yml -K

# Solo algunos servicios:
ansible-playbook -i inventory.ini playbook.yml -K \
  -e '{"docker_services": ["vaultwarden", "wireguard"]}'
```

## Servicios

| Servicio | Imagen | Acceso | Credenciales por defecto |
| --- | --- | --- | --- |
| Authelia | `authelia/authelia:4.39` | `http://<ip>:9091` | `admin` / `authelia_admin_password` (def. `admin`) |
| TACACS+ | `dchidell/docker-tacacs` | puerto `49/tcp` | usuarios `admin`/`operador`, clave en `credentials/tacacs_key` |
| Vaultwarden | `vaultwarden/server:latest` | `http://<ip>:8222` | registro abierto; panel `/admin` con token de `credentials/` |
| WireGuard | `lscr.io/linuxserver/wireguard` | `51820/udp` | configs y QR de los peers en `/opt/docker/wireguard/config/peer*/` |

## Notas por servicio

- **Authelia**: configuración mínima con usuarios en archivo
  (`users_database.yml`) y SQLite. El hash argon2 del admin se genera con el
  propio contenedor la primera vez. Está pensado para integrarse después con
  un reverse proxy con TLS (`authelia_url` usa `https://auth.<dominio>`);
  ajusta `authelia_domain` a tu dominio real.
- **TACACS+**: imagen comunitaria con el `tac_plus` de Marc Huber. Los
  usuarios/grupos se definen en `tacacs/tac_user.cfg.j2` (grupos `priv-15` y
  `priv-1` para IOS). Cambia las contraseñas con
  `-e tacacs_admin_password=... -e tacacs_readonly_password=...`.
- **Vaultwarden**: tras crear tu cuenta pon `vaultwarden_signups_allowed: false`
  y vuelve a ejecutar. Para producción sirve HTTPS por delante (los clientes
  Bitwarden exigen TLS salvo en localhost) y considera hashear el
  `ADMIN_TOKEN` con argon2 (`vaultwarden hash`).
- **WireGuard**: genera `wireguard_peers` clientes automáticamente (configs y
  códigos QR en `/opt/docker/wireguard/config/peer*/`). Requiere el módulo
  `wireguard` del kernel: incluido en Ubuntu y RHEL/Rocky 9; en **Rocky 8**
  instala antes `kmod-wireguard` desde ELRepo.

## Integraciones (AD / SSO)

Se controlan desde el `config.yml` de la raíz del repo:

- **`ad_enabled: true`**: Authelia pasa de usuarios en archivo a LDAP contra
  Active Directory, y TACACS+ autentica usuarios de AD vía MAVIS
  (`mavis_tacplus_ldap.pl`, incluido en la imagen). La autorización TACACS+
  es por grupo de AD: los usuarios de `ad_tacacs_admin_group` reciben
  priv-lvl 15 y los de `ad_tacacs_readonly_group` priv-lvl 1. Los usuarios
  locales del `tac_user.cfg` siguen funcionando.
- **`sso_enabled: true`**: Authelia se convierte en proveedor OIDC para
  NetBox y Vaultwarden. El playbook genera la clave RSA de firma, hashea los
  client secrets (pbkdf2) con el propio contenedor y registra los clientes.
  Los secretos en claro quedan en `credentials/` de la raíz del repo, que es
  de donde los lee también `netbox-install`.

Para el SSO hacen falta DNS y TLS delante de los servicios (las URLs
`*_public_url` del config). El SSO de Vaultwarden requiere la versión 1.34+
(la imagen `latest` ya lo incluye).

## Secretos

Los secretos generados (clave TACACS, token admin de Vaultwarden, secretos de
Authelia) se crean la primera vez y se guardan en `credentials/` en la máquina
de control para que el playbook sea idempotente. **Ese directorio está en
`.gitignore` — no lo subas a git.**

## Firewall

Docker publica los puertos manipulando iptables directamente, por lo que las
reglas de ufw/firewalld **no aplican** a los puertos publicados. Si necesitas
restringir el acceso, usa la sintaxis `127.0.0.1:puerto:puerto` en el compose
o la cadena `DOCKER-USER` de iptables.
