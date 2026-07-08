#!/usr/bin/env bash
set -Eeuo pipefail
readonly SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly PROJECT_DIR="$(dirname -- "${SCRIPT_DIR}")"
readonly DNS_DOMAIN="${1:-prueba.local}"
cd "${PROJECT_DIR}"
ansible-galaxy collection install -r requirements.yml
ansible-playbook -i localhost, 09-dns/playbook.yml -e "dns_domain=${DNS_DOMAIN}"
