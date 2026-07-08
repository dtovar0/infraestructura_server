#!/usr/bin/env bash
set -Eeuo pipefail
readonly SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly PROJECT_DIR="$(dirname -- "${SCRIPT_DIR}")"
cd "${PROJECT_DIR}"
ansible-galaxy collection install -r requirements.yml
# Acepta argumentos extra de ansible-playbook (p. ej. -e '{"docker_services": [...]}')
ansible-playbook -i localhost, 08-docker-services/playbook.yml "$@"
