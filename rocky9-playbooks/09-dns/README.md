# Paso 09: Dominio y registros DNS en PowerDNS

Da de alta la zona del laboratorio en el PowerDNS instalado en el paso 03 y
publica un registro A por cada servicio de los pasos anteriores (`cacti`,
`poweradmin`, `zabbix`, `grafana`, `netbox`, `graylog`, `auth`, `vault`,
`tacacs` y `vpn`), todos apuntando a la IP de este servidor. Al final
verifica con `dig` que cada nombre resuelve.

El dominio por defecto es `prueba.local`; puede cambiarse como argumento:

```bash
sudo ./09-dns/install.sh                  # usa prueba.local
sudo ./09-dns/install.sh midominio.local  # usa otro dominio
```

También regenera la configuración del Recursor para que reenvíe **todas**
las zonas autoritativas existentes al Authoritative (puerto 5300). Nota: si
se vuelve a ejecutar el paso 03, su plantilla del Recursor solo incluye las
zonas de su `config.yml`; re-ejecuta este paso después para restaurar el
reenvío del dominio.

Para que los clientes usen estos nombres, configúrales la IP del servidor
como DNS.
