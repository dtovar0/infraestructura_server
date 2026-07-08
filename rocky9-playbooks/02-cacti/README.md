# Paso 02: Cacti

Este paso instala exclusivamente los componentes necesarios para Cacti sobre
Rocky Linux 9.x:

- Cacti 1.2.31 desde su publicación oficial;
- RRDTool, herramientas SNMP y extensión SNMP de PHP;
- extensión GMP y ajustes PHP requeridos por Cacti (`512M` de memoria y `60`
  segundos de ejecución);
- base de datos `cactidb` y esquema inicial;
- usuario MySQL `usr_cacti@localhost`, sin acceso remoto;
- configuración de PHP-FPM, Nginx y SELinux para Cacti;
- poller PHP nativo cada cinco minutos.

Al abrir `/cacti/` por primera vez, Cacti puede redirigir a su asistente
`/cacti/install/` para completar las validaciones de la aplicación. Esa ruta se
mantiene disponible; Nginx bloquea únicamente los directorios `cli`, `log` y
`scripts`.

`cacti-spine` no se instala. Se utiliza el poller PHP incluido con Cacti.

## Credenciales

La primera ejecución genera usuarios y contraseñas aleatorias y los conserva en
un único archivo local del controlador Ansible:

```text
rocky9-playbooks/credentials/cacti.yml
```

El archivo contiene `cacti_db_user`, `cacti_db_password`, `cacti_admin_user` y
`cacti_admin_password`, tiene permisos `0600` y está excluido de Git.

Antes de crear la base, el playbook valida el acceso a MySQL con una consulta
`SELECT 1` como root mediante el socket local y sin contraseña. Si esa prueba
falla, la instalación se detiene sin crear la base. La cuenta de la aplicación
se crea únicamente como `usr_cacti@localhost` y recibe todos los privilegios
sobre `cactidb.*`.

Cacti crea dentro de `cactidb` las tablas definidas por su esquema oficial. Sus
nombres no se modifican para conservar compatibilidad con la aplicación.

MySQL se configura con un buffer InnoDB de `1G`, escritura `O_DIRECT`, buffer de
join de `8M` y buffer de ordenamiento de `4M`. Estos valores pueden ajustarse con
las variables ubicadas al inicio del playbook según la memoria del servidor.
Para almacenamiento SSD también se configuran cuatro instancias del buffer,
32 hilos de lectura, 16 de escritura y capacidades de I/O de `5000/10000`.

## Ejecución

```bash
sudo ./02-cacti/install.sh
```

El playbook trabaja directamente contra `localhost`; no requiere inventario.

## Instalación existente

El playbook detecta la base, el usuario MySQL, la ruta web y la configuración de
Nginx. Si Cacti ya está presente, realiza automáticamente una instalación limpia:
elimina `usr_cacti@localhost`, la base `cactidb` con todas sus tablas, el fragmento
de Nginx, los archivos extraídos y el tarball. Después crea e importa todo otra
vez. No intenta desinstalar Cacti con DNF porque fue descargado como archivo.
Las credenciales almacenadas se conservan y se reutilizan.

## Cacti Spine

El único script de instalación ejecuta primero Cacti y después el playbook de
Spine. Este descarga la versión `1.2.31` desde el repositorio oficial de Cacti,
instala sus dependencias de desarrollo, la compila y la instala bajo
`/usr/local/spine`. Si ya existe, elimina el código fuente y el binario anterior
antes de recompilar; no desinstala paquetes con DNF.
Las dependencias incluyen `gcc`, `mysql-devel`, `net-snmp-devel`, `autoconf`,
`automake`, `libtool`, `dos2unix`, `help2man`, `make` y `openssl-devel`.

La instalación completa se ejecuta con un solo comando:

```bash
sudo ./02-cacti/install.sh
```

El playbook prueba la conexión con `cactidb`, genera `spine.conf` usando las
credenciales existentes y ejecuta una prueba del poller como `nginx`. Tras una
prueba correcta, selecciónalo desde **Configuration > Settings > Poller** en la
interfaz de Cacti.
