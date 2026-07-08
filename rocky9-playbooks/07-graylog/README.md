# Paso 07: Graylog

Instala la pila completa de Graylog para Rocky Linux/RHEL 9: MongoDB 7.0,
OpenSearch 2.x (nodo único, sin plugin de seguridad, solo en localhost) y
`graylog-server` desde los repositorios oficiales.

La contraseña del usuario `admin`, el `password_secret` y la contraseña
inicial de OpenSearch se generan automáticamente y se guardan en
`credentials/graylog.yml`.

La interfaz queda disponible en `/graylog/` detrás del Nginx existente,
conviviendo con el resto de servicios. Graylog solo escucha en
`127.0.0.1:9000`.

Los puertos de las entradas (inputs) que configures después — p. ej.
`1514/tcp` para Syslog o `12201/tcp` para GELF — deben abrirse en firewalld
manualmente.

```bash
sudo ./07-graylog/install.sh
```
