#!/usr/bin/env python3
"""
web_installer.py — Instalador interactivo vía navegador web.

Equivalente web de cli_install.py. Levanta su propio servidor HTTP (solo
librería estándar, sin dependencias previas) y guía la instalación con los
mismos pasos de confirmación del instalador de terminal:

1. Precheck del sistema y plan de ejecución (requiere confirmación).
2. Selección de monitoreo, WireGuard, servidor web, DNS, AD y credenciales,
   con los datos de cada plataforma en su propia pantalla.
3. Resumen completo de la configuración (requiere confirmación).
4. Genera config.yml y credentials/installation_credentials.yml.
5. Instala dependencias y ejecuta los playbooks mostrando el progreso en vivo.

Uso:
    ./web_installer.py [--host 0.0.0.0] [--port 8765]

Requiere privilegios de root para abrir el puerto y levantar el servicio:
si no se ejecuta como root, se re-lanza a sí mismo pidiendo sudo en la
terminal. El servidor escucha en todas las interfaces y exige un token de
acceso de un solo uso que se imprime al arrancar.
"""

import argparse
import fcntl
import ipaddress
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import cli_install
from cli_install import (
    REPO_ROOT,
    CONFIG_PATH,
    REQUIREMENTS_PATH,
    INTEGRATION_VENV,
    CREDENTIALS_DIR,
    CREDENTIALS_PATH,
    generate_password,
    detect_os_family,
    check_command,
    add_integration_help,
)

BECOME_PATH = CREDENTIALS_DIR / ".become_pass.yml"
WEB_ASSET_ROOT = REPO_ROOT / "web-assets"
DRAFT_PATH = CREDENTIALS_DIR / ".web_installer_draft.json"

DOMAIN_RE = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
)
FQDN_RE = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")

# ----------------------------------------------------------------------------
# Estado global del instalador (una sola instalación a la vez)
# ----------------------------------------------------------------------------
LOCK = threading.Lock()
CONSOLE_LOCK = threading.Lock()
STATE = {
    "phase": "idle",          # idle -> plan_confirmed -> reviewing -> installing -> done | error
    "precheck": None,
    "pending": None,          # configuración validada a la espera de confirmación final
    "steps": [],              # [{id, label, status: pending|running|ok|error}]
    "log": [],
    "error": None,
}
ACCESS_TOKEN = secrets.token_urlsafe(24)
INSTANCE_LOCK_PATH = "/run/lock/infraestructura-server-web-installer.lock"
INSTANCE_LOCK_FD = None


def acquire_instance_lock(host, port):
    """Impide que dos procesos del instalador se ejecuten simultáneamente."""
    global INSTANCE_LOCK_FD
    fd = os.open(INSTANCE_LOCK_PATH, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            owner = os.read(fd, 4096).decode("utf-8", errors="replace").strip()
        finally:
            os.close(fd)
        detail = f" ({owner})" if owner else ""
        raise RuntimeError(f"Ya existe otra instancia del instalador en ejecución{detail}.")

    metadata = f"pid={os.getpid()} host={host} port={port}"
    os.ftruncate(fd, 0)
    os.write(fd, metadata.encode("utf-8"))
    os.fsync(fd)
    INSTANCE_LOCK_FD = fd
    return metadata


def release_instance_lock():
    global INSTANCE_LOCK_FD
    if INSTANCE_LOCK_FD is None:
        return
    try:
        fcntl.flock(INSTANCE_LOCK_FD, fcntl.LOCK_UN)
    finally:
        os.close(INSTANCE_LOCK_FD)
        INSTANCE_LOCK_FD = None


def load_form_draft():
    try:
        data = json.loads(DRAFT_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save_form_draft(data):
    CREDENTIALS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    CREDENTIALS_DIR.chmod(0o700)
    safe_data = dict(data) if isinstance(data, dict) else {}
    # La contraseña de sudo solo vive en memoria durante la ejecución.
    safe_data.pop("become_password", None)
    temporary = DRAFT_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(safe_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(DRAFT_PATH)


def detect_server_addresses():
    """Devuelve direcciones útiles del host sin aceptar loopback como destino."""
    local_candidates = []
    try:
        # No envía tráfico: connect() en UDP solo consulta la ruta preferida.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("1.1.1.1", 80))
            local_candidates.append(sock.getsockname()[0])
    except OSError:
        pass
    try:
        local_candidates.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass

    local_ip = next((address for address in dict.fromkeys(local_candidates)
                     if not ipaddress.ip_address(address).is_loopback), "")
    public_ip = ""
    try:
        request = urllib.request.Request(
            "https://api.ipify.org", headers={"User-Agent": "infraestructura-installer/1.0"})
        with urllib.request.urlopen(request, timeout=2) as response:
            candidate = response.read(64).decode("ascii").strip()
        if ipaddress.ip_address(candidate).is_global:
            public_ip = candidate
    except (OSError, ValueError):
        pass

    return {
        "local": local_ip,
        "public": public_ip,
        # La IP pública solo refleja la salida a Internet; no prueba acceso entrante.
        "public_reachable": False,
        "preferred": local_ip or public_ip,
        "source": "local" if local_ip else ("pública observada" if public_ip else "no detectada"),
    }


def disable_host_firewalls():
    """Detiene y deshabilita los firewalls comunes antes de exponer la web."""
    actions = []

    if cli_install.shutil.which("systemctl"):
        active = subprocess.run(
            ["systemctl", "is-active", "--quiet", "firewalld"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0
        if active:
            result = subprocess.run(
                ["systemctl", "disable", "--now", "firewalld"],
                capture_output=True, text=True,
            )
            if result.returncode != 0:
                detail = (result.stderr or result.stdout).strip()
                raise RuntimeError(f"No se pudo deshabilitar firewalld: {detail}")
            actions.append("firewalld detenido y deshabilitado")

    if cli_install.shutil.which("ufw"):
        status = subprocess.run(
            ["ufw", "status"], capture_output=True, text=True,
        )
        active = status.returncode == 0 and re.search(
            r"^Status:\s+active\s*$", status.stdout, re.MULTILINE | re.IGNORECASE)
        if active:
            result = subprocess.run(
                ["ufw", "--force", "disable"], capture_output=True, text=True,
            )
            if result.returncode != 0:
                detail = (result.stderr or result.stdout).strip()
                raise RuntimeError(f"No se pudo deshabilitar ufw: {detail}")
            actions.append("ufw deshabilitado")

    return actions


def detect_running_databases():
    detected = {"mysql": False, "postgresql": False}
    if not cli_install.shutil.which("systemctl"):
        return detected
    for key, units in {"mysql": ("mariadb", "mysql"), "postgresql": ("postgresql",)}.items():
        detected[key] = any(subprocess.run(
            ["systemctl", "is-active", "--quiet", unit],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0 for unit in units)
    return detected


def verify_database_admin_credentials(form, running):
    errors = []
    mysql_password = str(form.get("mysql_root_password", ""))
    postgres_password = str(form.get("postgres_admin_password", ""))
    if running.get("mysql"):
        result = subprocess.run(
            ["mysql", "-uroot", "--batch", "--skip-column-names", "-e", "SELECT 1"],
            capture_output=True, text=True,
            env=dict(os.environ, MYSQL_PWD=mysql_password),
        )
        if result.returncode != 0:
            errors.append("La credencial administrativa de MariaDB/MySQL no es válida.")
    if running.get("postgresql"):
        result = subprocess.run(
            ["psql", "-h", "127.0.0.1", "-U", "postgres", "-Atqc", "SELECT 1"],
            capture_output=True, text=True,
            env=dict(os.environ, PGPASSWORD=postgres_password),
        )
        if result.returncode != 0:
            errors.append("La credencial administrativa de PostgreSQL no es válida.")
    return errors, mysql_password, postgres_password


def log_line(text=""):
    lines = text.rstrip("\n").splitlines() or [""]
    with LOCK:
        STATE["log"].extend(lines)
    # Espejo inmediato en la terminal que lanzó web_installer.py. Se imprime
    # fuera de LOCK para no bloquear las consultas de progreso de la web.
    with CONSOLE_LOCK:
        for line in lines:
            print(line, flush=True)


def set_step_status(step_id, status):
    with LOCK:
        for step in STATE["steps"]:
            if step["id"] == step_id:
                step["status"] = status
                break


# ----------------------------------------------------------------------------
# Paso 1: precheck y plan (mismos chequeos que cli_install.precheck)
# ----------------------------------------------------------------------------
def run_precheck():
    checks = []
    os_family = detect_os_family()
    checks.append({"label": "Sistema operativo compatible", "ok": os_family != "unknown", "detail": os_family})
    checks.append({"label": "Python 3", "ok": check_command("python3"), "detail": sys.executable})
    checks.append({"label": "sudo", "ok": check_command("sudo") or os.geteuid() == 0,
                   "detail": "root" if os.geteuid() == 0 else (str(cli_install.shutil.which("sudo")) or "no encontrado")})
    checks.append({"label": "config.yml", "ok": CONFIG_PATH.is_file(), "detail": str(CONFIG_PATH)})
    checks.append({"label": "requirements de integraciones", "ok": REQUIREMENTS_PATH.is_file(),
                   "detail": str(REQUIREMENTS_PATH)})

    required_dirs = (
        "netbox-install", "powerdns-install", "graylog-install", "grafana-install",
        "docker-services", "zabbix-install", "pandora-install", "cacti-install",
        "backup-install", "cleanup-install", "webserver-install", "validation-install",
    )
    missing_dirs = [name for name in required_dirs if not (REPO_ROOT / name).is_dir()]
    checks.append({"label": "Directorios de servicios", "ok": not missing_dirs,
                   "detail": ", ".join(missing_dirs) or "completos"})

    fatal = [c["label"] for c in checks
             if not c["ok"] and c["label"] not in ("requirements de integraciones",)]
    missing_commands = [cmd for cmd in ("pip3", "ansible", "ansible-galaxy") if not check_command(cmd)]

    plan = []
    if missing_commands:
        plan.append("Instalar dependencias de sistema faltantes: " + ", ".join(missing_commands))
    else:
        plan.append("Conservar las dependencias de sistema existentes.")
    if os_family == "rhel":
        plan.append("Instalar/actualizar epel-release.")
    plan.append(f"Instalar y verificar Node.js v{REQUIRED_NODE_VERSION} desde NodeSource 20.x.")
    plan.append("Solicitar todas las opciones y credenciales antes de instalar.")
    plan.append(f"Guardar las credenciales con permisos privados en {CREDENTIALS_PATH}.")
    plan.append("Instalar o actualizar las colecciones requeridas de Ansible Galaxy.")
    if REQUIREMENTS_PATH.exists():
        plan.append("Crear integracion/.venv e instalar ahí las dependencias Python.")
    plan.append("Guardar selección web, virtual hosts, DNS, monitoreo y Docker en config.yml.")
    plan.append("Ejecutar los playbooks obligatorios y el monitoreo seleccionado.")

    return {
        "checks": checks,
        "fatal": fatal,
        "os_family": os_family,
        "missing_commands": missing_commands,
        "plan": plan,
        "is_root": os.geteuid() == 0,
        "server_addresses": detect_server_addresses(),
        "credentials_exist": CREDENTIALS_PATH.is_file(),
        "running_databases": detect_running_databases(),
    }


# ----------------------------------------------------------------------------
# Paso 2: validación del formulario y construcción del resumen
# ----------------------------------------------------------------------------
def validate_form(form, precheck_result):
    errors = []

    monitoring_systems = [m for m in form.get("monitoring_systems", [])
                          if m in ("zabbix", "pandora", "cacti")]
    monitoring_systems = list(dict.fromkeys(monitoring_systems))

    enable_wireguard = bool(form.get("enable_wireguard"))
    preserve_existing = bool(form.get("preserve_existing", True))
    # Una sola fuente de verdad evita ejecutar FORCE con el plan de respaldo.
    force_reinstall = not preserve_existing
    running_databases = precheck_result.get("running_databases", {})
    web_server = form.get("web_server", "nginx")
    if web_server not in ("nginx", "apache"):
        errors.append("Servidor web inválido (usa nginx o apache).")
    if force_reinstall and form.get("force_confirmation") != "FORCE":
        errors.append("Escribe FORCE para autorizar el borrado y la reinstalación completa.")
    mysql_root_password = postgres_admin_password = ""
    if not force_reinstall:
        db_errors, mysql_root_password, postgres_admin_password = verify_database_admin_credentials(
            form, running_databases)
        errors.extend(db_errors)

    domain = str(form.get("service_domain", "")).strip().strip(".").lower()
    if not DOMAIN_RE.fullmatch(domain):
        errors.append("Dominio DNS inválido. Ejemplo válido: infraestructura.empresa.local")

    reverse_proxy_ip = str(form.get("reverse_proxy_ip", "")).strip()
    if not reverse_proxy_ip:
        reverse_proxy_ip = (precheck_result.get("server_addresses") or {}).get("preferred", "")
    try:
        parsed_ip = ipaddress.ip_address(reverse_proxy_ip)
        if parsed_ip.is_loopback or parsed_ip.is_unspecified:
            errors.append("La IP del reverse proxy debe ser accesible desde la red; localhost no es válido.")
    except ValueError:
        errors.append("La IP del reverse proxy no es una dirección IPv4 o IPv6 válida.")

    service_names = ["netbox", "poweradmin", "graylog", "grafana", "authelia", "vaultwarden"]
    service_names.extend(monitoring_systems)
    hostnames_in = form.get("service_hostnames", {}) or {}
    records, hostnames, used_fqdns = [], {}, set()
    for service in service_names:
        hostname = str(hostnames_in.get(service, service)).strip().strip(".").lower() or service
        fqdn = hostname if hostname.endswith(f".{domain}") else f"{hostname}.{domain}"
        if not FQDN_RE.fullmatch(fqdn):
            errors.append(f"Nombre DNS inválido para {service}: {fqdn}")
            continue
        if fqdn in used_fqdns:
            errors.append(f"Nombre DNS repetido: {fqdn}")
            continue
        used_fqdns.add(fqdn)
        relative_name = fqdn[:-(len(domain) + 1)] if domain else fqdn
        hostnames[service] = fqdn
        records.append({"service": service, "name": relative_name,
                        "fqdn": fqdn, "address": reverse_proxy_ip})

    dns_settings = {
        "service_domain": domain,
        "service_hostnames": hostnames,
        "service_dns_records": records,
        "pdns_zones": [domain] if domain else [],
    }

    ad_in = form.get("active_directory", {}) or {}
    ad_enabled = bool(ad_in.get("ad_enabled"))
    ad_settings = {"ad_enabled": ad_enabled}
    ad_credentials = {}
    if ad_enabled:
        ad_settings.update({
            "ad_url": str(ad_in.get("ad_url", "")).strip() or "ldaps://dc01.midominio.local",
            "ad_base_dn": str(ad_in.get("ad_base_dn", "")).strip() or "DC=midominio,DC=local",
            "ad_bind_user": str(ad_in.get("ad_bind_user", "")).strip()
                or "CN=svc-sso,CN=Users,DC=midominio,DC=local",
            "ad_tls_skip_verify": bool(ad_in.get("ad_tls_skip_verify")),
            "ad_tacacs_admin_group": str(ad_in.get("ad_tacacs_admin_group", "")).strip() or "tacacs-admins",
            "ad_tacacs_readonly_group": str(ad_in.get("ad_tacacs_readonly_group", "")).strip() or "tacacs-operadores",
        })
        ad_credentials["ad_bind_password"] = str(ad_in.get("ad_bind_password", "")) or generate_password()

    creds_in = form.get("credentials", {}) or {}

    def cred_user(key, default):
        return str(creds_in.get(key, "")).strip() or default

    def cred_pass(key):
        return str(creds_in.get(key, "")) or generate_password()

    credentials = {
        "netbox_admin_user": cred_user("netbox_admin_user", "admin"),
        "netbox_admin_password": cred_pass("netbox_admin_password"),
        "poweradmin_admin_user": cred_user("poweradmin_admin_user", "admin"),
        "poweradmin_admin_password": cred_pass("poweradmin_admin_password"),
        "graylog_root_password": cred_pass("graylog_root_password"),
        "opensearch_admin_password": cred_pass("opensearch_admin_password"),
        "grafana_admin_password": cred_pass("grafana_admin_password"),
        "authelia_admin_user": cred_user("authelia_admin_user", "admin"),
        "authelia_admin_password": cred_pass("authelia_admin_password"),
        "tacacs_admin_user": cred_user("tacacs_admin_user", "admin"),
        "tacacs_admin_password": cred_pass("tacacs_admin_password"),
        "tacacs_readonly_user": cred_user("tacacs_readonly_user", "operador"),
        "tacacs_readonly_password": cred_pass("tacacs_readonly_password"),
        "tacacs_enable_password": cred_pass("tacacs_enable_password"),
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
    credentials.update(ad_credentials)
    credentials["mysql_root_password"] = mysql_root_password
    credentials["postgres_admin_password"] = postgres_admin_password

    if "zabbix" in monitoring_systems:
        credentials["zabbix_admin_password"] = cred_pass("zabbix_admin_password")
        credentials["zabbix_db_password"] = generate_password(32)
    if "pandora" in monitoring_systems:
        credentials["pandora_admin_password"] = cred_pass("pandora_admin_password")
        credentials["pandora_db_password"] = generate_password(32)
    if "cacti" in monitoring_systems:
        credentials["cacti_admin_password"] = cred_pass("cacti_admin_password")
        credentials["cacti_db_password"] = generate_password(32)

    # Contraseña de sudo para ejecutar los playbooks sin interacción.
    become_password = str(form.get("become_password", ""))
    if not precheck_result["is_root"]:
        if not become_password:
            errors.append("Falta la contraseña de sudo (necesaria para ejecutar los playbooks).")
        elif not verify_sudo_password(become_password):
            errors.append("La contraseña de sudo no es válida para este usuario.")

    if errors:
        return None, errors

    # Igual que en cli_install.main(): las credenciales van también como
    # extra-vars para que la selección confirmada prevalezca sobre defaults.
    credentials.update(ad_settings)
    credentials.update({
        "force_reinstall": force_reinstall,
        "web_server": web_server,
        "service_domain": dns_settings["service_domain"],
        "service_hostnames": dns_settings["service_hostnames"],
        "service_dns_records": dns_settings["service_dns_records"],
        "pdns_zones": dns_settings["pdns_zones"],
        "enabled_web_services": list(dns_settings["service_hostnames"]),
    })
    add_integration_help(credentials, ad_settings)

    pending = {
        "monitoring_systems": monitoring_systems,
        "enable_wireguard": enable_wireguard,
        "preserve_existing": preserve_existing,
        "force_reinstall": force_reinstall,
        "web_server": web_server,
        "dns_settings": dns_settings,
        "ad_settings": ad_settings,
        "credentials": credentials,
        "become_password": become_password,
        "confirm_token": secrets.token_urlsafe(16),
    }
    return pending, []


def verify_sudo_password(password):
    try:
        result = subprocess.run(
            ["sudo", "-k", "-S", "-p", "", "-v"],
            input=password + "\n", capture_output=True, text=True, timeout=20,
        )
        return result.returncode == 0
    except Exception:
        return False


def build_summary(pending):
    dns = pending["dns_settings"]
    ad = pending["ad_settings"]
    summary = {
        "mandatory": ["NetBox", "PowerDNS", "Graylog", "Grafana", "Authelia", "TACACS+", "Vaultwarden"],
        "monitoring": ", ".join(pending["monitoring_systems"]) or "ninguno",
        "wireguard": "habilitado" if pending["enable_wireguard"] else "deshabilitado",
        "preserve_existing": pending.get("preserve_existing", True),
        "web_server": "Nginx" if pending["web_server"] == "nginx" else "Apache2/httpd",
        "service_domain": dns["service_domain"],
        "reverse_proxy_ip": dns["service_dns_records"][0]["address"] if dns["service_dns_records"] else "",
        "dns_records": [{"service": r["service"], "fqdn": r["fqdn"], "address": r["address"]}
                        for r in dns["service_dns_records"]],
        "ad_enabled": ad["ad_enabled"],
        "ad_details": [],
        "credentials_count": len(pending["credentials"]),
    }
    if ad["ad_enabled"]:
        summary["ad_details"] = [
            f"URL: {ad['ad_url']}",
            f"Base DN: {ad['ad_base_dn']}",
            f"Bind DN: {ad['ad_bind_user']}",
            f"Validación TLS: {'omitida' if ad['ad_tls_skip_verify'] else 'obligatoria'}",
            f"Grupo TACACS+ admin: {ad['ad_tacacs_admin_group']}",
            f"Grupo TACACS+ operador: {ad['ad_tacacs_readonly_group']}",
        ]
    return summary


# ----------------------------------------------------------------------------
# Paso 3: instalación en segundo plano con progreso en vivo
# ----------------------------------------------------------------------------
def run_logged(cmd, cwd=None, input_text=None, env=None, step_id=None):
    """Ejecuta un comando enviando stdout/stderr a la web y a la consola."""
    log_line("$ " + " ".join(cmd))
    full_env = dict(os.environ)
    full_env.update({"ANSIBLE_FORCE_COLOR": "false", "PYTHONUNBUFFERED": "1"})
    if env:
        full_env.update(env)
    proc = subprocess.Popen(
        cmd, cwd=str(cwd or REPO_ROOT), env=full_env, text=True,
        stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        bufsize=1, errors="replace",
    )
    if input_text is not None:
        try:
            proc.stdin.write(input_text)
            proc.stdin.close()
        except BrokenPipeError:
            pass
    for line in proc.stdout:
        log_line(line)
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"El comando terminó con código {rc}: {' '.join(cmd)}"
                           + (f" (paso {step_id})" if step_id else ""))


def sudo_wrap(cmd, become_password):
    """Antepone sudo -S cuando no somos root; devuelve (cmd, input_text)."""
    if os.geteuid() == 0:
        return cmd, None
    return ["sudo", "-S", "-p", ""] + cmd, become_password + "\n"


REQUIRED_NODE_VERSION = "20.20.2"


def node_version():
    try:
        result = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            return result.stdout.strip().lstrip("v")
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def install_system_dependencies_web(precheck_result, become_password):
    os_family = precheck_result["os_family"]
    missing_commands = precheck_result["missing_commands"]

    def run_priv(base):
        cmd, stdin = sudo_wrap(base, become_password)
        run_logged(cmd, input_text=stdin)

    if os_family == "debian":
        log_line("Distribución basada en Debian/Ubuntu detectada.")
        run_priv(["apt-get", "update", "-y"])
        if missing_commands:
            run_priv(["apt-get", "install", "-y", "python3-pip", "python3-yaml", "ansible"])
    elif os_family == "rhel":
        log_line("Distribución basada en RedHat/Rocky Linux detectada.")
        run_priv(["dnf", "install", "-y", "epel-release"])
        if missing_commands:
            run_priv(["dnf", "install", "-y", "python3-pip", "python3-pyyaml", "ansible"])
    if not missing_commands:
        log_line("Las dependencias principales ya están disponibles.")

    installed_node = node_version()
    if installed_node == REQUIRED_NODE_VERSION:
        log_line(f"Node.js v{installed_node} ya está instalado; no se reinstala.")
    elif os_family == "debian":
        log_line(f"Instalando Node.js v{REQUIRED_NODE_VERSION} desde NodeSource 20.x...")
        run_priv(["apt-get", "install", "-y", "curl", "ca-certificates"])
        run_priv(["bash", "-c", "curl -fsSL https://deb.nodesource.com/setup_20.x | bash -"])
        run_priv(["apt-get", "install", "-y", "nodejs"])
    elif os_family == "rhel":
        log_line(f"Instalando Node.js v{REQUIRED_NODE_VERSION} desde NodeSource 20.x...")
        log_line("Eliminando repositorios NodeSource antiguos y su caché (incluido 16.x)...")
        run_priv(["dnf", "install", "-y", "curl", "ca-certificates"])
        if installed_node:
            run_priv(["dnf", "remove", "-y", "nodejs"])
        run_priv(["bash", "-c", "rm -f /etc/yum.repos.d/nodesource*.repo"])
        run_priv(["dnf", "module", "reset", "-y", "nodejs"])
        run_priv(["dnf", "clean", "all"])
        setup_script = "/tmp/nodesource_setup_20.sh"
        run_priv(["curl", "-fsSL", "https://rpm.nodesource.com/setup_20.x",
                  "-o", setup_script])
        run_priv(["bash", setup_script])
        run_priv(["dnf", "clean", "all"])
        run_priv(["dnf", "install", "-y", "nodejs"])

    final_node = node_version()
    if final_node != REQUIRED_NODE_VERSION:
        raise RuntimeError(
            f"Se requiere Node.js v{REQUIRED_NODE_VERSION}, pero quedó instalada "
            f"v{final_node or 'ninguna'}. Revisa la disponibilidad del repositorio NodeSource 20.x."
        )
    log_line(f"Node.js v{final_node} verificado correctamente.")

    log_line("Instalando colecciones de Ansible Galaxy...")
    run_logged([
        "ansible-galaxy", "collection", "install",
        "ansible.posix", "community.general", "community.postgresql",
        "community.mysql", "community.docker",
    ])

    if REQUIREMENTS_PATH.exists():
        log_line(f"Instalando dependencias Python en {INTEGRATION_VENV}...")
        try:
            run_logged([sys.executable, "-m", "venv", str(INTEGRATION_VENV)])
        except RuntimeError:
            package = "python3-venv" if os_family == "debian" else "python3-virtualenv"
            manager = "apt-get" if os_family == "debian" else "dnf"
            cmd, stdin = sudo_wrap([manager, "install", "-y", package], become_password)
            run_logged(cmd, input_text=stdin)
            run_logged([sys.executable, "-m", "venv", str(INTEGRATION_VENV)])
        venv_python = INTEGRATION_VENV / "bin" / "python"
        run_logged([str(venv_python), "-m", "pip", "install", "--upgrade", "pip"])
        run_logged([str(venv_python), "-m", "pip", "install", "-r", str(REQUIREMENTS_PATH)])


def install_worker():
    pending = STATE["pending"]
    precheck_result = STATE["precheck"]
    become_password = pending["become_password"]
    services = cli_install.installation_services(
        pending["monitoring_systems"], pending.get("preserve_existing", True))
    checkpoint, resumed = cli_install.prepare_installation_state(
        services, force_fresh=not pending.get("preserve_existing", True))
    completed = set(checkpoint.get("completed_steps", []))
    failures = list(checkpoint.get("failed_steps", []))

    def record_failure(step, exc):
        message = str(exc) or exc.__class__.__name__
        failures[:] = [failure for failure in failures if failure.get("step") != step]
        failures.append({"step": step, "error": message})
        cli_install.record_installation_failure(checkpoint, step, message)
        set_step_status(step, "error")
        log_line(f"✘ {step}: {message}")
        log_line("↷ Se omite este paso y continúa la instalación.")

    steps = [
        {"id": "config", "label": "Generar config.yml", "status": "pending"},
        {"id": "credentials", "label": "Guardar credenciales", "status": "pending"},
        {"id": "deps", "label": "Dependencias de sistema y Ansible", "status": "pending"},
    ]
    steps.extend({
        "id": s,
        "label": (
            "Respaldar bases de datos y configuraciones existentes" if s == "backup-install"
            else "FORCE: borrar instalación y dependencias existentes" if s == "cleanup-install"
            else "Validar URLs de todas las plataformas" if s == "validation-install"
            else f"Instalar {s}"
        ),
        "status": "pending",
    } for s in services)
    with LOCK:
        STATE["steps"] = steps
        STATE["phase"] = "installing"
        STATE["error"] = None

    current = None
    checkpoint = None
    try:
        current = "config"
        set_step_status(current, "running")
        if resumed:
            log_line("✔ Configuración ya guardada; se omite al reanudar.")
        else:
            backup_path = (cli_install.backup_repository_configuration()
                           if pending.get("preserve_existing", True) else None)
            if backup_path:
                log_line(f"=== Configuración anterior respaldada en {backup_path} ===")
            log_line("=== Generando configuración central en config.yml ===")
            cli_install.update_config_file(
                pending["monitoring_systems"], pending["enable_wireguard"],
                pending["web_server"], pending["dns_settings"], pending["ad_settings"],
            )
        set_step_status(current, "ok")

        if resumed:
            checkpoint["status"] = "running"
            checkpoint["last_error"] = None
            cli_install.save_installation_state(checkpoint)
            log_line("=== Checkpoint compatible encontrado: reanudando instalación ===")
            log_line("Pasos completados: " + (", ".join(completed) or "ninguno"))

        current = "credentials"
        set_step_status(current, "running")
        if resumed:
            log_line("✔ Credenciales ya guardadas; se omiten al reanudar.")
        elif pending.get("preserve_existing", True) and CREDENTIALS_PATH.is_file():
            existing_credentials = json.loads(CREDENTIALS_PATH.read_text(encoding="utf-8"))
            existing_credentials["mysql_root_password"] = pending["credentials"]["mysql_root_password"]
            existing_credentials["postgres_admin_password"] = pending["credentials"]["postgres_admin_password"]
            cli_install.write_credentials_file(existing_credentials)
            log_line(f"=== Conservando credenciales existentes y agregando accesos administrativos: {CREDENTIALS_PATH} ===")
        else:
            log_line("=== Generando archivo de credenciales ===")
            cli_install.write_credentials_file(pending["credentials"])
            log_line(f"Credenciales guardadas en {CREDENTIALS_PATH} (permisos 0600).")
        set_step_status(current, "ok")

        # Contraseña become para Ansible en archivo temporal privado.
        extra_become = []
        if os.geteuid() != 0:
            CREDENTIALS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
            BECOME_PATH.write_text(
                json.dumps({"ansible_become_password": become_password}) + "\n",
                encoding="utf-8",
            )
            BECOME_PATH.chmod(0o600)
            extra_become = ["--extra-vars", f"@{BECOME_PATH}"]

        # Las dependencias van primero: la fase FORCE también se ejecuta con
        # ansible-playbook, que en una máquina limpia aún no está instalado.
        current = "deps"
        set_step_status(current, "running")
        if "dependencies" in completed:
            log_line("✔ Dependencias ya completadas según checkpoint; se omiten.")
        else:
            log_line("=== Instalando dependencias de sistema y Python ===")
            cli_install.update_installation_state(checkpoint, step="dependencies", error=None)
            try:
                install_system_dependencies_web(precheck_result, become_password)
                cli_install.update_installation_state(checkpoint, step="dependencies", completed=True)
                completed.add("dependencies")
                failures[:] = [f for f in failures if f.get("step") != "dependencies"]
                set_step_status(current, "ok")
            except (RuntimeError, subprocess.CalledProcessError, OSError) as exc:
                record_failure("dependencies", exc)
                set_step_status(current, "error")
        if "dependencies" in completed:
            set_step_status(current, "ok")

        # FORCE es una fase destructiva previa: borrar primero, instalar después.
        if "cleanup-install" in services and "cleanup-install" not in completed:
            current = "cleanup-install"
            set_step_status(current, "running")
            log_line("=== FORCE: eliminando completamente la instalación anterior ===")
            cli_install.update_installation_state(checkpoint, step=current, error=None)
            try:
                run_logged(
                    ["ansible-playbook", "-i", "inventory.ini", "playbook.yml",
                     "--extra-vars", f"@{CREDENTIALS_PATH}"] + extra_become,
                    cwd=REPO_ROOT / current, step_id=current,
                )
                cli_install.update_installation_state(checkpoint, step=current, completed=True)
                completed.add(current)
                failures[:] = [f for f in failures if f.get("step") != current]
                set_step_status(current, "ok")
                log_line("✔ Limpieza FORCE completada; comienza la reinstalación desde cero.")
            except (RuntimeError, subprocess.CalledProcessError, OSError) as exc:
                record_failure(current, exc)

        for service in services:
            if service == "cleanup-install":
                continue
            current = service
            if service in completed:
                log_line(f"✔ {service} ya estaba completado; se omite.")
                set_step_status(current, "ok")
                continue
            set_step_status(current, "running")
            log_line(f"=== Instalando {service} ===")
            cli_install.update_installation_state(checkpoint, step=service, error=None)
            try:
                run_logged(
                    ["ansible-playbook", "-i", "inventory.ini", "playbook.yml",
                     "--extra-vars", f"@{CREDENTIALS_PATH}"] + extra_become,
                    cwd=REPO_ROOT / service, step_id=service,
                )
                log_line(f"✔ {service} instalado correctamente.")
                cli_install.update_installation_state(checkpoint, step=service, completed=True)
                completed.add(service)
                failures[:] = [f for f in failures if f.get("step") != service]
                set_step_status(current, "ok")
            except (RuntimeError, subprocess.CalledProcessError, OSError) as exc:
                record_failure(service, exc)

        log_line("=== Instalación terminada ===")
        if failures:
            log_line(f"=== Resumen: {len(failures)} paso(s) fallaron ===")
            for failure in failures:
                log_line(f"✘ {failure['step']}: {failure['error']}")
        else:
            log_line("=== Resumen: todos los pasos terminaron correctamente ===")
        log_line(f"Credenciales: {CREDENTIALS_PATH}")
        cli_install.update_installation_state(
            checkpoint, status="complete_with_errors" if failures else "complete")
        with LOCK:
            STATE["phase"] = "done"
            STATE["error"] = (f"Instalación terminada con {len(failures)} fallo(s). "
                              "Consulta el resumen del registro." if failures else None)
    except (RuntimeError, SystemExit, Exception) as exc:
        if current:
            set_step_status(current, "error")
        message = str(exc) or exc.__class__.__name__
        log_line(f"✘ Error: {message}")
        if checkpoint is not None:
            cli_install.update_installation_state(
                checkpoint, step=current, error=message, status="failed")
        with LOCK:
            STATE["phase"] = "error"
            STATE["error"] = message
    finally:
        if BECOME_PATH.exists():
            BECOME_PATH.unlink()


# ----------------------------------------------------------------------------
# Servidor HTTP propio (librería estándar)
# ----------------------------------------------------------------------------
class InstallerHandler(BaseHTTPRequestHandler):
    server_version = "WebInstaller/1.0"

    def log_message(self, fmt, *args):
        pass  # sin ruido en la terminal; el progreso vive en la web

    # --- helpers -------------------------------------------------------
    def _send(self, code, body, content_type="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self, query):
        token = self.headers.get("X-Auth-Token") or (query.get("token") or [""])[0]
        return secrets.compare_digest(token, ACCESS_TOKEN)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 1_000_000:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    # --- rutas ---------------------------------------------------------
    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if not self._authorized(query):
            self._send(403, {"error": "Token de acceso inválido. Usa la URL impresa en la terminal."})
            return
        if parsed.path == "/":
            self._send(200, INDEX_HTML.replace("__TOKEN__", ACCESS_TOKEN).encode(),
                       "text/html; charset=utf-8")
        elif parsed.path.startswith("/assets/platforms/"):
            name = parsed.path.removeprefix("/assets/platforms/")
            if not re.fullmatch(r"[a-z0-9-]+\.(?:svg|png)", name):
                self._send(404, {"error": "Recurso no encontrado"})
                return
            asset = WEB_ASSET_ROOT / "platforms" / name
            if not asset.is_file():
                self._send(404, {"error": "Recurso no encontrado"})
                return
            content_type = "image/svg+xml" if asset.suffix == ".svg" else "image/png"
            self._send(200, asset.read_bytes(), content_type)
        elif parsed.path == "/api/progress":
            offset = int((query.get("offset") or ["0"])[0])
            with LOCK:
                log = STATE["log"][offset:]
                total_steps = len(STATE["steps"])
                done_steps = sum(1 for s in STATE["steps"] if s["status"] == "ok")
                self._send(200, {
                    "phase": STATE["phase"],
                    "steps": STATE["steps"],
                    "percent": round(100 * done_steps / total_steps) if total_steps else 0,
                    "log": log,
                    "next_offset": offset + len(log),
                    "error": STATE["error"],
                })
        elif parsed.path == "/api/draft":
            self._send(200, {"draft": load_form_draft()})
        else:
            self._send(404, {"error": "No encontrado"})

    def do_POST(self):
        parsed = urlparse(self.path)
        if not self._authorized(parse_qs(parsed.query)):
            self._send(403, {"error": "Token de acceso inválido."})
            return
        body = self._read_json()

        if parsed.path == "/api/draft":
            save_form_draft(body)
            self._send(200, {"ok": True})

        elif parsed.path == "/api/precheck":
            result = run_precheck()
            with LOCK:
                STATE["precheck"] = result
                if STATE["phase"] in ("idle", "plan_confirmed", "reviewing"):
                    STATE["phase"] = "idle"
            self._send(200, result)

        elif parsed.path == "/api/plan/confirm":
            with LOCK:
                if STATE["precheck"] is None or STATE["precheck"]["fatal"]:
                    self._send(409, {"error": "El precheck tiene bloqueos; corrígelos y repítelo."})
                    return
                if STATE["phase"] in ("installing", "done"):
                    self._send(409, {"error": "La instalación ya está en curso o terminada."})
                    return
                STATE["phase"] = "plan_confirmed"
            self._send(200, {"ok": True})

        elif parsed.path == "/api/summary":
            with LOCK:
                if STATE["phase"] not in ("plan_confirmed", "reviewing"):
                    self._send(409, {"error": "Primero confirma el plan de ejecución."})
                    return
                precheck_result = STATE["precheck"]
            pending, errors = validate_form(body, precheck_result)
            if errors:
                self._send(400, {"errors": errors})
                return
            with LOCK:
                STATE["pending"] = pending
                STATE["phase"] = "reviewing"
            save_form_draft(body)
            self._send(200, {"summary": build_summary(pending),
                             "confirm_token": pending["confirm_token"]})

        elif parsed.path == "/api/install":
            with LOCK:
                pending = STATE["pending"]
                if STATE["phase"] != "reviewing" or pending is None:
                    self._send(409, {"error": "No hay configuración pendiente de confirmar."})
                    return
                if body.get("confirm_token") != pending["confirm_token"]:
                    self._send(409, {"error": "Confirmación inválida; revisa el resumen de nuevo."})
                    return
            threading.Thread(target=install_worker, daemon=True).start()
            self._send(200, {"ok": True})

        else:
            self._send(404, {"error": "No encontrado"})


# ----------------------------------------------------------------------------
# Interfaz web (una sola página, sin dependencias externas)
# ----------------------------------------------------------------------------
INDEX_HTML = r"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Instalador de Infraestructura</title>
<style>
  :root{
    --bg:#050811; --panel:rgba(13,20,38,.72); --panel2:rgba(22,31,55,.76);
    --line:rgba(166,190,230,.13); --line2:rgba(166,190,230,.25);
    --text:#f1f5fc; --muted:#93a2bb; --faint:#5f6d85;
    --accent:#55d6ff; --accent2:#9d8cff;
    --green:#3ddba4; --red:#ff7b8f; --amber:#ffc65c;
    --grad:linear-gradient(125deg,#55d6ff 0%,#718cff 48%,#a987ff 100%);
    --radius:20px;
    --font:"Inter","SF Pro Display",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
    --mono:"JetBrains Mono","SFMono-Regular",ui-monospace,Menlo,Consolas,monospace;
  }
  *{box-sizing:border-box;margin:0}
  html,body{height:100%;overflow:hidden}
  body{
    font-family:var(--font);color:var(--text);background:var(--bg);
    background-image:
      radial-gradient(900px 520px at 88% -12%,rgba(93,114,255,.20),transparent 62%),
      radial-gradient(700px 460px at -10% 35%,rgba(67,213,255,.11),transparent 62%),
      radial-gradient(760px 520px at 66% 118%,rgba(158,116,255,.10),transparent 64%),
      linear-gradient(145deg,#050811 0%,#080d1a 52%,#050711 100%);
    background-attachment:fixed;
    -webkit-font-smoothing:antialiased;
  }
  body::before{content:"";position:fixed;inset:0;pointer-events:none;opacity:.22;
    background-image:linear-gradient(rgba(255,255,255,.018) 1px,transparent 1px),
      linear-gradient(90deg,rgba(255,255,255,.018) 1px,transparent 1px);
    background-size:48px 48px;mask-image:linear-gradient(to bottom,black,transparent 80%)}
  .app{display:flex;height:100dvh;overflow:hidden}

  /* ---------- sidebar ---------- */
  .side{
    width:286px;flex-shrink:0;padding:28px 22px;display:flex;flex-direction:column;gap:26px;
    border-right:1px solid var(--line);
    background:linear-gradient(180deg,rgba(16,24,44,.78),rgba(7,11,22,.68));
    backdrop-filter:blur(24px);position:relative;height:100dvh;
  }
  .side::after{content:"";position:absolute;top:0;right:-1px;width:1px;height:34%;
    background:linear-gradient(transparent,var(--accent),transparent);opacity:.65}
  .brand{display:flex;align-items:center;gap:14px}
  .brand-mark{
    width:44px;height:44px;border-radius:14px;background:var(--grad);
    display:grid;place-items:center;font-size:19px;font-weight:800;color:#03101d;
    box-shadow:0 12px 34px rgba(76,194,255,.24),inset 0 1px rgba(255,255,255,.5);
  }
  .brand-name{font-weight:700;font-size:.98rem;letter-spacing:.01em}
  .brand-sub{font-size:.72rem;color:var(--muted);margin-top:2px}
  .nav{display:flex;flex-direction:column;gap:4px}
  .nav-item{
    display:flex;align-items:center;gap:13px;padding:9px 12px;border-radius:13px;
    border:1px solid transparent;transition:all .25s;
  }
  .nav-item .n{
    width:27px;height:27px;border-radius:50%;display:grid;place-items:center;flex-shrink:0;
    font-size:.72rem;font-weight:700;color:var(--muted);
    border:1.5px solid var(--line2);transition:all .25s;
  }
  .nav-item .t{font-size:.86rem;font-weight:600;color:var(--muted)}
  .nav-item .d{font-size:.7rem;color:var(--faint);color:#5b6679;margin-top:1px}
  .nav-item.active{background:linear-gradient(100deg,rgba(85,214,255,.10),rgba(157,140,255,.06));
    border-color:rgba(85,214,255,.22);box-shadow:inset 3px 0 0 rgba(85,214,255,.75)}
  .nav-item.active .n{background:var(--grad);border-color:transparent;color:#03101d;box-shadow:0 0 16px rgba(76,194,255,.45)}
  .nav-item.active .t{color:var(--text)}
  .nav-item.done .n{border-color:var(--green);color:var(--green)}
  .nav-item.done .t{color:#b9c4d6}
  .side-foot{margin-top:auto;font-size:.72rem;color:#5b6679;line-height:1.6;
    border-top:1px solid var(--line);padding-top:18px}

  /* ---------- contenido ---------- */
  .main{flex:1;padding:34px clamp(28px,4vw,64px) 44px;max-width:1060px;height:100dvh;
    overflow-y:auto;scrollbar-width:none;overscroll-behavior:contain}
  .main::-webkit-scrollbar{display:none}
  .topbar{margin-bottom:22px;padding-left:2px}
  .kicker{font-size:.68rem;font-weight:700;letter-spacing:.18em;text-transform:uppercase;
    background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent}
  .topbar h1{font-size:clamp(1.55rem,2.6vw,2.1rem);font-weight:750;letter-spacing:-.04em;margin-top:5px}
  .topbar p{color:var(--muted);font-size:.9rem;margin-top:6px}

  .card{
    position:relative;background:linear-gradient(145deg,rgba(24,34,59,.80),rgba(9,15,29,.72));
    border:1px solid rgba(178,199,235,.15);border-radius:var(--radius);
    padding:26px;margin-bottom:16px;backdrop-filter:blur(22px);
    box-shadow:0 30px 80px -36px rgba(0,0,0,.95),inset 0 1px rgba(255,255,255,.055);
    animation:rise .35s ease both;
  }
  @keyframes rise{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}
  .hidden{display:none!important}

  label{display:block;font-size:.7rem;font-weight:600;letter-spacing:.1em;
    text-transform:uppercase;color:var(--muted);margin:16px 0 7px}
  input[type=text],input[type=password]{
    width:100%;padding:11px 14px;border-radius:11px;font-size:.9rem;color:var(--text);
    background:rgba(2,6,16,.60);border:1px solid var(--line2);outline:none;
    transition:border .2s, box-shadow .2s;font-family:var(--font);
  }
  input:focus{border-color:var(--accent);box-shadow:0 0 0 3px rgba(76,194,255,.12),0 8px 22px rgba(0,0,0,.18)}
  input::placeholder{color:#4b5670}
  .grid2{display:grid;grid-template-columns:1fr 1fr;gap:4px 20px}
  @media(max-width:1100px){.grid2{grid-template-columns:1fr}}

  .btn{
    display:inline-flex;align-items:center;gap:8px;margin-top:22px;margin-right:10px;
    padding:12px 22px;border-radius:12px;border:0;cursor:pointer;
    font-family:var(--font);font-size:.88rem;font-weight:700;color:#03101d;
    background:var(--grad);box-shadow:0 12px 32px -10px rgba(76,194,255,.58),inset 0 1px rgba(255,255,255,.42);
    transition:transform .15s, box-shadow .15s, opacity .15s;
  }
  .btn:hover{transform:translateY(-1px);box-shadow:0 14px 32px -8px rgba(76,194,255,.6)}
  .btn:disabled{opacity:.45;cursor:not-allowed;transform:none}
  .btn.ghost{background:transparent;color:var(--muted);border:1px solid var(--line2);box-shadow:none}
  .btn.ghost:hover{color:var(--text);border-color:var(--accent)}
  .btn.danger-ok{background:linear-gradient(120deg,#3ddba4,#4cc2ff)}

  .muted{color:var(--muted);font-size:.84rem;line-height:1.6}
  .ok{color:var(--green)} .bad{color:var(--red)} .warn{color:var(--amber)}
  .errors{color:var(--red);font-size:.85rem;white-space:pre-line;margin-top:14px;line-height:1.6}

  /* chips de componentes obligatorios */
  .chips{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 4px}
  .chip{padding:6px 13px;border-radius:999px;font-size:.76rem;font-weight:600;
    border:1px solid rgba(85,214,255,.18);color:#c5d4e9;background:rgba(85,214,255,.045);
    display:inline-flex;align-items:center;gap:7px}
  .chip img{width:16px;height:16px;object-fit:contain}

  /* tiles seleccionables */
  .tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px;margin-top:10px}
  .tile{
    position:relative;padding:16px;border-radius:14px;cursor:pointer;user-select:none;
    border:1px solid var(--line2);background:linear-gradient(145deg,rgba(255,255,255,.035),rgba(255,255,255,.012));
    transition:transform .2s,border-color .2s,box-shadow .2s,background .2s;
  }
  .tile:hover{border-color:rgba(85,214,255,.65);transform:translateY(-2px);box-shadow:0 16px 28px -20px rgba(85,214,255,.5)}
  .tile.sel{border-color:var(--accent);background:rgba(76,194,255,.07);
    box-shadow:0 0 0 1px var(--accent), 0 12px 30px -14px rgba(76,194,255,.4)}
  .tile .tt{font-weight:700;font-size:.9rem}
  .tile .td{font-size:.75rem;color:var(--muted);margin-top:4px;line-height:1.45}
  .tile-icon{width:34px;height:34px;border-radius:10px;display:grid;place-items:center;
    margin-bottom:12px;color:var(--accent);background:rgba(85,214,255,.08);
    border:1px solid rgba(85,214,255,.14)}
  .tile-icon svg,.summary-icon svg{width:18px;height:18px;stroke:currentColor;fill:none;
    stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
  .tile-icon img{width:23px;height:23px;object-fit:contain}
  .tile .mark{
    position:absolute;top:12px;right:12px;width:20px;height:20px;border-radius:50%;
    border:1.5px solid var(--line2);display:grid;place-items:center;font-size:.62rem;
    color:transparent;transition:all .2s;
  }
  .tile.sel .mark{background:var(--grad);border-color:transparent;color:#03101d;font-weight:800}

  /* checklist precheck */
  .checks{display:flex;flex-direction:column;gap:9px;margin-top:6px}
  .check-row{display:flex;align-items:center;gap:12px;padding:11px 14px;border-radius:11px;
    border:1px solid var(--line);background:rgba(255,255,255,.015);font-size:.86rem}
  .check-row .ic{width:22px;height:22px;border-radius:50%;display:grid;place-items:center;
    font-size:.68rem;font-weight:800;flex-shrink:0}
  .check-row.good .ic{background:rgba(61,219,164,.15);color:var(--green)}
  .check-row.fail .ic{background:rgba(255,123,143,.15);color:var(--red)}
  .check-row .cd{margin-left:auto;color:#5b6679;font-size:.74rem;font-family:var(--mono);
    max-width:46%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .plan-list{margin:10px 0 0;padding:0;list-style:none}
  .plan-list li{display:flex;gap:10px;padding:7px 0;font-size:.86rem;color:#c3cddd;line-height:1.5}
  .plan-list li::before{content:"→";color:var(--accent);font-weight:700}

  /* plataforma */
  .plat-head{display:flex;align-items:center;gap:16px;margin-bottom:6px}
  .plat-badge{width:52px;height:52px;border-radius:15px;display:grid;place-items:center;
    font-weight:800;font-size:1rem;letter-spacing:.02em;flex-shrink:0}
  .plat-badge img{width:31px;height:31px;object-fit:contain}
  .plat-name{font-size:1.15rem;font-weight:700;letter-spacing:-.01em}
  .plat-desc{font-size:.8rem;color:var(--muted);margin-top:3px}
  .plat-count{margin-left:auto;font-size:.7rem;font-weight:700;letter-spacing:.12em;
    text-transform:uppercase;color:var(--muted);border:1px solid var(--line2);
    padding:6px 12px;border-radius:999px;white-space:nowrap}
  .plat-dots{display:flex;gap:6px;margin:18px 0 2px}
  .plat-dots span{height:4px;flex:1;border-radius:99px;background:var(--line);transition:background .3s}
  .plat-dots span.on{background:var(--grad)}
  .fqdn-wrap{display:flex;align-items:stretch}
  .fqdn-wrap input{border-radius:11px 0 0 11px;border-right:0}
  .fqdn-suffix{display:flex;align-items:center;padding:0 14px;font-family:var(--mono);
    font-size:.78rem;color:var(--accent);background:rgba(76,194,255,.06);
    border:1px solid var(--line2);border-left:0;border-radius:0 11px 11px 0;white-space:nowrap}
  .note{display:flex;gap:10px;margin-top:16px;padding:12px 14px;border-radius:11px;
    font-size:.8rem;color:#b9c4d6;line-height:1.55;
    background:rgba(76,194,255,.05);border:1px solid rgba(76,194,255,.18)}

  /* resumen */
  .sum-hero{display:flex;align-items:center;gap:16px;margin-bottom:18px;padding:18px 20px;
    border-radius:16px;border:1px solid rgba(85,214,255,.18);
    background:linear-gradient(110deg,rgba(85,214,255,.09),rgba(157,140,255,.06))}
  .sum-hero .orb{width:48px;height:48px;border-radius:15px;display:grid;place-items:center;
    color:#06101d;background:var(--grad);box-shadow:0 12px 30px rgba(85,214,255,.2)}
  .sum-hero .orb svg{width:23px;height:23px;stroke:currentColor;fill:none;stroke-width:1.8}
  .sum-hero strong{display:block;font-size:1.02rem}.sum-hero span{display:block;color:var(--muted);font-size:.78rem;margin-top:3px}
  .sum-hero .ready{margin-left:auto;color:var(--green);font-size:.7rem;font-weight:800;
    letter-spacing:.1em;text-transform:uppercase;padding:7px 11px;border-radius:999px;
    border:1px solid rgba(61,219,164,.25);background:rgba(61,219,164,.06)}
  .sum-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
  @media(max-width:1100px){.sum-grid{grid-template-columns:1fr}}
  .sum-box{border:1px solid var(--line);border-radius:16px;padding:18px;
    background:linear-gradient(145deg,rgba(255,255,255,.035),rgba(255,255,255,.012))}
  .sum-title{display:flex;align-items:center;gap:10px;margin-bottom:14px}
  .summary-icon{width:32px;height:32px;border-radius:10px;display:grid;place-items:center;
    color:var(--accent);background:rgba(85,214,255,.07);border:1px solid rgba(85,214,255,.13)}
  .sum-box h3{font-size:.7rem;font-weight:750;letter-spacing:.14em;text-transform:uppercase;color:#cbd7e8}
  .sum-box ul{list-style:none;padding:0;margin:0}
  .sum-box li{font-size:.82rem;padding:5px 0;color:#cdd6e4;line-height:1.5}
  .sum-box li b{color:var(--text)}
  .sum-box li.mono{font-family:var(--mono);font-size:.76rem;color:#9fb2cc}
  .sum-row{display:flex;justify-content:space-between;gap:20px;border-bottom:1px solid var(--line)}
  .sum-row:last-child{border:0}.sum-row span:first-child{color:var(--muted)}
  .service-pills{display:flex;flex-wrap:wrap;gap:7px}.service-pill{font-size:.72rem;color:#c8d5e7;
    padding:6px 9px;border-radius:9px;background:rgba(255,255,255,.035);border:1px solid var(--line);
    display:inline-flex;align-items:center;gap:7px}
  .service-pill img{width:15px;height:15px;object-fit:contain}
  .dns-list{display:grid;grid-template-columns:1fr 1fr;gap:8px}
  .dns-item{display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:11px;
    background:rgba(2,6,16,.34);border:1px solid var(--line);min-width:0}
  .dns-dot{width:7px;height:7px;border-radius:50%;background:var(--green);box-shadow:0 0 9px rgba(61,219,164,.7)}
  .dns-name{font-family:var(--mono);font-size:.72rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .dns-ip{margin-left:auto;font-family:var(--mono);font-size:.68rem;color:var(--muted)}
  .ip-detect{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:9px}
  .ip-choice{border:1px solid var(--line2);background:rgba(255,255,255,.025);color:var(--muted);
    border-radius:999px;padding:6px 10px;font:600 .7rem var(--font);cursor:pointer}
  .ip-choice:hover{border-color:var(--accent);color:var(--text)}
  .detect-label{font-size:.72rem;color:var(--faint)}

  /* modal de mensajes; sustituye los diálogos nativos del navegador */
  .modal-layer{position:fixed;inset:0;z-index:1000;display:grid;place-items:center;padding:20px;
    background:rgba(1,4,12,.72);backdrop-filter:blur(12px);animation:modalFade .18s ease}
  .modal-box{width:min(440px,100%);padding:24px;border-radius:20px;
    border:1px solid rgba(178,199,235,.2);
    background:linear-gradient(145deg,rgba(25,36,62,.98),rgba(8,14,28,.98));
    box-shadow:0 36px 100px rgba(0,0,0,.72),inset 0 1px rgba(255,255,255,.07);
    animation:modalRise .22s ease}
  .modal-head{display:flex;align-items:center;gap:13px;margin-bottom:12px}
  .modal-symbol{width:40px;height:40px;border-radius:13px;display:grid;place-items:center;
    color:var(--red);font-size:1.05rem;font-weight:800;background:rgba(255,123,143,.1);
    border:1px solid rgba(255,123,143,.2)}
  .modal-title{font-size:1.02rem;font-weight:750;letter-spacing:-.01em}
  .modal-message{color:#b8c5d8;font-size:.86rem;line-height:1.65;white-space:pre-wrap}
  .modal-actions{display:flex;justify-content:flex-end;margin-top:20px}
  .modal-actions .btn{margin:0}
  @keyframes modalFade{from{opacity:0}to{opacity:1}}
  @keyframes modalRise{from{opacity:0;transform:translateY(8px) scale(.98)}to{opacity:1;transform:none}}

  /* progreso */
  .prog-top{display:flex;align-items:baseline;gap:14px;margin-bottom:8px}
  .pct-big{font-size:2.6rem;font-weight:800;letter-spacing:-.03em;
    background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent}
  .phase-tag{font-size:.78rem;font-weight:700;color:var(--muted);letter-spacing:.06em;text-transform:uppercase}
  .bar{height:9px;background:rgba(3,7,18,.8);border-radius:99px;overflow:hidden;
    border:1px solid var(--line);margin:8px 0 22px}
  .bar>div{height:100%;width:0%;border-radius:99px;background:var(--grad);
    transition:width .6s cubic-bezier(.4,0,.2,1);position:relative;overflow:hidden}
  .bar>div::after{content:"";position:absolute;inset:0;
    background:linear-gradient(90deg,transparent,rgba(255,255,255,.35),transparent);
    animation:shimmer 1.6s infinite}
  @keyframes shimmer{from{transform:translateX(-100%)}to{transform:translateX(100%)}}
  .tasks{display:flex;flex-direction:column;gap:7px;margin-bottom:22px}
  .task{display:flex;align-items:center;gap:12px;padding:10px 14px;border-radius:11px;
    border:1px solid var(--line);background:rgba(255,255,255,.015);font-size:.85rem}
  .dot{width:10px;height:10px;border-radius:50%;flex-shrink:0}
  .dot.pending{background:#2c3648}
  .dot.running{background:var(--amber);box-shadow:0 0 10px var(--amber);animation:blink 1s infinite}
  .dot.ok{background:var(--green);box-shadow:0 0 8px rgba(61,219,164,.6)}
  .dot.error{background:var(--red);box-shadow:0 0 8px rgba(255,123,143,.6)}
  @keyframes blink{50%{opacity:.35}}
  .task .st{margin-left:auto;font-size:.68rem;font-weight:700;letter-spacing:.1em;
    text-transform:uppercase;color:var(--muted)}

  .term{border:1px solid var(--line);border-radius:13px;overflow:hidden;
    background:#01040c;box-shadow:inset 0 2px 18px rgba(0,0,0,.6)}
  .term-bar{display:flex;align-items:center;gap:7px;padding:10px 14px;
    background:rgba(255,255,255,.03);border-bottom:1px solid var(--line)}
  .term-bar i{width:11px;height:11px;border-radius:50%;display:block}
  .term-bar i:nth-child(1){background:#ff5f57}.term-bar i:nth-child(2){background:#febc2e}
  .term-bar i:nth-child(3){background:#28c840}
  .term-bar span{margin-left:8px;font-size:.72rem;color:#5b6679;font-family:var(--mono)}
  pre#log{padding:16px;font-family:var(--mono);font-size:.74rem;line-height:1.6;
    max-height:400px;overflow:auto;scrollbar-width:none;white-space:pre-wrap;
    word-break:break-word;color:#a8b8d0}
  pre#log::-webkit-scrollbar{display:none}

  @media(max-width:900px){
    .app{flex-direction:column}
    .side{width:100%;height:auto;position:static;flex-direction:row;align-items:center;
      gap:16px;padding:16px 20px;overflow-x:auto;scrollbar-width:none}
    .side::-webkit-scrollbar{display:none}
    .nav{flex-direction:row}
    .nav-item .t,.nav-item .d{display:none}
    .side-foot{display:none}
    .main{padding:24px 18px 40px;height:auto;min-height:0}
  }
  @media(max-width:620px){.dns-list{grid-template-columns:1fr}.sum-hero .ready{display:none}}
</style>
</head>
<body>
<div class="app">
  <aside class="side">
    <div class="brand">
      <div class="brand-mark">◆</div>
      <div>
        <div class="brand-name">Infraestructura Server</div>
        <div class="brand-sub">Asistente de instalación</div>
      </div>
    </div>
    <nav class="nav" id="sideNav"></nav>
    <div class="side-foot">
      No se realizará ningún cambio en el sistema hasta que confirmes el
      resumen final. Las credenciales quedan en
      <b>credentials/installation_credentials.yml</b>.
    </div>
  </aside>

  <main class="main">
    <div class="topbar">
      <div class="kicker" id="tbKicker"></div>
      <h1 id="tbTitle"></h1>
      <p id="tbDesc"></p>
    </div>

    <!-- Paso 1: precheck + plan -->
    <section id="view-precheck">
      <div class="card">
        <div id="precheckResults" class="muted">Ejecutando precheck…</div>
      </div>
      <div class="card hidden" id="planBox">
        <div class="kicker">Plan de ejecución</div>
        <ul class="plan-list" id="planList"></ul>
        <button class="btn" id="btnConfirmPlan">Confirmo el plan — continuar</button>
        <button class="btn ghost" onclick="runPrecheck()">Repetir precheck</button>
      </div>
    </section>

    <!-- Paso 2: componentes -->
    <section id="view-select" class="hidden">
      <div class="card">
        <div class="kicker">Incluidos siempre</div>
        <div class="chips">
          <span class="chip"><img src="/assets/platforms/netbox.svg?token=__TOKEN__" alt="">NetBox</span>
          <span class="chip"><img src="/assets/platforms/powerdns.svg?token=__TOKEN__" alt="">PowerDNS + Poweradmin</span>
          <span class="chip"><img src="/assets/platforms/graylog.svg?token=__TOKEN__" alt="">Graylog</span>
          <span class="chip"><img src="/assets/platforms/grafana.svg?token=__TOKEN__" alt="">Grafana</span>
          <span class="chip"><img src="/assets/platforms/authelia.svg?token=__TOKEN__" alt="">Authelia</span>
          <span class="chip">◈ TACACS+</span>
          <span class="chip"><img src="/assets/platforms/vaultwarden.svg?token=__TOKEN__" alt="">Vaultwarden</span>
        </div>
        <label style="margin-top:26px">Monitoreo — selecciona varias o ninguna</label>
        <div class="tiles" id="monTiles"></div>
        <label style="margin-top:26px">Servicios adicionales</label>
        <div class="tiles">
          <div class="tile" id="tileWg" onclick="toggleWg()">
            <div class="tile-icon"><img src="/assets/platforms/wireguard.svg?token=__TOKEN__" alt="WireGuard"></div>
            <div class="tt">WireGuard VPN</div>
            <div class="td">Acceso remoto cifrado a la red del laboratorio</div>
            <div class="mark">✓</div>
          </div>
        </div>
        <div id="databaseCredentials" class="grid2 hidden">
          <div id="mysqlCredentialBox" class="hidden"><label>Contraseña administrativa MariaDB/MySQL</label>
            <input type="password" id="mysqlRootPassword" autocomplete="off" placeholder="root de la instancia existente"></div>
          <div id="postgresCredentialBox" class="hidden"><label>Contraseña administrativa PostgreSQL</label>
            <input type="password" id="postgresAdminPassword" autocomplete="off" placeholder="usuario postgres existente"></div>
        </div>
        <div id="forceConfirmationBox" class="hidden">
          <label>Confirmación destructiva</label>
          <input type="text" id="forceConfirmation" autocomplete="off" placeholder="Escribe FORCE">
          <div class="errors">Se borrarán bases de datos, datos, configuraciones y dependencias administradas.</div>
        </div>
        <label style="margin-top:26px">Servidor web / reverse proxy</label>
        <div class="tiles" id="webTiles"></div>
        <button class="btn" onclick="goto('network')">Continuar</button>
      </div>
    </section>

    <!-- Paso 3: red y dominio -->
    <section id="view-network" class="hidden">
      <div class="card">
        <div class="grid2">
          <div>
            <label>Dominio DNS a crear</label>
            <input type="text" id="domain" value="lab.local" oninput="S.domain=this.value">
          </div>
          <div>
            <label>IP del servidor web / reverse proxy</label>
            <input type="text" id="rpip" placeholder="Detectando IP accesible…" oninput="S.rpip=this.value">
            <div class="ip-detect" id="ipDetect"><span class="detect-label">Buscando interfaces de red…</span></div>
          </div>
        </div>
        <label>Instalaciones existentes</label>
        <div class="tiles">
          <div class="tile sel" id="tilePreserve" onclick="togglePreserveExisting()">
            <div class="tile-icon"><svg viewBox="0 0 24 24"><path d="M12 3 20 7v5c0 5-3.4 8-8 9-4.6-1-8-4-8-9V7l8-4Z"/><path d="m9 12 2 2 4-4"/></svg></div>
            <div class="tt">Conservar información existente</div>
            <div class="td">Mantiene credenciales, respalda bases de datos y copia configuraciones antes de aplicar cambios.</div>
            <div class="mark">✓</div>
          </div>
        </div>
        <div id="sudoBox" class="hidden">
          <label>Contraseña de sudo</label>
          <input type="password" id="becomePassword" autocomplete="off"
                 oninput="S.becomePassword=this.value">
          <div class="muted" style="margin-top:8px">Se valida antes del resumen; solo se usa
            localmente para ejecutar los playbooks y no se guarda en disco.</div>
        </div>
        <div class="note" id="rootNote"><span>🛡</span><span>El instalador se está ejecutando con
          privilegios de root: no se requiere contraseña adicional para los playbooks.</span></div>
        <button class="btn" onclick="startPlatforms()">Configurar plataformas</button>
        <button class="btn ghost" onclick="goto('select')">Volver</button>
      </div>
    </section>

    <!-- Paso 4: una pantalla por plataforma -->
    <section id="view-platforms" class="hidden">
      <div class="card" id="platCard"></div>
    </section>

    <!-- Paso 5: Active Directory -->
    <section id="view-ad" class="hidden">
      <div class="card">
        <div class="tiles">
          <div class="tile" id="tileAd" onclick="toggleAd()">
            <div class="tile-icon"><svg viewBox="0 0 24 24"><path d="M12 3 20 7v5c0 5-3.4 8-8 9-4.6-1-8-4-8-9V7l8-4Z"/><path d="m9 12 2 2 4-4"/></svg></div>
            <div class="tt">Active Directory</div>
            <div class="td">Authelia y TACACS+ autentican contra AD (LDAP/LDAPS)</div>
            <div class="mark">✓</div>
          </div>
        </div>
        <div id="adForm" class="hidden">
          <div class="grid2">
            <div><label>URL LDAP/LDAPS del controlador</label>
              <input type="text" id="ad_url" value="ldaps://dc01.midominio.local"></div>
            <div><label>Base DN</label>
              <input type="text" id="ad_base_dn" value="DC=midominio,DC=local"></div>
            <div><label>Bind DN de la cuenta de servicio</label>
              <input type="text" id="ad_bind_user" value="CN=svc-sso,CN=Users,DC=midominio,DC=local"></div>
            <div><label>Contraseña de la cuenta Bind</label>
              <input type="password" id="ad_bind_password" placeholder="vacío = generar segura"></div>
            <div><label>Grupo AD administradores TACACS+</label>
              <input type="text" id="ad_admin_group" value="tacacs-admins"></div>
            <div><label>Grupo AD operadores TACACS+</label>
              <input type="text" id="ad_ro_group" value="tacacs-operadores"></div>
          </div>
          <div class="tiles" style="margin-top:16px">
            <div class="tile" id="tileTls" onclick="this.classList.toggle('sel')">
              <div class="tt">Omitir validación TLS</div>
              <div class="td">Solo si el controlador usa certificado autofirmado</div>
              <div class="mark">✓</div>
            </div>
          </div>
        </div>
        <button class="btn" onclick="submitSummary()">Ver resumen de la configuración</button>
        <button class="btn ghost" onclick="goto('platforms')">Volver</button>
        <div class="errors" id="formErrors"></div>
      </div>
    </section>

    <!-- Paso 6: resumen -->
    <section id="view-summary" class="hidden">
      <div class="card">
        <div class="sum-hero">
          <div class="orb" id="summaryHeroIcon"></div>
          <div><strong>Configuración lista para desplegar</strong>
            <span>Servicios, red y acceso validados antes de realizar cambios.</span></div>
          <div class="ready">Validado</div>
        </div>
        <div class="sum-grid" id="sumGrid"></div>
        <div class="note" style="margin-top:20px"><span>⚠</span><span>Al confirmar se escribirán
          <b>config.yml</b> y las credenciales, y comenzará la instalación de todos los
          servicios seleccionados.</span></div>
        <div class="note hidden" id="credentialsOverwriteWarning" style="border-color:rgba(255,198,92,.35);background:rgba(255,198,92,.07)">
          <span>⚠</span><span><b>Ya existe un archivo de credenciales.</b> Si esta ejecución inicia
          una instalación nueva, <b>installation_credentials.yml será sobrescrito</b> y se perderán
          las contraseñas generadas anteriormente. Una reanudación compatible conserva el archivo.</span>
        </div>
        <button class="btn danger-ok" id="btnInstall">La información es correcta — instalar ahora</button>
        <button class="btn ghost" onclick="goto('ad')">Volver y corregir</button>
      </div>
    </section>

    <!-- Paso 7: progreso -->
    <section id="view-progress" class="hidden">
      <div class="card">
        <div class="prog-top">
          <span class="pct-big" id="pctBig">0%</span>
          <span class="phase-tag" id="phaseTag">preparando…</span>
        </div>
        <div class="bar"><div id="barFill"></div></div>
        <div class="tasks" id="taskList"></div>
        <div class="errors" id="installError"></div>
        <div class="ok hidden" id="installDone" style="margin-bottom:16px">
          ✔ Instalación terminada. Credenciales en <b>credentials/installation_credentials.yml</b>.
        </div>
        <div class="term">
          <div class="term-bar"><i></i><i></i><i></i><span>registro de instalación — en vivo</span></div>
          <pre id="log"></pre>
        </div>
      </div>
    </section>
  </main>
</div>

<div class="modal-layer hidden" id="appModal" role="dialog" aria-modal="true"
     aria-labelledby="appModalTitle" aria-describedby="appModalMessage">
  <div class="modal-box">
    <div class="modal-head">
      <div class="modal-symbol">!</div>
      <div class="modal-title" id="appModalTitle">No se pudo completar la acción</div>
    </div>
    <div class="modal-message" id="appModalMessage"></div>
    <div class="modal-actions">
      <button type="button" class="btn" id="appModalClose">Entendido</button>
    </div>
  </div>
</div>

<script>
const TOKEN = "__TOKEN__";
const ICONS = {
  check:`<svg viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>`,
  server:`<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="6" rx="2"/><rect x="3" y="14" width="18" height="6" rx="2"/><path d="M7 7h.01M7 17h.01"/></svg>`,
  network:`<svg viewBox="0 0 24 24"><rect x="9" y="3" width="6" height="5" rx="1"/><rect x="3" y="16" width="6" height="5" rx="1"/><rect x="15" y="16" width="6" height="5" rx="1"/><path d="M12 8v4m-6 4v-2h12v2"/></svg>`,
  shield:`<svg viewBox="0 0 24 24"><path d="M12 3 20 7v5c0 5-3.4 8-8 9-4.6-1-8-4-8-9V7l8-4Z"/><path d="m9 12 2 2 4-4"/></svg>`,
  monitor:`<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8m-4-4v4m-6-9 3-3 3 2 4-4 2 2"/></svg>`,
  vpn:`<svg viewBox="0 0 24 24"><circle cx="8" cy="15" r="4"/><path d="m11 12 8-8m-3 3 2 2m-5 1 2 2"/></svg>`,
  globe:`<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/></svg>`,
  key:`<svg viewBox="0 0 24 24"><circle cx="8" cy="15" r="4"/><path d="m11 12 8-8m-3 3 2 2m-5 1 2 2"/></svg>`,
};
function icon(name){ return ICONS[name] || ICONS.server; }
const LOGO_FILES = {
  netbox:"netbox.svg", poweradmin:"powerdns.svg", powerdns:"powerdns.svg",
  graylog:"graylog.svg", grafana:"grafana.svg", authelia:"authelia.svg",
  vaultwarden:"vaultwarden.svg", zabbix:"zabbix.svg", pandora:"pandorafms.png",
  cacti:"cacti.svg", nginx:"nginx.svg", apache:"apache.svg", wireguard:"wireguard.svg",
};
function logoUrl(id){ return `/assets/platforms/${LOGO_FILES[id]}?token=${encodeURIComponent(TOKEN)}`; }
function logoImg(id, alt=""){
  return LOGO_FILES[id] ? `<img src="${logoUrl(id)}" alt="${esc(alt)}">` : "";
}
function serviceLogoId(name){
  return ({NetBox:"netbox",PowerDNS:"powerdns",Graylog:"graylog",Grafana:"grafana",
           Authelia:"authelia",Vaultwarden:"vaultwarden"})[name] || "";
}

const STEPS = [
  ["precheck",  "Precheck",         "Sistema y plan de ejecución"],
  ["select",    "Componentes",      "Monitoreo, VPN y servidor web"],
  ["network",   "Red y dominio",    "DNS global y reverse proxy"],
  ["platforms", "Plataformas",      "Datos por servicio"],
  ["ad",        "Active Directory", "Autenticación corporativa"],
  ["summary",   "Resumen",          "Confirmación final"],
  ["progress",  "Instalación",      "Progreso en vivo"],
];
const TITLES = {
  precheck:  ["Paso 1", "Precheck del sistema", "Comprobaciones previas y plan de ejecución. Nada se modifica todavía."],
  select:    ["Paso 2", "Selección de componentes", "Elige el monitoreo, los extras y el servidor web frontal."],
  network:   ["Paso 3", "Red y dominio DNS", "Dominio local que servirá PowerDNS y destino de los virtual hosts."],
  platforms: ["Paso 4", "Configuración por plataforma", "Cada servicio con su nombre DNS y sus credenciales, uno por pantalla."],
  ad:        ["Paso 5", "Active Directory", "Opcional: autenticación de Authelia y TACACS+ contra tu dominio."],
  summary:   ["Paso 6", "Resumen de la configuración", "Revisa todos los datos. Nada se escribe hasta que confirmes."],
  progress:  ["Paso 7", "Instalación en curso", "config.yml, credenciales, dependencias y playbooks de Ansible."],
};

const MON = [
  ["zabbix",  "Zabbix",      "Server 7.0 LTS + Agent 2 (MariaDB)"],
  ["pandora", "Pandora Open", "Código abierto + agente local (MariaDB)"],
  ["cacti",   "Cacti",       "1.2.x con SNMP y poller PHP (MariaDB)"],
];
const WEB = [
  ["nginx",  "Nginx",          "Reverse proxy recomendado"],
  ["apache", "Apache2 / httpd", "Alternativa clásica"],
];

// Definición de plataformas: cada una es una pantalla propia.
const PLATFORMS_BASE = [
  {id:"netbox", name:"NetBox", mono:"NB", color:"#4cc2ff",
   desc:"Gestión de infraestructura — DCIM / IPAM", dns:true,
   fields:[["netbox_admin_user","Usuario administrador","admin","text"],
           ["netbox_admin_password","Contraseña del administrador","","password"]]},
  {id:"poweradmin", name:"PowerDNS + Poweradmin", mono:"DN", color:"#a78bfa",
   desc:"Servidor DNS autoritativo local y su consola web", dns:true,
   fields:[["poweradmin_admin_user","Usuario administrador de Poweradmin","admin","text"],
           ["poweradmin_admin_password","Contraseña de Poweradmin","","password"]]},
  {id:"graylog", name:"Graylog", mono:"GL", color:"#f472b6",
   desc:"Centralización de logs — MongoDB + OpenSearch", dns:true,
   fields:[["graylog_root_password","Contraseña root de Graylog","","password"],
           ["opensearch_admin_password","Contraseña administrativa de OpenSearch","","password"]]},
  {id:"grafana", name:"Grafana", mono:"GF", color:"#fb923c",
   desc:"Visualización de métricas y dashboards", dns:true,
   fields:[["grafana_admin_password","Contraseña del administrador","","password"]]},
  {id:"authelia", name:"Authelia", mono:"AU", color:"#3ddba4",
   desc:"Portal SSO y autenticación centralizada", dns:true,
   fields:[["authelia_admin_user","Usuario administrador","admin","text"],
           ["authelia_admin_password","Contraseña del administrador","","password"]]},
  {id:"vaultwarden", name:"Vaultwarden", mono:"VW", color:"#60a5fa",
   desc:"Gestor de contraseñas compatible con Bitwarden", dns:true, fields:[],
   note:"El token de administración y el secreto OIDC se generan automáticamente y quedan en el archivo de credenciales."},
  {id:"tacacs", name:"TACACS+", mono:"TC", color:"#ffc65c",
   desc:"AAA para equipos de red (sin virtual host web)", dns:false,
   fields:[["tacacs_admin_user","Usuario administrador","admin","text"],
           ["tacacs_admin_password","Contraseña administrativa","","password"],
           ["tacacs_readonly_user","Usuario operador","operador","text"],
           ["tacacs_readonly_password","Contraseña del operador","","password"],
           ["tacacs_enable_password","Contraseña enable","","password"]]},
];
const PLATFORMS_MON = {
  zabbix:  {id:"zabbix", name:"Zabbix", mono:"ZX", color:"#ff7b8f",
            desc:"Monitoreo — Zabbix Server 7.0 LTS", dns:true,
            fields:[["zabbix_admin_password","Contraseña del usuario Admin","","password"]]},
  pandora: {id:"pandora", name:"Pandora Open", mono:"PO", color:"#22d3ee",
            desc:"Monitoreo — Pandora Open", dns:true,
            fields:[["pandora_admin_password","Contraseña del administrador","","password"]]},
  cacti:   {id:"cacti", name:"Cacti", mono:"CA", color:"#a3e635",
            desc:"Monitoreo — Cacti 1.2.x (SNMP + poller PHP)", dns:true,
            fields:[["cacti_admin_password","Contraseña del administrador","","password"]]},
};

// ---------------- estado del asistente ----------------
const S = {
  view: "precheck", isRoot: false,
  monitoring: new Set(), wireguard: false, webServer: "nginx",
  domain: "lab.local", rpip: "", becomePassword: "", addresses: {}, existingCredentials: false,
  preserveExisting: true,
  runningDatabases: {},
  hostnames: {}, creds: {}, platIndex: 0, confirmToken: null,
};
let logOffset = 0, pollTimer = null;
let modalPreviousFocus = null;
let draftLoaded = false, draftTimer = null;

function esc(s){const d=document.createElement("div");d.textContent=s??"";return d.innerHTML;}
function api(path, opts = {}) {
  opts.headers = Object.assign({"X-Auth-Token": TOKEN, "Content-Type": "application/json"},
                               opts.headers || {});
  return fetch(path, opts).then(async r => {
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw data;
    return data;
  });
}

function scheduleDraftSave(){
  if (!draftLoaded) return;
  clearTimeout(draftTimer);
  draftTimer = setTimeout(saveDraft, 350);
}
async function saveDraft(){
  if (!draftLoaded) return;
  const draft = collectForm();
  draft.become_password = "";
  try { await api("/api/draft", {method:"POST", body:JSON.stringify(draft)}); }
  catch (_) { /* el formulario sigue usable; se reintentará en el próximo cambio */ }
}
async function restoreDraft(){
  try {
    const response = await api("/api/draft");
    const d = response.draft || {};
    if (Object.keys(d).length) {
      S.monitoring = new Set(d.monitoring_systems || []);
      S.wireguard = Boolean(d.enable_wireguard);
      S.preserveExisting = d.preserve_existing !== false;
      S.webServer = d.web_server || "nginx";
      S.domain = d.service_domain || "lab.local";
      S.rpip = d.reverse_proxy_ip || S.rpip;
      S.hostnames = d.service_hostnames || {};
      S.creds = d.credentials || {};
      document.getElementById("domain").value = S.domain;
      document.getElementById("rpip").value = S.rpip;
      document.getElementById("tilePreserve").classList.toggle("sel", S.preserveExisting);
      document.getElementById("forceConfirmationBox").classList.toggle("hidden", S.preserveExisting);
      document.getElementById("databaseCredentials").classList.toggle(
        "hidden", !S.preserveExisting || (!S.runningDatabases.mysql && !S.runningDatabases.postgresql));
      const ad = d.active_directory || {};
      document.getElementById("tileAd").classList.toggle("sel", Boolean(ad.ad_enabled));
      document.getElementById("adForm").classList.toggle("hidden", !ad.ad_enabled);
      document.getElementById("tileTls").classList.toggle("sel", Boolean(ad.ad_tls_skip_verify));
      const values = {
        ad_url:ad.ad_url, ad_base_dn:ad.ad_base_dn, ad_bind_user:ad.ad_bind_user,
        ad_bind_password:ad.ad_bind_password, ad_admin_group:ad.ad_tacacs_admin_group,
        ad_ro_group:ad.ad_tacacs_readonly_group,
      };
      document.getElementById("mysqlRootPassword").value = d.mysql_root_password || "";
      document.getElementById("postgresAdminPassword").value = d.postgres_admin_password || "";
      document.getElementById("forceConfirmation").value = "";
      Object.entries(values).forEach(([id,value]) => {
        if (value !== undefined && value !== null) document.getElementById(id).value = value;
      });
    }
  } catch (_) { /* primer uso o borrador inexistente */ }
  draftLoaded = true;
}
document.addEventListener("input", scheduleDraftSave);
document.addEventListener("click", event => {
  if (event.target.closest && event.target.closest(".tile")) scheduleDraftSave();
});

function showModal(message, title="No se pudo completar la acción") {
  modalPreviousFocus = document.activeElement;
  document.getElementById("appModalTitle").textContent = title;
  document.getElementById("appModalMessage").textContent = message || "Ocurrió un error inesperado.";
  document.getElementById("appModal").classList.remove("hidden");
  document.getElementById("appModalClose").focus();
}
function closeModal() {
  document.getElementById("appModal").classList.add("hidden");
  if (modalPreviousFocus && modalPreviousFocus.focus) modalPreviousFocus.focus();
}
document.getElementById("appModalClose").onclick = closeModal;
document.getElementById("appModal").addEventListener("click", event => {
  if (event.target.id === "appModal") closeModal();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && !document.getElementById("appModal").classList.contains("hidden")) closeModal();
});

function platforms() {
  return [...PLATFORMS_BASE, ...[...S.monitoring].map(m => PLATFORMS_MON[m])];
}

function goto(view) {
  S.view = view;
  STEPS.forEach(([id]) =>
    document.getElementById("view-" + id).classList.toggle("hidden", id !== view));
  const idx = STEPS.findIndex(([id]) => id === view);
  document.getElementById("sideNav").innerHTML = STEPS.map(([id, t, d], i) => `
    <div class="nav-item ${i === idx ? "active" : ""} ${i < idx ? "done" : ""}">
      <span class="n">${i < idx ? "✓" : i + 1}</span>
      <span><span class="t">${t}</span><br><span class="d">${d}</span></span>
    </div>`).join("");
  const [k, t, d] = TITLES[view];
  document.getElementById("tbKicker").textContent = k;
  document.getElementById("tbTitle").textContent = t;
  document.getElementById("tbDesc").textContent = d;
  if (view === "select") renderSelect();
  if (view === "platforms") renderPlatform();
}

// ---------------- paso 1: precheck ----------------
async function runPrecheck() {
  const box = document.getElementById("precheckResults");
  box.textContent = "Ejecutando precheck…";
  try {
    const r = await api("/api/precheck", {method: "POST", body: "{}"});
    S.isRoot = r.is_root;
    S.existingCredentials = Boolean(r.credentials_exist);
    S.runningDatabases = r.running_databases || {};
    document.getElementById("databaseCredentials").classList.toggle("hidden", !S.runningDatabases.mysql && !S.runningDatabases.postgresql);
    document.getElementById("mysqlCredentialBox").classList.toggle("hidden", !S.runningDatabases.mysql);
    document.getElementById("postgresCredentialBox").classList.toggle("hidden", !S.runningDatabases.postgresql);
    document.getElementById("credentialsOverwriteWarning").classList.toggle("hidden", !S.existingCredentials);
    S.addresses = r.server_addresses || {};
    if (!S.rpip && S.addresses.preferred) {
      S.rpip = S.addresses.preferred;
      document.getElementById("rpip").value = S.rpip;
    }
    renderDetectedIps();
    box.innerHTML = `<div class="checks">` + r.checks.map(c => `
      <div class="check-row ${c.ok ? "good" : "fail"}">
        <span class="ic">${c.ok ? "✓" : "✕"}</span>
        <span>${esc(c.label)}</span>
        <span class="cd">${esc(c.detail)}</span>
      </div>`).join("") + `</div>` +
      (r.fatal.length
        ? `<div class="errors">El precheck encontró bloqueos: ${esc(r.fatal.join(", "))}</div>`
        : (r.missing_commands.length
            ? `<div class="warn" style="margin-top:14px;font-size:.85rem">⚠ Se instalarán comandos faltantes: ${esc(r.missing_commands.join(", "))}</div>`
            : `<div class="ok" style="margin-top:14px;font-size:.85rem">✔ Las dependencias principales ya están disponibles.</div>`));
    document.getElementById("planList").innerHTML =
      r.plan.map(p => `<li>${esc(p)}</li>`).join("");
    document.getElementById("planBox").classList.remove("hidden");
    document.getElementById("btnConfirmPlan").disabled = r.fatal.length > 0;
    document.getElementById("sudoBox").classList.toggle("hidden", r.is_root);
    document.getElementById("rootNote").classList.toggle("hidden", !r.is_root);
    if (!draftLoaded) await restoreDraft();
  } catch (e) {
    box.innerHTML = `<span class="bad">${esc(e.error || "Error en el precheck")}</span>`;
  }
}
document.getElementById("btnConfirmPlan").onclick = async () => {
  try { await api("/api/plan/confirm", {method: "POST", body: "{}"}); goto("select"); }
  catch (e) { showModal(e.error || "No se pudo confirmar el plan"); }
};

// ---------------- paso 2: componentes ----------------
function renderSelect() {
  document.getElementById("monTiles").innerHTML = MON.map(([id, t, d]) => `
    <div class="tile ${S.monitoring.has(id) ? "sel" : ""}" onclick="toggleMon('${id}')">
      <div class="tile-icon">${logoImg(id, t)}</div>
      <div class="tt">${t}</div><div class="td">${d}</div><div class="mark">✓</div>
    </div>`).join("");
  document.getElementById("webTiles").innerHTML = WEB.map(([id, t, d]) => `
    <div class="tile ${S.webServer === id ? "sel" : ""}" onclick="setWeb('${id}')">
      <div class="tile-icon">${logoImg(id, t)}</div>
      <div class="tt">${t}</div><div class="td">${d}</div><div class="mark">✓</div>
    </div>`).join("");
  document.getElementById("tileWg").classList.toggle("sel", S.wireguard);
}
function setDetectedIp(address){
  S.rpip = address;
  document.getElementById("rpip").value = address;
  scheduleDraftSave();
}
function renderDetectedIps(){
  const a = S.addresses || {};
  const choices = [];
  if (a.public) choices.push(`<button type="button" class="ip-choice" title="Detectada como salida a Internet; no confirma NAT ni acceso entrante" onclick="setDetectedIp('${esc(a.public)}')">◎ Pública observada · ${esc(a.public)} · no verificada</button>`);
  if (a.local) choices.push(`<button type="button" class="ip-choice" onclick="setDetectedIp('${esc(a.local)}')">⌂ Local · ${esc(a.local)}</button>`);
  document.getElementById("ipDetect").innerHTML = choices.length
    ? `<span class="detect-label">IP detectada:</span>${choices.join("")}`
    : `<span class="detect-label warn">No se detectó una IP accesible; escríbela manualmente.</span>`;
}
function toggleMon(id){ S.monitoring.has(id) ? S.monitoring.delete(id) : S.monitoring.add(id); renderSelect(); scheduleDraftSave(); }
function setWeb(id){ S.webServer = id; renderSelect(); scheduleDraftSave(); }
function toggleWg(){ S.wireguard = !S.wireguard; renderSelect(); scheduleDraftSave(); }
function toggleAd(){
  const on = document.getElementById("tileAd").classList.toggle("sel");
  document.getElementById("adForm").classList.toggle("hidden", !on);
  scheduleDraftSave();
}
function togglePreserveExisting(){
  S.preserveExisting = !S.preserveExisting;
  document.getElementById("tilePreserve").classList.toggle("sel", S.preserveExisting);
  document.getElementById("databaseCredentials").classList.toggle(
    "hidden", !S.preserveExisting || (!S.runningDatabases.mysql && !S.runningDatabases.postgresql));
  document.getElementById("forceConfirmationBox").classList.toggle("hidden", S.preserveExisting);
  if (!S.preserveExisting) showModal(
    "FORCE eliminará las bases de datos, datos y configuraciones administradas antes de reinstalar. Esta acción es irreversible si no existe un respaldo externo.",
    "Reinstalación destructiva activada"
  );
  scheduleDraftSave();
}

// ---------------- paso 4: una pantalla por plataforma ----------------
function startPlatforms(){ S.platIndex = 0; goto("platforms"); }

function renderPlatform() {
  const list = platforms();
  if (S.platIndex >= list.length) S.platIndex = list.length - 1;
  const p = list[S.platIndex];
  if (S.hostnames[p.id] === undefined) S.hostnames[p.id] = p.id;
  p.fields.forEach(([key,, def]) => { if (S.creds[key] === undefined) S.creds[key] = def; });

  const dots = list.map((_, i) => `<span class="${i <= S.platIndex ? "on" : ""}"></span>`).join("");
  const dnsBlock = p.dns ? `
    <label>Nombre DNS del servicio</label>
    <div class="fqdn-wrap">
      <input type="text" value="${esc(S.hostnames[p.id])}"
             oninput="S.hostnames['${p.id}']=this.value">
      <span class="fqdn-suffix">.${esc(S.domain || "lab.local")}</span>
    </div>` : "";
  const fieldsBlock = p.fields.length ? `<div class="grid2">` + p.fields.map(([key, label,, type]) => `
    <div><label>${esc(label)}</label>
      <input type="${type}" value="${esc(S.creds[key])}" autocomplete="off"
             placeholder="${type === "password" ? "vacío = generar segura" : ""}"
             oninput="S.creds['${key}']=this.value"></div>`).join("") + `</div>` : "";
  const noteBlock = p.note ? `<div class="note"><span>ℹ</span><span>${esc(p.note)}</span></div>` : "";

  document.getElementById("platCard").innerHTML = `
    <div class="plat-head">
      <div class="plat-badge" style="background:${p.color}1f;color:${p.color};
           box-shadow:0 0 0 1px ${p.color}55">${logoImg(p.id, p.name) || p.mono}</div>
      <div><div class="plat-name">${esc(p.name)}</div>
           <div class="plat-desc">${esc(p.desc)}</div></div>
      <div class="plat-count">${S.platIndex + 1} de ${list.length}</div>
    </div>
    <div class="plat-dots">${dots}</div>
    ${dnsBlock}${fieldsBlock}${noteBlock}
    <div>
      <button class="btn" onclick="nextPlatform()">${S.platIndex === list.length - 1
        ? "Continuar a Active Directory" : "Siguiente plataforma"}</button>
      <button class="btn ghost" onclick="prevPlatform()">${S.platIndex === 0
        ? "Volver a red y dominio" : "Anterior"}</button>
    </div>`;
}
function nextPlatform(){
  if (S.platIndex < platforms().length - 1) { S.platIndex++; renderPlatform(); }
  else goto("ad");
}
function prevPlatform(){
  if (S.platIndex > 0) { S.platIndex--; renderPlatform(); }
  else goto("network");
}

// ---------------- paso 6: resumen ----------------
function collectForm() {
  const hostnames = {};
  platforms().filter(p => p.dns).forEach(p => hostnames[p.id] = S.hostnames[p.id] || p.id);
  const adOn = document.getElementById("tileAd").classList.contains("sel");
  return {
    monitoring_systems: [...S.monitoring],
    enable_wireguard: S.wireguard,
    preserve_existing: S.preserveExisting,
    force_reinstall: !S.preserveExisting,
    force_confirmation: document.getElementById("forceConfirmation").value,
    mysql_root_password: document.getElementById("mysqlRootPassword").value,
    postgres_admin_password: document.getElementById("postgresAdminPassword").value,
    web_server: S.webServer,
    service_domain: S.domain,
    reverse_proxy_ip: S.rpip,
    service_hostnames: hostnames,
    active_directory: {
      ad_enabled: adOn,
      ad_url: document.getElementById("ad_url").value,
      ad_base_dn: document.getElementById("ad_base_dn").value,
      ad_bind_user: document.getElementById("ad_bind_user").value,
      ad_bind_password: document.getElementById("ad_bind_password").value,
      ad_tls_skip_verify: document.getElementById("tileTls").classList.contains("sel"),
      ad_tacacs_admin_group: document.getElementById("ad_admin_group").value,
      ad_tacacs_readonly_group: document.getElementById("ad_ro_group").value,
    },
    credentials: S.creds,
    become_password: S.becomePassword,
  };
}

async function submitSummary() {
  const errBox = document.getElementById("formErrors");
  errBox.textContent = "Validando…";
  try {
    await saveDraft();
    const r = await api("/api/summary", {method: "POST", body: JSON.stringify(collectForm())});
    errBox.textContent = "";
    S.confirmToken = r.confirm_token;
    const s = r.summary;
    document.getElementById("summaryHeroIcon").innerHTML = icon("check");
    document.getElementById("sumGrid").innerHTML = `
      <div class="sum-box">
        <div class="sum-title"><div class="summary-icon">${icon("server")}</div><h3>Arquitectura</h3></div>
        <div class="service-pills">${s.mandatory.map(x => `<span class="service-pill">${logoImg(serviceLogoId(x), x)}${esc(x)}</span>`).join("")}</div>
        <ul style="margin-top:12px">
          <li class="sum-row"><span>Monitoreo</span><b>${esc(s.monitoring)}</b></li>
          <li class="sum-row"><span>WireGuard</span><b>${esc(s.wireguard)}</b></li>
          <li class="sum-row"><span>Información existente</span><b>${s.preserve_existing ? "Conservar, validar y respaldar" : "FORCE: borrar y reinstalar"}</b></li>
          <li class="sum-row"><span>Servidor web</span><b>${esc(s.web_server)}</b></li>
        </ul>
      </div>
      <div class="sum-box">
        <div class="sum-title"><div class="summary-icon">${icon("shield")}</div><h3>Acceso y seguridad</h3></div>
        <ul>
          <li class="sum-row"><span>Active Directory</span><b>${s.ad_enabled ? "Habilitado" : "Deshabilitado"}</b></li>
          <li class="sum-row"><span>Secretos protegidos</span><b>${s.credentials_count}</b></li>
          ${s.ad_details.map(x => `<li>${esc(x)}</li>`).join("")}
        </ul>
      </div>
      <div class="sum-box" style="grid-column:1/-1">
        <div class="sum-title"><div class="summary-icon">${icon("network")}</div>
          <h3>Red y DNS · ${esc(s.service_domain)}</h3></div>
        <ul style="margin-bottom:13px">
          <li class="sum-row"><span>Reverse proxy</span><b class="mono">${esc(s.reverse_proxy_ip)}</b></li>
          <li class="sum-row"><span>Registros preparados</span><b>${s.dns_records.length}</b></li>
        </ul>
        <div class="dns-list">${s.dns_records.map(x => `
          <div class="dns-item" title="${esc(x.service)}">
            <span class="dns-dot"></span><span class="dns-name">${esc(x.fqdn)}</span>
            <span class="dns-ip">${esc(x.address)}</span>
          </div>`).join("")}</div>
      </div>`;
    goto("summary");
  } catch (e) {
    errBox.textContent = (e.errors || [e.error || "Error validando el formulario"]).join("\n");
  }
}

// ---------------- paso 7: instalación ----------------
document.getElementById("btnInstall").onclick = async () => {
  const btn = document.getElementById("btnInstall");
  btn.disabled = true;
  try {
    await api("/api/install", {method: "POST", body: JSON.stringify({confirm_token: S.confirmToken})});
    goto("progress");
    poll();
    pollTimer = setInterval(poll, 1500);
  } catch (e) { showModal(e.error || "No se pudo iniciar la instalación"); btn.disabled = false; }
};

const STEP_LABEL = {pending: "en cola", running: "ejecutando", ok: "completado", error: "falló"};
async function poll() {
  try {
    const r = await api(`/api/progress?offset=${logOffset}`);
    logOffset = r.next_offset;
    document.getElementById("barFill").style.width = r.percent + "%";
    document.getElementById("pctBig").textContent = r.percent + "%";
    document.getElementById("phaseTag").textContent =
      r.phase === "installing" ? "instalando" : r.phase === "done" ? "completado"
      : r.phase === "error" ? "detenido por error" : r.phase;
    document.getElementById("taskList").innerHTML = r.steps.map(s => `
      <div class="task"><span class="dot ${s.status}"></span>${esc(s.label)}
        <span class="st">${STEP_LABEL[s.status] || s.status}</span></div>`).join("");
    if (r.log.length) {
      const pre = document.getElementById("log");
      pre.textContent += r.log.join("\n") + "\n";
      pre.scrollTop = pre.scrollHeight;
    }
    if (r.phase === "done" || r.phase === "error") {
      clearInterval(pollTimer);
      document.getElementById("installDone").classList.toggle("hidden", r.phase !== "done");
      document.getElementById("installError").textContent = r.error || "";
    }
  } catch (e) { /* reintenta en el siguiente ciclo */ }
}

async function bootstrap() {
  try {
    const progress = await api("/api/progress?offset=0");
    if (["installing", "error", "done"].includes(progress.phase)) {
      goto("progress");
      await poll();
      if (progress.phase === "installing") pollTimer = setInterval(poll, 1500);
      return;
    }
  } catch (_) { /* el precheck mostrará cualquier error de conexión */ }
  goto("precheck");
  runPrecheck();
}
bootstrap();
</script>
</body>
</html>
"""


def resume_web_installation_if_possible():
    """Reanuda sin formulario cuando hay checkpoint y borrador validados."""
    checkpoint = cli_install.load_installation_state()
    if (not checkpoint
            or checkpoint.get("status") in ("complete", "complete_with_errors")):
        return False
    draft = load_form_draft()
    if not draft or not CREDENTIALS_PATH.is_file():
        return False
    precheck_result = run_precheck()
    if precheck_result.get("fatal"):
        return False
    pending, errors = validate_form(draft, precheck_result)
    if errors or not pending:
        return False
    expected_services = cli_install.installation_services(
        pending["monitoring_systems"], pending.get("preserve_existing", True))
    if checkpoint.get("services") != expected_services:
        return False
    with LOCK:
        STATE["precheck"] = precheck_result
        STATE["pending"] = pending
        STATE["phase"] = "reviewing"
    threading.Thread(target=install_worker, daemon=True).start()
    return True


def main():
    parser = argparse.ArgumentParser(description="Instalador web de infraestructura")
    parser.add_argument("--host", default="0.0.0.0",
                        help="Dirección de escucha (default: 0.0.0.0, todas las interfaces)")
    parser.add_argument("--port", type=int, default=8765,
                        help="Puerto de escucha (default: 8765)")
    args = parser.parse_args()

    if os.geteuid() != 0:
        print("Se requieren privilegios de root para abrir el puerto y levantar el servicio.")
        print("Solicitando sudo...\n", flush=True)
        try:
            os.execvp("sudo", ["sudo", "--", sys.executable,
                               os.path.abspath(__file__)] + sys.argv[1:])
        except OSError as exc:
            print(f"No se pudo elevar privilegios con sudo: {exc}")
            print("Ejecuta el instalador como root:  sudo ./web_installer.py")
            sys.exit(1)

    try:
        lock_metadata = acquire_instance_lock(args.host, args.port)
    except (OSError, RuntimeError) as exc:
        print(f"\n✘ {exc}", file=sys.stderr)
        print(f"Lock global: {INSTANCE_LOCK_PATH}", file=sys.stderr)
        sys.exit(1)

    try:
        firewall_actions = disable_host_firewalls()
    except RuntimeError as exc:
        print(f"\n✘ {exc}", file=sys.stderr)
        print("El servidor web no se iniciará mientras el firewall siga activo.", file=sys.stderr)
        release_instance_lock()
        sys.exit(1)

    server = ThreadingHTTPServer((args.host, args.port), InstallerHandler)
    auto_resumed = resume_web_installation_if_possible()
    addresses = detect_server_addresses()
    if args.host == "0.0.0.0":
        reachable = [("Este equipo", "127.0.0.1")]
        if addresses["local"]:
            reachable.append(("Red local", addresses["local"]))
    else:
        reachable = [("Dirección configurada", args.host)]
    print("=" * 70)
    print("  Instalador web de infraestructura")
    print("=" * 70)
    print(f"\nLock exclusivo activo: {INSTANCE_LOCK_PATH}")
    if auto_resumed:
        print("  Instalación incompleta detectada: reanudada automáticamente.")
    print(f"  {lock_metadata}")
    if firewall_actions:
        print("\nFirewall del host:")
        for action in firewall_actions:
            print(f"  ✓ {action}")
    else:
        print("\nFirewall del host: firewalld/ufw no estaban activos.")
    print(f"\nEscuchando en {args.host}:{args.port}")
    print("\nURLs de acceso:\n")
    for label, address in reachable:
        print(f"  {label:<34} http://{address}:{args.port}/?token={ACCESS_TOKEN}")
    if addresses["public"]:
        print(f"\nIP pública de salida observada: {addresses['public']}")
        print("  No se anuncia como accesible: falta verificar NAT y conexión entrante.")
    print("\n⚠ ADVERTENCIA: firewalld/ufw están deshabilitados y el servidor usa HTTP.")
    print("  El puerto queda expuesto en todas las interfaces; conserva privada la URL con token.\n")
    print("La salida completa de la instalación se mostrará también en esta consola.")
    print("Pulsa Ctrl+C para detener el servidor.\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido.")
    finally:
        server.server_close()
        release_instance_lock()


if __name__ == "__main__":
    main()
