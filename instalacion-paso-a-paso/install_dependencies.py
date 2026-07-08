#!/usr/bin/env python3
"""Instala dependencias del nodo de control para la instalación por etapas."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REQUIREMENTS = ROOT / "integracion" / "requirements.txt"
VENV = ROOT / "integracion" / ".venv"
COLLECTIONS = (
    "ansible.posix",
    "community.general",
    "community.postgresql",
    "community.mysql",
    "community.docker",
)


def run(command: list[str]) -> None:
    print("+", " ".join(command), flush=True)
    subprocess.run(command, check=True)


def os_family() -> str:
    data: dict[str, str] = {}
    for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            data[key] = value.strip().strip('"').lower()
    identities = {data.get("ID", ""), *data.get("ID_LIKE", "").split()}
    if identities & {"debian", "ubuntu"}:
        return "debian"
    if identities & {"rhel", "rocky", "centos", "fedora", "almalinux"}:
        return "rhel"
    raise RuntimeError(f"Distribución no soportada: {data.get('PRETTY_NAME', 'desconocida')}")


def install_linux_dependencies(family: str) -> None:
    if family == "debian":
        run(["apt-get", "update"])
        run([
            "apt-get", "install", "-y",
            "ansible", "ca-certificates", "curl", "dnsutils", "git", "net-tools", "openssh-client",
            "openssl", "python3", "python3-pip", "python3-venv",
            "python3-yaml", "rsync", "sshpass", "tar", "unzip",
        ])
        release = Path("/etc/os-release").read_text(encoding="utf-8").lower()
        php_version = "8.3" if ('id=ubuntu' in release and 'version_id="24.04"' in release) else "8.2"
        if 'id=ubuntu' in release and php_version == "8.2":
            run(["apt-get", "install", "-y", "software-properties-common"])
            run(["add-apt-repository", "-y", "ppa:ondrej/php"])
            run(["apt-get", "update"])
        php_packages = [
            f"php{php_version}-{extension}" for extension in
            ("fpm", "cli", "mysql", "gd", "curl", "xml", "mbstring", "ldap", "snmp", "zip", "intl")
        ]
        run(["apt-get", "install", "-y", *php_packages])
        run(["systemctl", "enable", "--now", f"php{php_version}-fpm"])
    else:
        run(["dnf", "install", "-y", "epel-release"])
        run([
            "dnf", "install", "-y",
            "ansible-core", "bind-utils", "ca-certificates", "curl", "git", "net-tools", "openssh-clients",
            "openssl", "python3", "python3-pip", "python3-pyyaml",
            "rsync", "sshpass", "tar", "unzip",
        ])
        run(["dnf", "-y", "module", "reset", "php"])
        run(["dnf", "-y", "module", "enable", "php:8.2"])
        run(["dnf", "install", "-y", "php-fpm", "php-cli", "php-mysqlnd", "php-gd",
             "php-xml", "php-mbstring", "php-ldap", "php-snmp", "php-zip", "php-intl",
             "php-process"])
        run(["systemctl", "enable", "--now", "php-fpm"])


def install_ansible_collections() -> None:
    galaxy = shutil.which("ansible-galaxy")
    if not galaxy:
        raise RuntimeError("ansible-galaxy no quedó disponible después de instalar Ansible")
    run([galaxy, "collection", "install", "--upgrade", *COLLECTIONS])


def install_python_dependencies() -> None:
    if not REQUIREMENTS.is_file():
        raise RuntimeError(f"No existe {REQUIREMENTS}")
    if not (VENV / "bin" / "python").exists():
        run([sys.executable, "-m", "venv", str(VENV)])
    python = str(VENV / "bin" / "python")
    run([python, "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"])
    run([python, "-m", "pip", "install", "--upgrade", "-r", str(REQUIREMENTS)])


def validate_php() -> None:
    result = subprocess.run(["php", "-m"], check=True, text=True, capture_output=True)
    loaded = {line.strip().lower() for line in result.stdout.splitlines()}
    required = {"curl", "gd", "intl", "ldap", "mbstring", "mysqli", "snmp", "xml", "zip"}
    missing = sorted(required - loaded)
    if missing:
        raise RuntimeError("PHP quedó incompleto; faltan módulos: " + ", ".join(missing))
    print("PHP compartido validado: " + ", ".join(sorted(required)))


def main() -> int:
    if os.geteuid() != 0:
        print(f"Ejecuta con sudo: sudo {Path(__file__).resolve()}", file=sys.stderr)
        return 1
    try:
        family = os_family()
        print(f"Familia detectada: {family}")
        install_linux_dependencies(family)
        validate_php()
        install_ansible_collections()
        install_python_dependencies()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print("Dependencias Linux, Ansible y Python instaladas correctamente.")
    print(f"Entorno Python: {VENV}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
