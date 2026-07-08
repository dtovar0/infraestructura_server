# Paso 03: PowerDNS, Recursor y Poweradmin

Instala en Rocky Linux 9:

- PowerDNS Authoritative con backend MySQL en `127.0.0.1:5300`;
- PowerDNS Recursor en `127.0.0.1:5301`;
- dnsdist como punto de entrada en el puerto 53 (con caché y ACL) para las
  redes privadas autorizadas, balanceando hacia el Recursor;
- Poweradmin 4.2.4 en `/poweradmin/` sin interferir con Cacti.

Usa la base `pdnsdb`, el usuario local `usr_pdns` y guarda todos los usuarios,
contraseñas y claves en `credentials/powerdns.yml` con permisos `0600`.
El esquema inicial se identifica por la sentencia `CREATE TABLE domains`; los
scripts SQL de migración del paquete nunca se aplican sobre una base vacía.

Cada ejecución reconstruye todo sin preguntar: desinstala y reinstala los
paquetes DNS (pdns, pdns-backend-mysql, pdns-recursor y dnsdist) partiendo
de configuración de fábrica, y recrea la base, usuarios, configuración y
archivos. Este paso no crea zonas: el dominio y sus registros se dan de
alta en el paso `09-dns`. Edita las redes permitidas en
`03-powerdns/config.yml` antes de ejecutar:

```bash
sudo ./03-powerdns/install.sh
```
