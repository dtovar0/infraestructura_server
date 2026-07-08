#!/usr/bin/env bash
# ==============================================================================
# Script de Instalación Completa de Playbooks - Rocky Linux 9
# ==============================================================================
# Este script ejecuta secuencialmente todos los playbooks y scripts de
# instalación del proyecto rocky9-playbooks.
# ==============================================================================

set -Eeuo pipefail

# Determinar el directorio base
readonly BASE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${BASE_DIR}"

# Validar permisos de root
if [[ ${EUID} -ne 0 ]]; then
    echo "ERROR: Este script debe ser ejecutado como root o mediante sudo." >&2
    exit 1
fi

# Configuración opcional del dominio DNS (paso 09)
DNS_DOMAIN="${1:-prueba.local}"

echo "======================================================================"
echo " Iniciando la instalación de todos los playbooks para Rocky Linux 9"
echo " Dominio DNS configurado: ${DNS_DOMAIN}"
echo "======================================================================"

# Lista de scripts de instalación a ejecutar en orden
declare -a SCRIPTS=(
    "00-dependencias/install.sh"
    "01-pandora/install.sh"
    "02-cacti/install.sh"
    "03-powerdns/install.sh"
    "04-zabbix/install.sh"
    "05-grafana/install.sh"
    "06-netbox/install.sh"
    "07-graylog/install.sh"
    "08-docker-services/install.sh"
)

# Ejecutar scripts del 00 al 08
for script in "${SCRIPTS[@]}"; do
    if [[ -f "${script}" ]]; then
        echo -e "\n----------------------------------------------------------------------"
        echo " EJECUTANDO: ${script}"
        echo "----------------------------------------------------------------------"
        chmod +x "${script}"
        ./"${script}"
    else
        echo "ADVERTENCIA: No se encontró el script: ${script}. Saltando..."
    fi
done

# Ejecutar el paso 09 con el dominio DNS
if [[ -f "09-dns/install.sh" ]]; then
    echo -e "\n----------------------------------------------------------------------"
    echo " EJECUTANDO: 09-dns/install.sh con dominio: ${DNS_DOMAIN}"
    echo "----------------------------------------------------------------------"
    chmod +x "09-dns/install.sh"
    ./09-dns/install.sh "${DNS_DOMAIN}"
else
    echo "ADVERTENCIA: No se encontró el script: 09-dns/install.sh. Saltando..."
fi

echo "======================================================================"
echo " ¡Instalación completada exitosamente!"
echo "======================================================================"
