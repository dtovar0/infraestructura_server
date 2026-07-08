# Instalación y validación paso a paso

Esta ruta ejecuta un solo componente por vez. Cada etapa:

1. crea `credentials.yml` con contraseñas aleatorias si todavía no existe;
2. conserva esas credenciales en las siguientes ejecuciones;
3. detiene y elimina únicamente el componente elegido, sus datos y su base;
4. instala nuevamente ese componente sin afectar las demás etapas;
5. realiza una validación funcional y falla si la aplicación no responde.

No se incluye `cleanup-install`: nunca se destruye una instalación por defecto.

## Uso

```bash
cd instalacion-paso-a-paso
sudo python3 install_dependencies.py
python3 run_step.py backup
python3 run_step.py mariadb      # dependencia compartida, ejecutar una sola vez
python3 run_step.py netbox
python3 run_step.py powerdns
python3 run_step.py graylog
python3 run_step.py grafana
python3 run_step.py docker-services
python3 run_step.py zabbix       # opcional
python3 run_step.py pandora      # opcional
python3 run_step.py cacti        # opcional
python3 run_step.py webserver
python3 run_step.py vhosts       # publica aplicaciones y habilita HTTPS
python3 run_step.py validation
```

`install_dependencies.py` es el único responsable de instalar y arrancar el
runtime PHP-FPM compartido y sus extensiones. Poweradmin, Zabbix, Pandora y
Cacti solamente verifican que el socket requerido exista.

Detente ante cualquier `ETAPA FALLIDA`. La salida se guarda en `logs/`.
Las credenciales se consultan localmente en `credentials.yml` (modo `0600`) y
no se incorporan a Git.

La etapa `webserver` instala únicamente Nginx o Apache. La etapa independiente
`vhosts` publica cada nombre en HTTP/80 y HTTPS/443, abre ambos servicios en el
firewall activo y genera inicialmente un certificado SAN autofirmado. Sustituye
las rutas `ssl_certificate_*` por un certificado confiable cuando haya DNS real.
Cacti también se publica directamente como `http://<ip>/cacti/` para permitir
el acceso inicial antes de configurar DNS.

Para revisar sintaxis sin instalar:

```bash
python3 run_step.py cacti --check
```
