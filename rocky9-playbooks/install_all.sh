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

usage() {
    cat <<'EOF'
Uso: sudo ./install_all.sh [dominio] [--skip-step <paso>]... [--skip-docker <servicio>]...

  dominio                Dominio DNS que usa el paso 09-dns (por defecto: prueba.local)
  --skip-step <paso>     Omite un paso completo. Acepta el nombre corto o la
                         carpeta (p. ej. "zabbix" o "04-zabbix"). Repetible.
  --skip-docker <svc>    Omite un servicio del paso 08-docker-services:
                         authelia, tacacs, vaultwarden o wireguard. Repetible.
  -h, --help             Muestra esta ayuda.

Ejemplo:
  sudo ./install_all.sh midominio.com --skip-step zabbix --skip-docker wireguard

Nota: 00-dependencias y 01-pandora instalan la base (Ansible, Docker, MySQL,
PHP y Nginx) que usan los demás pasos; omitirlos solo tiene sentido si ya
están instalados.
EOF
}

# Servicios que despliega 08-docker-services (deben coincidir con su playbook)
readonly DOCKER_SERVICES_ALL=(authelia tacacs vaultwarden wireguard)

DNS_DOMAIN="prueba.local"
SKIP_STEPS=()
SKIP_DOCKERS=()

while [[ $# -gt 0 ]]; do
    case "$1" in
        --skip-step)
            [[ $# -ge 2 ]] || { echo "ERROR: --skip-step requiere un valor." >&2; exit 1; }
            SKIP_STEPS+=("$2")
            shift 2
            ;;
        --skip-docker)
            [[ $# -ge 2 ]] || { echo "ERROR: --skip-docker requiere un valor." >&2; exit 1; }
            SKIP_DOCKERS+=("$2")
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        -*)
            echo "ERROR: opción desconocida: $1" >&2
            usage
            exit 1
            ;;
        *)
            DNS_DOMAIN="$1"
            shift
            ;;
    esac
done

# Validar permisos de root
if [[ ${EUID} -ne 0 ]]; then
    echo "ERROR: Este script debe ser ejecutado como root o mediante sudo." >&2
    exit 1
fi

# Validar los nombres pasados a --skip-docker
for s in "${SKIP_DOCKERS[@]}"; do
    ok=0
    for svc in "${DOCKER_SERVICES_ALL[@]}"; do
        [[ "$s" == "$svc" ]] && ok=1
    done
    if [[ $ok -eq 0 ]]; then
        echo "ERROR: --skip-docker '$s' no existe. Servicios: ${DOCKER_SERVICES_ALL[*]}" >&2
        exit 1
    fi
done

# El paso se omite si --skip-step coincide con la carpeta (04-zabbix) o con
# su nombre corto (zabbix).
step_skipped() {
    local dir="$1" base="${1#*-}" s
    for s in "${SKIP_STEPS[@]}"; do
        [[ "$s" == "$dir" || "$s" == "$base" ]] && return 0
    done
    return 1
}

# Servicios Docker que sí se despliegan (todos menos los de --skip-docker)
DOCKER_SERVICES_KEPT=()
for svc in "${DOCKER_SERVICES_ALL[@]}"; do
    keep=1
    for s in "${SKIP_DOCKERS[@]}"; do
        [[ "$s" == "$svc" ]] && keep=0
    done
    [[ $keep -eq 1 ]] && DOCKER_SERVICES_KEPT+=("$svc")
done

echo "======================================================================"
echo " Iniciando la instalación de todos los playbooks para Rocky Linux 9"
echo " Dominio DNS configurado: ${DNS_DOMAIN}"
[[ ${#SKIP_STEPS[@]} -gt 0 ]] && echo " Pasos omitidos: ${SKIP_STEPS[*]}"
[[ ${#SKIP_DOCKERS[@]} -gt 0 ]] && echo " Servicios Docker omitidos: ${SKIP_DOCKERS[*]}"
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
    step_dir="${script%%/*}"

    if step_skipped "${step_dir}"; then
        echo -e "\n>> OMITIDO (--skip-step): ${step_dir}"
        continue
    fi

    if [[ ! -f "${script}" ]]; then
        echo "ADVERTENCIA: No se encontró el script: ${script}. Saltando..."
        continue
    fi

    # El paso 08 recibe la lista de servicios Docker cuando hay omitidos
    extra_args=()
    if [[ "${step_dir}" == "08-docker-services" && ${#SKIP_DOCKERS[@]} -gt 0 ]]; then
        if [[ ${#DOCKER_SERVICES_KEPT[@]} -gt 0 ]]; then
            services_json="$(printf '"%s",' "${DOCKER_SERVICES_KEPT[@]}")"
            services_json="[${services_json%,}]"
        else
            services_json="[]"
        fi
        extra_args=(-e "{\"docker_services\": ${services_json}}")
    fi

    echo -e "\n----------------------------------------------------------------------"
    echo " EJECUTANDO: ${script}"
    echo "----------------------------------------------------------------------"
    chmod +x "${script}"
    ./"${script}" "${extra_args[@]}"
done

# Ejecutar el paso 09 con el dominio DNS
if step_skipped "09-dns"; then
    echo -e "\n>> OMITIDO (--skip-step): 09-dns"
elif [[ -f "09-dns/install.sh" ]]; then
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
