#!/usr/bin/env bash
set -Eeuo pipefail

readonly DOCKER_REPO_FILE="/etc/yum.repos.d/docker-ce.repo"

if [[ ${EUID} -ne 0 ]]; then
    echo "ERROR: ejecuta este script como root o mediante sudo." >&2
    exit 1
fi

if [[ ! -r /etc/os-release ]]; then
    echo "ERROR: no fue posible identificar el sistema operativo." >&2
    exit 1
fi

# shellcheck disable=SC1091
source /etc/os-release

if [[ ${ID:-} != "rocky" || ${VERSION_ID%%.*} != "9" ]]; then
    echo "ERROR: este script requiere Rocky Linux 9.x." >&2
    echo "Sistema detectado: ${PRETTY_NAME:-desconocido}" >&2
    exit 1
fi

echo "==> Actualizando ${PRETTY_NAME}"
dnf -y upgrade --refresh

echo "==> Habilitando los repositorios CRB y EPEL"
dnf config-manager --set-enabled crb
dnf -y install epel-release

echo "==> Instalando herramientas y dependencias base"
dnf -y install \
    ansible-core \
    bash-completion \
    bind-utils \
    chrony \
    curl \
    dnf-plugins-core \
    dnf-utils \
    firewalld \
    git \
    lsof \
    mysql \
    net-tools \
    nmap \
    policycoreutils-python-utils \
    python3 \
    python3-pip \
    rsync \
    tar \
    unzip \
    wget

# PHP, MySQL Server y el servidor web no se instalan en este paso:
# los provee el instalador de Pandora FMS (PHP 8.5 incluido).

echo "==> Configurando el repositorio oficial de Docker CE"
if [[ ! -f ${DOCKER_REPO_FILE} ]]; then
    dnf config-manager --add-repo \
        https://download.docker.com/linux/centos/docker-ce.repo
fi

dnf -y install \
    containerd.io \
    docker-buildx-plugin \
    docker-ce \
    docker-ce-cli \
    docker-compose-plugin

echo "==> Habilitando e iniciando servicios base"
systemctl enable --now chronyd
systemctl enable --now docker
systemctl enable --now firewalld

echo "==> Versiones instaladas"
python3 --version
ansible --version | head -n 1
mysql --version
docker --version
docker compose version

if dnf needs-restarting -r >/dev/null 2>&1; then
    echo "==> Instalación terminada. No se requiere reiniciar."
else
    echo "==> Instalación terminada. Reinicia el servidor antes del paso 01."
fi
