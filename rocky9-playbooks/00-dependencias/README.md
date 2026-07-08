# Paso 00: actualización y dependencias

Este paso es un script Bash porque una instalación nueva todavía no dispone de
Ansible. El script:

- valida que el destino sea Rocky Linux 9;
- actualiza todos los paquetes instalados;
- habilita CRB e instala el repositorio EPEL;
- instala herramientas de red y administración;
- instala Ansible Core;
- agrega el repositorio oficial de Docker e instala Docker CE, Buildx y Compose;
- habilita `chronyd`, `firewalld` y `docker`.

PHP, MySQL Server y el servidor web no se instalan en este paso: los provee el
instalador de Pandora FMS (paso 01), que incluye PHP 8.5.

## Paquetes corregidos

- `biind-utils` se llama `bind-utils`.
- En Rocky Linux se usa `python3`, no el nombre genérico `python`.
- Se instala `ansible-core`, que es el paquete disponible en AppStream.
- Docker CE requiere su propio repositorio y varios paquetes; no se instala como
  un único paquete llamado `docker`.

## Ejecución

Ejecuta el script directamente dentro del servidor Rocky Linux:

```bash
cd rocky9-playbooks
sudo ./00-dependencias/install.sh
```

La actualización del kernel puede requerir reiniciar el servidor. El playbook
lo reporta al final, pero no reinicia automáticamente. Una vez terminado,
`ansible-core` estará disponible para ejecutar los siguientes pasos.
