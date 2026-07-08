#!/usr/bin/env python3
"""
cli_install.py — Instalador interactivo por línea de comandos.

Este script:
1. Instala dependencias necesarias (pip, colecciones de Ansible, etc.).
2. Pregunta qué herramientas opcionales se desean instalar:
   - Monitoreo: Zabbix, Pandora FMS, Cacti o Ninguna (máximo una).
   - VPN: WireGuard (Sí/No).
   - Componentes forzosos: NetBox, PowerDNS, Graylog, Grafana, Authelia, TACACS+, Vaultwarden.
3. Genera o modifica 'config.yml' con la configuración seleccionada.
4. Muestra un resumen con las credenciales por defecto de todos los servicios.
"""

import sys
import subprocess
import shutil
import getpass
import hashlib
import json
import os
import re
import secrets
import socket
import string
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = REPO_ROOT / "config.yml"
REQUIREMENTS_PATH = REPO_ROOT / "integracion" / "requirements.txt"
INTEGRATION_VENV = REPO_ROOT / "integracion" / ".venv"
CREDENTIALS_DIR = REPO_ROOT / "credentials"
CREDENTIALS_PATH = CREDENTIALS_DIR / "installation_credentials.yml"
INSTALL_STATE_PATH = CREDENTIALS_DIR / ".installation_state.json"
LOCAL_BACKUP_ROOT = REPO_ROOT / "backups"
LOGS_DIR = REPO_ROOT / "logs"
INSTALLATION_STATE_VERSION = 2

# Colores para salida en terminal
BLUE = "\033[94m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BOLD = "\033[1m"
END = "\033[0m"

def print_step(msg):
    print(f"\n{BLUE}{BOLD}=== {msg} ==={END}")

def print_success(msg):
    print(f"{GREEN}✔ {msg}{END}")

def print_warning(msg):
    print(f"{YELLOW}⚠ {msg}{END}")

def print_error(msg):
    print(f"{RED}✘ {msg}{END}")


def configuration_fingerprint():
    if not CONFIG_PATH.is_file():
        return ""
    return hashlib.sha256(CONFIG_PATH.read_bytes()).hexdigest()


def backup_repository_configuration():
    """Copia configuración, credenciales y checkpoint antes de sobrescribirlos."""
    existing = [path for path in (CONFIG_PATH, CREDENTIALS_PATH, INSTALL_STATE_PATH) if path.exists()]
    if not existing:
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    destination = LOCAL_BACKUP_ROOT / f"preinstall-{stamp}" / "repository"
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    for source in existing:
        shutil.copy2(source, destination / source.name)
    return destination


def load_installation_state():
    try:
        state = json.loads(INSTALL_STATE_PATH.read_text(encoding="utf-8"))
        return state if state.get("version") == INSTALLATION_STATE_VERSION else None
    except (OSError, ValueError, TypeError):
        return None


def save_installation_state(state):
    CREDENTIALS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    temporary = INSTALL_STATE_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(INSTALL_STATE_PATH)


def prepare_installation_state(services, force_fresh=False):
    """Recupera el checkpoint únicamente si plan y configuración coinciden."""
    fingerprint = configuration_fingerprint()
    state = load_installation_state()
    if (not force_fresh and state and state.get("status") not in ("complete", "complete_with_errors")
            and state.get("services") == services):
        state.setdefault("failed_steps", [])
        return state, True
    state = {
        "version": INSTALLATION_STATE_VERSION,
        "status": "running",
        "config_sha256": fingerprint,
        "services": services,
        "completed_steps": [],
        "current_step": None,
        "last_error": None,
        "failed_steps": [],
    }
    save_installation_state(state)
    return state, False


def update_installation_state(state, step=None, completed=False, error=None, status=None):
    if step is not None:
        state["current_step"] = step
    if completed and step and step not in state["completed_steps"]:
        state["completed_steps"].append(step)
        state["current_step"] = None
    if completed and step:
        state.setdefault("failed_steps", [])[:] = [
            failure for failure in state["failed_steps"] if failure.get("step") != step
        ]
    if error is not None:
        state["last_error"] = error
    if status is not None:
        state["status"] = status
    save_installation_state(state)


def record_installation_failure(state, step, error):
    """Registra un fallo sin abortar los pasos restantes de la instalación."""
    failures = state.setdefault("failed_steps", [])
    failures[:] = [failure for failure in failures if failure.get("step") != step]
    failures.append({"step": step, "error": error})
    update_installation_state(state, step=step, error=error, status="running")


def print_installation_summary(state):
    failures = state.get("failed_steps", [])
    if failures:
        print_warning(f"Instalación terminada con {len(failures)} fallo(s):")
        for failure in failures:
            print_error(f" - {failure['step']}: {failure['error']}")
    else:
        print_success("Instalación terminada sin fallos.")


def check_command(cmd):
    return shutil.which(cmd) is not None


def detect_running_databases():
    detected = {"mysql": False, "postgresql": False}
    if not check_command("systemctl"):
        return detected
    for key, units in {"mysql": ("mariadb", "mysql"), "postgresql": ("postgresql",)}.items():
        detected[key] = any(subprocess.run(
            ["systemctl", "is-active", "--quiet", unit],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0 for unit in units)
    return detected


def detect_preferred_ipv4():
    """Obtiene la IPv4 de salida sin enviar tráfico; evita usar loopback por defecto."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("1.1.1.1", 80))
            address = sock.getsockname()[0]
            if address and not address.startswith("127."):
                return address
    except OSError:
        pass
    return "127.0.0.1"


def collect_existing_database_credentials(preserve_existing):
    credentials = {"mysql_root_password": "", "postgres_admin_password": ""}
    if not preserve_existing:
        print_warning("FORCE activo: las bases y dependencias existentes serán eliminadas.")
        return credentials
    running = detect_running_databases()
    if running["mysql"]:
        while True:
            password = getpass.getpass(f"{YELLOW}Contraseña root de MariaDB/MySQL existente: {END}")
            result = subprocess.run(
                ["mysql", "-uroot", "--batch", "-e", "SELECT 1"],
                capture_output=True, text=True, env={**dict(os.environ), "MYSQL_PWD": password},
            )
            if result.returncode == 0:
                credentials["mysql_root_password"] = password
                break
            print_error("Credencial MariaDB/MySQL inválida.")
    if running["postgresql"]:
        while True:
            password = getpass.getpass(f"{YELLOW}Contraseña del usuario postgres existente: {END}")
            result = subprocess.run(
                ["psql", "-h", "127.0.0.1", "-U", "postgres", "-Atqc", "SELECT 1"],
                capture_output=True, text=True, env={**dict(os.environ), "PGPASSWORD": password},
            )
            if result.returncode == 0:
                credentials["postgres_admin_password"] = password
                break
            print_error("Credencial PostgreSQL inválida.")
    return credentials

def run_command(cmd, check=True, cwd=None):
    try:
        result = subprocess.run(
            cmd, check=check, cwd=cwd or REPO_ROOT,
            capture_output=True, text=True,
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError as exc:
        print_error(f"Error ejecutando {' '.join(cmd) if isinstance(cmd, list) else cmd}")
        if exc.stderr:
            print(exc.stderr)
        if check:
            sys.exit(1)
        return None

def read_os_release():
    os_release = Path("/etc/os-release")
    return os_release.read_text(encoding="utf-8") if os_release.exists() else ""

def detect_os_family():
    os_release = read_os_release().lower()
    if "debian" in os_release or "ubuntu" in os_release:
        return "debian"
    if any(name in os_release for name in ("rhel", "rocky", "centos")):
        return "rhel"
    return "unknown"

def precheck():
    print_step("Precheck del sistema")
    checks = []

    os_family = detect_os_family()
    checks.append(("Sistema operativo compatible", os_family != "unknown", os_family))
    checks.append(("Python 3", check_command("python3"), shutil.which("python3") or "no encontrado"))
    checks.append(("Ejecución como root", os.geteuid() == 0, f"UID efectivo {os.geteuid()}"))
    checks.append(("config.yml", CONFIG_PATH.is_file(), str(CONFIG_PATH)))
    checks.append(("requirements de integraciones", REQUIREMENTS_PATH.is_file(), str(REQUIREMENTS_PATH)))

    required_dirs = (
        "netbox-install", "powerdns-install", "graylog-install", "grafana-install",
        "docker-services", "zabbix-install", "pandora-install", "cacti-install",
        "backup-install", "cleanup-install", "webserver-install", "validation-install",
    )
    missing_dirs = [name for name in required_dirs if not (REPO_ROOT / name).is_dir()]
    checks.append(("Directorios de servicios", not missing_dirs, ", ".join(missing_dirs) or "completos"))

    for label, ok, detail in checks:
        (print_success if ok else print_error)(f"{label}: {detail}")

    fatal = [label for label, ok, _ in checks if not ok and label not in ("requirements de integraciones",)]
    if fatal:
        print_error("El precheck encontró bloqueos: " + ", ".join(fatal))
        return None

    missing_commands = [cmd for cmd in ("pip3", "ansible", "ansible-galaxy") if not check_command(cmd)]
    if missing_commands:
        print_warning("Se instalarán comandos faltantes: " + ", ".join(missing_commands))
    else:
        print_success("Las dependencias principales ya están disponibles.")

    return {"os_family": os_family, "missing_commands": missing_commands}

def confirm_plan(precheck_result):
    print_step("Resultado y plan de ejecución")
    if precheck_result["missing_commands"]:
        print(" - Instalar dependencias de sistema faltantes.")
    else:
        print(" - Conservar las dependencias de sistema existentes.")
    print(" - Solicitar todas las opciones y credenciales antes de instalar.")
    print(f" - Guardar las credenciales con permisos privados en {CREDENTIALS_PATH}.")
    print(" - Instalar o actualizar las colecciones requeridas de Ansible Galaxy.")
    if REQUIREMENTS_PATH.exists():
        print(" - Crear integracion/.venv e instalar ahí las dependencias Python.")
    print(" - Guardar selección web, virtual hosts, DNS, monitoreo y Docker en config.yml.")
    print(" - Ejecutar los playbooks obligatorios y el monitor seleccionado.")

    answer = input(f"\n{YELLOW}¿Confirmas que ejecute este plan? [s/N]: {END}").strip().lower()
    return answer in ("s", "si", "sí", "y", "yes")

def install_system_dependencies(precheck_result):
    print_step("Instalando dependencias de sistema y Python")
    os_family = precheck_result["os_family"]
    missing_commands = precheck_result["missing_commands"]

    if missing_commands and os_family == "debian":
        print("Distribución basada en Debian/Ubuntu detectada.")
        subprocess.run(["apt-get", "update", "-y"], check=True)
        subprocess.run(["apt-get", "install", "-y", "python3-pip", "python3-yaml", "ansible"], check=True)
    elif missing_commands and os_family == "rhel":
        print("Distribución basada en RedHat/Rocky Linux detectada.")
        subprocess.run(["dnf", "install", "-y", "epel-release"], check=True)
        subprocess.run(["dnf", "install", "-y", "python3-pip", "python3-pyyaml", "ansible"], check=True)
    else:
        print_success("No es necesario instalar paquetes del sistema.")

    # Instalar colecciones de Ansible requeridas
    print("Instalando colecciones de Ansible Galaxy...")
    subprocess.run([
        "ansible-galaxy", "collection", "install", 
        "ansible.posix", "community.general", "community.postgresql", 
        "community.mysql", "community.docker"
    ], check=True)

    # Instalar dependencias del dispatcher/scripts de integración si existe requirements.txt
    if REQUIREMENTS_PATH.exists():
        print(f"Instalando dependencias Python en {INTEGRATION_VENV}...")
        try:
            subprocess.run([sys.executable, "-m", "venv", str(INTEGRATION_VENV)], check=True)
        except subprocess.CalledProcessError:
            package = "python3-venv" if os_family == "debian" else "python3-virtualenv"
            manager = "apt-get" if os_family == "debian" else "dnf"
            subprocess.run([manager, "install", "-y", package], check=True)
            subprocess.run([sys.executable, "-m", "venv", str(INTEGRATION_VENV)], check=True)
        venv_python = INTEGRATION_VENV / "bin" / "python"
        subprocess.run([str(venv_python), "-m", "pip", "install", "--upgrade", "pip"], check=True)
        subprocess.run([
            str(venv_python), "-m", "pip", "install", "-r", str(REQUIREMENTS_PATH)
        ], check=True)

    print_success("Dependencias instaladas correctamente.")

def prompt_user_selections():
    print_step("Selección de componentes a configurar")

    # Mostrar componentes obligatorios
    print(f"{BOLD}Los siguientes componentes obligatorios se configurarán por defecto:{END}")
    print(" - NetBox (Gestión de infraestructura)")
    print(" - PowerDNS + Poweradmin (Servidor DNS local)")
    print(" - Graylog + MongoDB + OpenSearch (Centralización de Logs)")
    print(" - Grafana (Visualización)")
    print(" - Authelia, TACACS+, Vaultwarden (Seguridad y SSO)")
    print()

    # Preguntar por herramientas de monitoreo (opcional: múltiples o ninguna)
    print(f"{BOLD}Selección de herramientas de Monitoreo (puedes seleccionar varias):{END}")
    print(" 1. Zabbix Server 7.0 LTS")
    print(" 2. Pandora Open")
    print(" 3. Cacti 1.2.x")
    print(" 4. Ninguno")

    choices_to_systems = {"1": "zabbix", "2": "pandora", "3": "cacti"}
    while True:
        raw_choice = input(
            f"{YELLOW}Elige opciones separadas por coma (ej. 1,3; default: 4): {END}"
        ).strip() or "4"
        choices = [item.strip() for item in raw_choice.replace(" ", ",").split(",") if item.strip()]
        if choices and all(item in ("1", "2", "3", "4") for item in choices):
            if "4" in choices and len(set(choices)) > 1:
                print_error("'Ninguno' no puede combinarse con otras opciones.")
                continue
            break
        print_error("Selección inválida. Usa 1, 2, 3 o 4 separados por coma.")

    monitoring_systems = [] if "4" in choices else [
        choices_to_systems[item] for item in choices_to_systems if item in choices
    ]

    # Preguntar por WireGuard (opcional)
    print(f"\n{BOLD}Selección de Servicios Adicionales:{END}")
    wireguard_input = input(f"{YELLOW}¿Deseas habilitar WireGuard VPN? [s/N] (default: n): {END}").strip().lower()
    enable_wireguard = wireguard_input in ["s", "si", "yes", "y"]

    print(f"\n{BOLD}Servidor web:{END}")
    print(" 1. Nginx")
    print(" 2. Apache2/httpd")
    web_choice = ""
    while web_choice not in ("1", "2"):
        web_choice = input(f"{YELLOW}Elige servidor web [1-2] (default: 1): {END}").strip() or "1"
    web_server = "nginx" if web_choice == "1" else "apache"

    preserve_input = input(
        f"{YELLOW}¿Conservar y respaldar instalaciones existentes? [S/n]: {END}"
    ).strip().lower()
    preserve_existing = preserve_input not in ("n", "no")
    if not preserve_existing:
        confirmation = input(f"{RED}Escribe FORCE para autorizar el borrado total: {END}").strip()
        if confirmation != "FORCE":
            print_warning("FORCE no confirmado; se conservará la información existente.")
            preserve_existing = True

    return monitoring_systems, enable_wireguard, web_server, preserve_existing

def collect_dns_configuration(monitoring_systems):
    print_step("Virtual hosts y registros DNS")
    while True:
        domain = prompt_value("Dominio DNS a crear", "lab.local").strip().strip(".").lower()
        if re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", domain):
            break
        print_error("Dominio inválido. Ejemplo válido: infraestructura.empresa.local")
    reverse_proxy_ip = prompt_value(
        "IP del servidor web/reverse proxy", detect_preferred_ipv4())
    service_names = ["netbox", "poweradmin", "graylog", "grafana", "authelia", "vaultwarden"]
    service_names.extend(monitoring_systems)
    records = []
    hostnames = {}
    used_fqdns = set()
    for service in service_names:
        while True:
            hostname = prompt_value(
                f"Nombre bajo el que se buscará {service}", service
            ).strip().strip(".").lower()
            fqdn = hostname if hostname.endswith(f".{domain}") else f"{hostname}.{domain}"
            if re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", fqdn) and fqdn not in used_fqdns:
                used_fqdns.add(fqdn)
                break
            print_error("Nombre DNS inválido o repetido.")
        relative_name = fqdn[:-(len(domain) + 1)]
        hostnames[service] = fqdn
        records.append({"service": service, "name": relative_name,
                        "fqdn": fqdn, "address": reverse_proxy_ip})
    return {
        "service_domain": domain,
        "service_hostnames": hostnames,
        "service_dns_records": records,
        "pdns_zones": [domain],
    }

def prompt_value(label, default):
    value = input(f"{YELLOW}{label} [{default}]: {END}").strip()
    return value or default

def prompt_yes_no(label, default=False):
    suffix = "S/n" if default else "s/N"
    answer = input(f"{YELLOW}{label} [{suffix}]: {END}").strip().lower()
    if not answer:
        return default
    return answer in ("s", "si", "sí", "y", "yes")

def collect_ad_configuration():
    print_step("Integración con Active Directory")
    enabled = prompt_yes_no("¿Usar Active Directory como backend de autenticación?")
    settings = {"ad_enabled": enabled}
    credentials = {}
    if not enabled:
        return settings, credentials

    settings.update({
        "ad_url": prompt_value("URL LDAP/LDAPS del controlador", "ldaps://dc01.midominio.local"),
        "ad_base_dn": prompt_value("Base DN", "DC=midominio,DC=local"),
        "ad_bind_user": prompt_value(
            "Bind DN de la cuenta de servicio",
            "CN=svc-sso,CN=Users,DC=midominio,DC=local",
        ),
        "ad_tls_skip_verify": prompt_yes_no("¿Omitir validación del certificado TLS?"),
        "ad_tacacs_admin_group": prompt_value("Grupo AD para administradores TACACS+", "tacacs-admins"),
        "ad_tacacs_readonly_group": prompt_value("Grupo AD para operadores TACACS+", "tacacs-operadores"),
    })
    credentials["ad_bind_password"] = prompt_password("contraseña de la cuenta Bind de AD")
    return settings, credentials

def generate_password(length=24):
    alphabet = string.ascii_letters + string.digits + "-_@#"
    return "".join(secrets.choice(alphabet) for _ in range(length))

def prompt_password(label):
    while True:
        first = getpass.getpass(
            f"{YELLOW}{label} (vacío = generar una contraseña segura): {END}"
        )
        if not first:
            return generate_password()
        second = getpass.getpass(f"{YELLOW}Confirma {label}: {END}")
        if first == second:
            return first
        print_error("Las contraseñas no coinciden. Intenta nuevamente.")

def collect_credentials(monitoring_systems, extra_credentials=None):
    print_step("Datos y credenciales de la instalación")
    print("Las contraseñas no se mostrarán. Si dejas una vacía, se generará automáticamente.")

    credentials = {
        "netbox_admin_user": prompt_value("Usuario administrador de NetBox", "admin"),
        "netbox_admin_password": prompt_password("contraseña de NetBox"),
        "poweradmin_admin_user": prompt_value("Usuario administrador de Poweradmin", "admin"),
        "poweradmin_admin_password": prompt_password("contraseña de Poweradmin"),
        "graylog_root_password": prompt_password("contraseña de Graylog"),
        "opensearch_admin_password": prompt_password("contraseña administrativa de OpenSearch"),
        "grafana_admin_password": prompt_password("contraseña de Grafana"),
        "authelia_admin_user": prompt_value("Usuario administrador de Authelia", "admin"),
        "authelia_admin_password": prompt_password("contraseña de Authelia"),
        "tacacs_admin_user": prompt_value("Usuario administrador de TACACS+", "admin"),
        "tacacs_admin_password": prompt_password("contraseña administrativa de TACACS+"),
        "tacacs_readonly_user": prompt_value("Usuario operador de TACACS+", "operador"),
        "tacacs_readonly_password": prompt_password("contraseña del operador de TACACS+"),
        "tacacs_enable_password": prompt_password("contraseña enable de TACACS+"),
        # Secretos internos generados antes de iniciar los playbooks.
        "netbox_db_password": generate_password(32),
        "netbox_secret_key": generate_password(60),
        "netbox_oidc_secret": generate_password(64),
        "pdns_db_password": generate_password(32),
        "pdns_api_key": generate_password(40),
        "poweradmin_session_key": generate_password(46),
        "graylog_password_secret": generate_password(96),
        "authelia_jwt_secret": generate_password(64),
        "authelia_session_secret": generate_password(64),
        "authelia_storage_key": generate_password(64),
        "authelia_oidc_hmac": generate_password(64),
        "tacacs_key": generate_password(32),
        "vaultwarden_admin_token": generate_password(48),
        "vaultwarden_oidc_secret": generate_password(64),
    }
    credentials.update(extra_credentials or {})

    if "zabbix" in monitoring_systems:
        credentials["zabbix_admin_password"] = prompt_password("contraseña de Zabbix")
        credentials["zabbix_db_password"] = generate_password(32)
    if "pandora" in monitoring_systems:
        credentials["pandora_admin_password"] = prompt_password("contraseña de Pandora Open")
        credentials["pandora_db_password"] = generate_password(32)
    if "cacti" in monitoring_systems:
        credentials["cacti_admin_password"] = prompt_password("contraseña de Cacti")
        credentials["cacti_db_password"] = generate_password(32)

    return credentials

def add_integration_help(credentials, ad_settings):
    if ad_settings["ad_enabled"]:
        return

    credentials["_integration_help"] = {
        "note": (
            "Active Directory no fue configurado. Esta sección es informativa; "
            "reemplaza los valores de ejemplo antes de habilitar la integración."
        ),
        "files": {
            "central_config": "config.yml",
            "authelia_template": "docker-services/authelia/configuration.yml.j2",
            "tacacs_template": "docker-services/tacacs/tac_user.cfg.j2",
            "docker_playbook": "docker-services/playbook.yml",
            "netbox_playbook": "netbox-install/playbook.yml",
            "graylog_playbook": "graylog-install/playbook.yml",
            "central_webserver_playbook": "webserver-install/playbook.yml",
            "credentials": "credentials/installation_credentials.yml",
        },
        "active_directory_example": {
            "config_yml": {
                "ad_enabled": True,
                "ad_url": "ldaps://dc01.midominio.local",
                "ad_base_dn": "DC=midominio,DC=local",
                "ad_bind_user": "CN=svc-sso,CN=Users,DC=midominio,DC=local",
                "ad_tls_skip_verify": False,
                "ad_tacacs_admin_group": "tacacs-admins",
                "ad_tacacs_readonly_group": "tacacs-operadores",
            },
            "credential_to_add": {
                "ad_bind_password": "REEMPLAZAR_CON_LA_CONTRASENA_BIND"
            },
        },
        "authelia_sso_example": {
            "config_yml": {
                "sso_enabled": True,
                "authelia_domain": "midominio.local",
                "authelia_public_url": "https://auth.midominio.local",
                "netbox_public_url": "https://netbox.midominio.local",
                "vaultwarden_public_url": "https://vault.midominio.local",
                "graylog_public_url": "https://graylog.midominio.local",
            },
            "requirements": "DNS y TLS válidos para las URLs públicas",
        },
        "apply_commands": [
            "cd docker-services && ansible-playbook -i inventory.ini playbook.yml --ask-become-pass --extra-vars @../credentials/installation_credentials.yml",
            "cd netbox-install && ansible-playbook -i inventory.ini playbook.yml --ask-become-pass --extra-vars @../credentials/installation_credentials.yml",
            "cd graylog-install && ansible-playbook -i inventory.ini playbook.yml --ask-become-pass --extra-vars @../credentials/installation_credentials.yml",
        ],
    }

def print_configuration_summary(monitoring_systems, enable_wireguard, web_server,
                                dns_settings, ad_settings, credentials, preserve_existing=True):
    print_step("Resumen de la configuración")
    print("Servicios obligatorios: NetBox, PowerDNS, Graylog, Grafana y Docker Services")
    print("Monitoreo: " + (", ".join(monitoring_systems) if monitoring_systems else "ninguno"))
    print(f"WireGuard: {'habilitado' if enable_wireguard else 'deshabilitado'}")
    print(f"Servidor web: {'Nginx' if web_server == 'nginx' else 'Apache2/httpd'}")
    print(f"Dominio DNS: {dns_settings['service_domain']}")
    for record in dns_settings["service_dns_records"]:
        print(f" - {record['fqdn']} -> {record['address']}")
    print(f"Active Directory: {'habilitado' if ad_settings['ad_enabled'] else 'deshabilitado'}")
    if ad_settings["ad_enabled"]:
        print(f" - URL: {ad_settings['ad_url']}")
        print(f" - Base DN: {ad_settings['ad_base_dn']}")
        print(f" - Bind DN: {ad_settings['ad_bind_user']}")
        print(f" - Validación TLS: {'omitida' if ad_settings['ad_tls_skip_verify'] else 'obligatoria'}")
        print(f" - Grupo TACACS+ admin: {ad_settings['ad_tacacs_admin_group']}")
        print(f" - Grupo TACACS+ operador: {ad_settings['ad_tacacs_readonly_group']}")
    print(f"Credenciales preparadas: {len(credentials)} valores (contraseñas ocultas)")
    print(f"Información existente: {'conservar y respaldar' if preserve_existing else 'sobrescribir sin respaldo'}")
    if CREDENTIALS_PATH.exists():
        print_warning(
            f"Ya existe {CREDENTIALS_PATH}. Si continúas como instalación nueva, "
            "el archivo será sobrescrito y las contraseñas generadas anteriormente se perderán."
        )

    return prompt_yes_no("¿La información es correcta y deseas continuar?")

def write_credentials_file(credentials):
    print_step("Generando archivo de credenciales")
    CREDENTIALS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    CREDENTIALS_DIR.chmod(0o700)
    # JSON es un subconjunto válido de YAML y evita dependencias antes de instalar.
    content = json.dumps(credentials, ensure_ascii=False, indent=2) + "\n"
    CREDENTIALS_PATH.write_text(content, encoding="utf-8")
    CREDENTIALS_PATH.chmod(0o600)
    print_success(f"Credenciales guardadas en {CREDENTIALS_PATH} (permisos 0600).")

def yaml_scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value, ensure_ascii=False)

def update_config_file(monitoring_systems, enable_wireguard, web_server,
                       dns_settings, ad_settings):
    print_step("Generando configuración central en config.yml")
    if not CONFIG_PATH.exists():
        print_error("No se encontró el archivo config.yml en la raíz del repositorio.")
        sys.exit(1)

    try:
        lines = CONFIG_PATH.read_text(encoding="utf-8").splitlines(keepends=True)
    except Exception as exc:
        print_error(f"Error al leer config.yml: {exc}")
        sys.exit(1)

    target_docker_services = ["authelia", "tacacs", "vaultwarden"]
    if enable_wireguard:
        target_docker_services.append("wireguard")
        print_success("WireGuard incluido en la lista de Docker Services.")
    else:
        print_warning("WireGuard excluido de la lista de Docker Services.")

    try:
        output = []
        monitoring_found = False
        monitoring_systems_found = False
        pdns_zones_found = False
        service_hostnames_found = False
        primary_monitoring = monitoring_systems[0] if monitoring_systems else "none"
        scalar_settings = {**ad_settings, "web_server": web_server,
                           "service_domain": dns_settings["service_domain"]}
        services_found = False
        index = 0
        while index < len(lines):
            if lines[index].startswith("monitoring_system:"):
                newline = "\n" if lines[index].endswith("\n") else ""
                output.append(f"monitoring_system: {primary_monitoring}{newline}")
                monitoring_found = True
                index += 1
                continue
            if lines[index].startswith("monitoring_systems:"):
                output.append("monitoring_systems:\n")
                monitoring_systems_found = True
                index += 1
                while index < len(lines) and lines[index].startswith("  - "):
                    index += 1
                output.extend(f"  - {system}\n" for system in monitoring_systems)
                continue
            if lines[index].startswith("pdns_zones:"):
                output.append(lines[index])
                pdns_zones_found = True
                index += 1
                while index < len(lines) and lines[index].startswith("  - "):
                    index += 1
                output.extend(
                    f"  - {yaml_scalar(zone)}\n" for zone in dns_settings["pdns_zones"]
                )
                continue
            if lines[index].startswith("service_dns_records:"):
                index += 1
                while index < len(lines) and lines[index].startswith("  "):
                    index += 1
                continue
            if lines[index].startswith("service_hostnames:"):
                service_hostnames_found = True
                index += 1
                while index < len(lines) and lines[index].startswith("  "):
                    index += 1
                continue
            key = lines[index].split(":", 1)[0] if ":" in lines[index] else ""
            if key in scalar_settings:
                comment = ""
                value_and_comment = lines[index].split(":", 1)[1]
                if " #" in value_and_comment:
                    comment = " #" + value_and_comment.split(" #", 1)[1].rstrip("\n")
                output.append(f"{key}: {yaml_scalar(scalar_settings[key])}{comment}\n")
                index += 1
                continue
            if lines[index].startswith("docker_services:"):
                output.append(lines[index])
                services_found = True
                index += 1
                while index < len(lines) and (lines[index].startswith("  - ") or not lines[index].strip()):
                    if lines[index].startswith("  - "):
                        index += 1
                    else:
                        break
                output.extend(f"  - {service}\n" for service in target_docker_services)
                continue
            output.append(lines[index])
            index += 1

        if not monitoring_found:
            output.extend(["\n", f"monitoring_system: {primary_monitoring}\n"])
        if not monitoring_systems_found:
            output.append("monitoring_systems:\n")
            output.extend(f"  - {system}\n" for system in monitoring_systems)
        if not services_found:
            output.extend(["\n", "docker_services:\n"])
            output.extend(f"  - {service}\n" for service in target_docker_services)
        if not pdns_zones_found:
            output.append("pdns_zones:\n")
            output.extend(
                f"  - {yaml_scalar(zone)}\n" for zone in dns_settings["pdns_zones"]
            )
        existing_keys = {
            line.split(":", 1)[0] for line in lines if ":" in line and not line.startswith(" ")
        }
        for key, value in scalar_settings.items():
            if key not in existing_keys:
                output.append(f"{key}: {yaml_scalar(value)}\n")
        # Lista administrada de registros que consumirá PowerDNS.
        output.append("service_hostnames:\n")
        for service, fqdn in dns_settings["service_hostnames"].items():
            output.append(f"  {service}: {yaml_scalar(fqdn)}\n")
        output.append("service_dns_records:\n")
        for record in dns_settings["service_dns_records"]:
            output.append(f"  - service: {yaml_scalar(record['service'])}\n")
            output.append(f"    name: {yaml_scalar(record['name'])}\n")
            output.append(f"    fqdn: {yaml_scalar(record['fqdn'])}\n")
            output.append(f"    address: {yaml_scalar(record['address'])}\n")

        CONFIG_PATH.write_text("".join(output), encoding="utf-8")
        print_success("Archivo config.yml actualizado correctamente.")
    except Exception as exc:
        print_error(f"Error al escribir en config.yml: {exc}")
        sys.exit(1)

def installation_services(monitoring_systems, preserve_existing=True):
    services = [
        "webserver-install", "netbox-install", "powerdns-install",
        "graylog-install", "grafana-install", "docker-services",
    ]
    if preserve_existing:
        services.insert(0, "backup-install")
    else:
        services.insert(0, "cleanup-install")
    services.extend(f"{system}-install" for system in monitoring_systems)
    services.append("validation-install")
    return services


def run_playbook_logged(command, service_dir, service):
    """Ejecuta el playbook mostrando la salida y guardándola en logs/<servicio>.log."""
    LOGS_DIR.mkdir(exist_ok=True)
    log_path = LOGS_DIR / f"{service}.log"
    with log_path.open("w", encoding="utf-8") as log_file:
        log_file.write("$ " + " ".join(command) + "\n")
        process = subprocess.Popen(
            command, cwd=service_dir, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        for line in process.stdout:
            print(line, end="")
            log_file.write(line)
        returncode = process.wait()
    if returncode != 0:
        raise subprocess.CalledProcessError(returncode, command)


def install_services(monitoring_systems=None, state=None, only_services=None, finalize=True):
    print_step("Iniciando instalación de servicios")
    services = state["services"] if state else installation_services(monitoring_systems or [])
    if state is None:
        state, _ = prepare_installation_state(services)
    completed = set(state.get("completed_steps", []))

    selected_services = services if only_services is None else [
        service for service in services if service in only_services
    ]
    for service in selected_services:
        if service in completed:
            print_success(f"{service} ya estaba completado; se omite.")
            continue
        service_dir = REPO_ROOT / service
        print_step(f"Instalando {service}")
        update_installation_state(state, step=service, error=None)
        command = [
            "ansible-playbook", "-i", "inventory.ini", "playbook.yml",
            "--extra-vars", f"@{CREDENTIALS_PATH}",
        ]
        try:
            run_playbook_logged(command, service_dir, service)
            print_success(f"{service} instalado correctamente.")
            update_installation_state(state, step=service, completed=True)
        except (subprocess.CalledProcessError, OSError) as exc:
            error = (f"El playbook terminó con código {exc.returncode}"
                     if isinstance(exc, subprocess.CalledProcessError) else str(exc))
            record_installation_failure(state, service, error)
            print_error(f"La instalación de {service} falló: {error}.")
            print_warning(f"Salida completa guardada en {LOGS_DIR / (service + '.log')}")
            print_warning("Se omite este servicio y continúa la instalación.")

    if finalize:
        final_status = "complete_with_errors" if state.get("failed_steps") else "complete"
        update_installation_state(state, status=final_status)
        print_installation_summary(state)
        print(f"Credenciales: {CREDENTIALS_PATH}")

def main():
    if os.geteuid() != 0:
        print_error("El instalador CLI debe ejecutarse como root y no solicitará contraseñas.")
        print(f"Ejecuta: sudo {Path(__file__).resolve()}")
        sys.exit(1)

    print(f"{BLUE}{BOLD}==================================================================={END}")
    print(f"{BLUE}{BOLD}    Asistente de Configuración Inicial e Instalación de Servicios  {END}")
    print(f"{BLUE}{BOLD}==================================================================={END}")

    # 1. Precheck, resultado y confirmación antes de realizar cambios
    precheck_result = precheck()
    if precheck_result is None:
        sys.exit(1)

    resumable = load_installation_state()
    can_resume = (
        resumable
        and resumable.get("status") not in ("complete", "complete_with_errors")
        and CREDENTIALS_PATH.is_file()
        and resumable.get("services")
        and any(step in resumable.get("services", [])
                for step in ("backup-install", "cleanup-install"))
    )
    if can_resume:
        completed = resumable.get("completed_steps", [])
        pending = [s for s in resumable["services"] if s not in completed]
        print_step("Instalación incompleta detectada; reanudando automáticamente")
        print(f"Último paso: {resumable.get('current_step') or 'entre pasos'}")
        if resumable.get("last_error"):
            print_warning(f"Último error: {resumable['last_error']}")
        print(f"Completados: {', '.join(completed) or 'ninguno'}")
        print(f"Pendientes: {', '.join(pending) or 'ninguno'}")
        resumable["status"] = "running"
        resumable["last_error"] = None
        save_installation_state(resumable)
        # Dependencias primero: la limpieza FORCE también usa ansible-playbook,
        # que en una máquina limpia aún no está instalado.
        if "dependencies" not in completed:
            update_installation_state(resumable, step="dependencies")
            try:
                install_system_dependencies(precheck_result)
                update_installation_state(resumable, step="dependencies", completed=True)
            except (subprocess.CalledProcessError, RuntimeError) as exc:
                record_installation_failure(resumable, "dependencies", str(exc))
                print_error(f"Falló la instalación de dependencias: {exc}")
                print_warning("Se omite este paso y continúa la instalación.")
        if ("cleanup-install" in resumable["services"]
                and "cleanup-install" not in completed):
            install_services(
                state=resumable, only_services={"cleanup-install"}, finalize=False)
        install_services(
            state=resumable,
            only_services=set(resumable["services"]) - {"cleanup-install"},
        )
        return

    if not confirm_plan(precheck_result):
        print_warning("Operación cancelada. No se realizó ningún cambio.")
        return

    # 2. Reunir toda la información antes de comenzar cualquier instalación
    monitoring_systems, enable_wireguard, web_server, preserve_existing = prompt_user_selections()
    db_admin_credentials = collect_existing_database_credentials(preserve_existing)
    dns_settings = collect_dns_configuration(monitoring_systems)
    ad_settings, ad_credentials = collect_ad_configuration()
    credentials = collect_credentials(monitoring_systems, ad_credentials)
    credentials.update(db_admin_credentials)
    # También se pasan como extra-vars para que la selección confirmada tenga
    # precedencia sobre los valores predeterminados de cada playbook.
    credentials.update(ad_settings)
    credentials.update({
        "force_reinstall": not preserve_existing,
        "web_server": web_server,
        "service_domain": dns_settings["service_domain"],
        "service_hostnames": dns_settings["service_hostnames"],
        "service_dns_records": dns_settings["service_dns_records"],
        "pdns_zones": dns_settings["pdns_zones"],
        "enabled_web_services": list(dns_settings["service_hostnames"]),
    })
    add_integration_help(credentials, ad_settings)

    # 3. Mostrar todos los datos y confirmar antes de escribir o instalar
    if not print_configuration_summary(
        monitoring_systems, enable_wireguard, web_server, dns_settings,
        ad_settings, credentials, preserve_existing
    ):
        print_warning("Operación cancelada. No se generaron archivos ni se inició la instalación.")
        return

    # 4. Generar configuración y credenciales antes de instalar
    backup_path = backup_repository_configuration() if preserve_existing else None
    if backup_path:
        print_success(f"Configuración anterior respaldada en {backup_path}")
    update_config_file(
        monitoring_systems, enable_wireguard, web_server, dns_settings, ad_settings
    )
    if preserve_existing and CREDENTIALS_PATH.exists():
        existing_credentials = json.loads(CREDENTIALS_PATH.read_text(encoding="utf-8"))
        existing_credentials.update(db_admin_credentials)
        write_credentials_file(existing_credentials)
        print_warning("Se conservaron las credenciales existentes y se agregaron los accesos administrativos.")
    else:
        write_credentials_file(credentials)

    # 5. Instalar dependencias y servicios
    services = installation_services(monitoring_systems, preserve_existing)
    # Un FORCE siempre parte desde cero para ejecutar nuevamente toda la limpieza.
    state, _ = prepare_installation_state(services, force_fresh=not preserve_existing)
    # Dependencias primero: la limpieza FORCE también usa ansible-playbook,
    # que en una máquina limpia aún no está instalado.
    update_installation_state(state, step="dependencies")
    try:
        install_system_dependencies(precheck_result)
        update_installation_state(state, step="dependencies", completed=True)
    except (subprocess.CalledProcessError, RuntimeError) as exc:
        record_installation_failure(state, "dependencies", str(exc))
        print_error(f"Falló la instalación de dependencias: {exc}")
        print_warning("Se omite este paso y continúa la instalación.")
    if not preserve_existing:
        print_step("FORCE: eliminando completamente la instalación anterior")
        install_services(state=state, only_services={"cleanup-install"}, finalize=False)
    install_services(
        state=state,
        only_services=set(services) - {"cleanup-install"},
    )


if __name__ == "__main__":
    main()
