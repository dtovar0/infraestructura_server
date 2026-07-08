# Paso 08: Servicios Docker

Despliega con Docker Compose (instalado en el paso 01) los servicios:

| Servicio    | Puerto        | Descripción                            |
| ----------- | ------------- | -------------------------------------- |
| Authelia    | 9091/tcp      | Portal de autenticación                |
| TACACS+     | 49/tcp        | AAA para equipos de red                |
| Vaultwarden | 8222/tcp      | Gestor de contraseñas (Bitwarden)      |
| WireGuard   | 51820/udp     | VPN (configs de peers en `config/`)    |

Cada servicio vive en `/opt/docker/<servicio>` con su `docker-compose.yml` y
su `Dockerfile` a la mano. La imagen de cada servicio se compila localmente
como `infra-<servicio>:local` a partir de la imagen base del registro; para
personalizarla edita el `Dockerfile` de la carpeta y vuelve a ejecutar el
playbook. Una unidad systemd `infra-<servicio>.service` levanta cada
servicio al arrancar el sistema.

Todas las contraseñas y secretos se generan automáticamente y se guardan en
`credentials/docker-services.yml`.

```bash
sudo ./08-docker-services/install.sh
```

Para desplegar solo algunos servicios:

```bash
sudo ansible-playbook -i localhost, 08-docker-services/playbook.yml \
  -e '{"docker_services": ["vaultwarden", "wireguard"]}'
```
