#!/usr/bin/env python3
"""Ejecuta exactamente una etapa y exige que pase su validación funcional."""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STEPS = ["backup", "mariadb", "netbox", "powerdns", "graylog", "grafana", "docker-services",
         "zabbix", "pandora", "cacti", "webserver", "vhosts", "validation"]

p = argparse.ArgumentParser()
p.add_argument("step", choices=STEPS)
p.add_argument("--check", action="store_true", help="solo valida sintaxis")
args = p.parse_args()

subprocess.run([sys.executable, str(HERE / "prepare_credentials.py")], check=True)
playbook = HERE / "steps" / args.step / "playbook.yml"
base = ["ansible-playbook", "-i", str(HERE / "inventory.ini"), str(playbook),
        "--extra-vars", f"@{HERE / 'credentials.yml'}"]
if args.check:
    base.append("--syntax-check")
    raise SystemExit(subprocess.run(base).returncode)

log_dir = HERE / "logs"
log_dir.mkdir(exist_ok=True)
with (log_dir / f"{args.step}.log").open("w", encoding="utf-8") as log:
    process = subprocess.Popen(base, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, bufsize=1)
    for line in process.stdout:
        print(line, end="")
        log.write(line)
    code = process.wait()
if code:
    print(f"ETAPA FALLIDA: {args.step}. Revisa logs/{args.step}.log", file=sys.stderr)
    raise SystemExit(code)
print(f"ETAPA VALIDADA: {args.step}")
