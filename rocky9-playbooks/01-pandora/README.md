# Paso 01: Pandora Open

Instala Pandora Open (consola, servidor, Tentacle y agente local) usando el
procedimiento oficial del repositorio
<https://github.com/pandorafms/pandora-open> para Rocky Linux/RHEL 9:

```bash
cd /opt
sudo dnf install -y make tar git git-lfs rsync nano sed
git clone https://github.com/pandorafms/pandora-open.git
make
make install
```

El `make install` oficial instala el stack completo: MySQL Server, PHP 8.5,
Apache, la consola, el servidor, Tentacle y el agente. Por eso el paso
`00-dependencias` ya no instala PHP, MySQL Server ni servidor web, y este
paso corre justo después de él.

## Ajustes sobre `extra/pandora_deploy.sh`

Antes del `make install`, el playbook parchea los valores por defecto del
script de despliegue oficial:

- `PANDORA_CONSOLE=/var/www/pandora/pandora_console` (la carpeta
  `/var/www/pandora` se crea antes de ejecutar el instalador);
- el destino de la copia de la consola (`cp -Ra pandora_console ...`), que
  está hardcodeado a `/var/www/html/` y no obedece a `$PANDORA_CONSOLE`;
- `TZ="America/Monterrey"`;
- `DBNAME=pandoradb` y `DBUSER=usr_pandora`, siguiendo la nomenclatura del
  proyecto;
- `DBPASS` y `DBROOTPASS` dejan de ser las contraseñas de fábrica
  (`Pandor4_`): se generan aleatoriamente la primera vez y se guardan en
  `credentials/pandora.yml`.

## Instalación previa

Antes de instalar, el playbook comprueba si existe una instalación completa
(el marcador es `include/config.php` de la consola, que el instalador genera
después de cargar la base). Si la hay, no reinstala. Si encuentra restos de
una instalación incompleta, los borra y reinstala desde cero: detiene los
servicios, desinstala servidor y agente con los desinstaladores oficiales
(`--uninstall`), borra la base de datos y el usuario previos, y elimina las
consolas y los directorios de datos (`/etc/pandora`, `/var/spool/pandora`,
`/var/log/pandora`).

El precheck del instalador se desactiva con un parche (`SKIP_PRECHECK=1` en
el propio script), porque el Makefile invoca el deploy con `sudo` y las
variables de entorno no le llegan; la revisión de instalación previa la hace
el playbook.

Cuando el `make install` termina, el playbook sustituye Apache por Nginx:
detiene y borra `httpd`, instala `nginx` y publica la consola en
`/pandora_console/` a través del PHP-FPM que dejó el instalador. Como ese
PHP-FPM viene configurado para Apache, también se ajusta:

- `/etc/php-fpm.d/www.conf`: `user = nginx` y `group = nginx`;
- la consola pasa a ser propiedad de `nginx` (el instalador la deja como
  `apache`, con `config.php` en 0600);
- `/var/lib/php/session`, `wsdlcache` y `opcache` pasan al grupo `nginx`
  para que PHP pueda escribir las sesiones.

## SELinux

El instalador oficial desactiva SELinux (`setenforce 0` y
`SELINUX=disabled`). Después del `make install` el playbook lo reactiva y
corrige los valores para que la consola funcione en modo enforcing:

- restablece `SELINUX=enforcing` en `/etc/selinux/config`;
- habilita los booleanos `httpd_can_network_connect`,
  `httpd_can_network_connect_db` y `httpd_can_sendmail`;
- etiqueta `/var/www/pandora` y `/var/spool/pandora` como
  `httpd_sys_rw_content_t` y aplica `restorecon`;
- ejecuta `setenforce 1` (funciona sin reiniciar porque el instalador solo
  deja el kernel en modo permisivo).

El servidor de datos Tentacle escucha en el puerto `41121/tcp`.

## Credenciales

`credentials/pandora.yml` guarda la URL de la consola y todos los accesos:
usuario y contraseña del `admin` de la consola (se genera una contraseña
propia y se restablece en cada corrida; no queda el `admin/pandora` de
fábrica), y el nombre, usuario y contraseñas de la base de datos, incluido
el root de MySQL. Los demás pasos que necesiten MySQL toman
`pandora_db_root_password` de este archivo.

```bash
sudo ./01-pandora/install.sh
```
