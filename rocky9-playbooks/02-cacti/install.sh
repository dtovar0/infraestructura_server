#!/usr/bin/env bash
set -Eeuo pipefail

readonly SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly PROJECT_DIR="$(dirname -- "${SCRIPT_DIR}")"

cd "${PROJECT_DIR}"

ansible-galaxy collection install -r requirements.yml
ansible-playbook -i localhost, 02-cacti/playbook.yml
ansible-playbook -i localhost, 02-cacti/playbook-spine.yml
