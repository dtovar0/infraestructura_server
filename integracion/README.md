# Integración NetBox → Monitoreo + PowerDNS

Sistema de integración bidireccional que sincroniza cambios de **NetBox** con:

- **PowerDNS** — registros DNS (A, AAAA, PTR)
- **Zabbix** — hosts de monitorización
- **Pandora FMS** — agentes
- **Cacti** — dispositivos SNMP

## Arquitectura

```
┌────────────┐   Webhook POST    ┌──────────────────┐
│            │ ────────────────▶  │                  │
│   NetBox   │                   │    Dispatcher     │──▶ PowerDNS API
│            │ ◀──── sync ────── │  (Flask :5000)    │──▶ Zabbix/Pandora/Cacti API
└────────────┘                   └──────────────────┘
     ▲                                   │
     │              ┌────────────────────┘
     │              ▼
     │    Scripts de sincronización inversa
     └──── (sync_to_netbox_*.py, manual/cron)
```

### Flujo

1. **Cambio en NetBox** → Event Rule dispara Webhook HTTP POST al dispatcher
2. **Dispatcher** parsea modelo + evento y ejecuta:
   - Scripts de **PowerDNS** (si es IP: alta/baja/cambio de registros DNS)
   - Scripts del **sistema de monitoreo activo** (si es Device: alta/baja/cambio/mantenimiento)
3. **Sincronización inversa**: scripts `sync_to_netbox_*.py` importan datos existentes al NetBox

## Requisitos

- Python 3.10+
- Las dependencias de `requirements.txt`
- Acceso a las APIs de NetBox, PowerDNS y el sistema de monitoreo elegido
- Token de API de NetBox con permisos de lectura y escritura

```bash
pip install -r requirements.txt
```

## Configuración

Todas las variables se definen en [`config.yml`](../config.yml) (sección "Integración"):

| Variable | Descripción |
|----------|-------------|
| `monitoring_system` | Sistema activo: `zabbix`, `pandora` o `cacti` |
| `netbox_url` | URL base de NetBox |
| `netbox_api_token` | Token de API de NetBox |
| `dispatcher_port` | Puerto del dispatcher (default: 5000) |
| `dispatcher_bind` | Dirección de escucha (default: 127.0.0.1) |
| `integration_dns_zone` | Zona DNS para registros automáticos |

## Instalación del sistema de monitoreo

```bash
# Instalar Zabbix
cd ../zabbix-install
ansible-playbook -i inventory.ini playbook.yml -K

# Instalar Pandora FMS
cd ../pandora-install
ansible-playbook -i inventory.ini playbook.yml -K

# Instalar Cacti
cd ../cacti-install
ansible-playbook -i inventory.ini playbook.yml -K
```

## Configuración de webhooks en NetBox

```bash
# Crear las Event Rules automáticamente
python netbox-webhooks/setup_webhooks.py \
    --netbox-url http://tu-netbox \
    --token TU_API_TOKEN \
    --dispatcher http://127.0.0.1:5000/webhook
```

## Iniciar el dispatcher

```bash
cd integracion/scripts
python webhook_dispatcher.py
```

El dispatcher expone:
- `POST /webhook` — recibe webhooks de NetBox
- `GET /health` — health check
- `GET /` — información del servicio

## Scripts de integración

### PowerDNS (NetBox → DNS)

| Script | Evento | Acción |
|--------|--------|--------|
| `powerdns/alta_dns.py` | IP creada | Crea registros A + PTR |
| `powerdns/baja_dns.py` | IP eliminada | Elimina registros A + PTR |
| `powerdns/cambio_dns.py` | IP modificada | Actualiza registros |
| `powerdns/sync_to_netbox_dns.py` | Manual/cron | PowerDNS → NetBox |

### Zabbix (NetBox → Monitoreo)

| Script | Evento | Acción |
|--------|--------|--------|
| `zabbix/alta_host.py` | Device creado (active) | Crea host en Zabbix |
| `zabbix/baja_host.py` | Device decommissioning/offline | Deshabilita host |
| `zabbix/cambio_host.py` | Device actualizado | Actualiza nombre/IP/grupo |
| `zabbix/mantenimiento.py` | Device planned/staged | Ventana de mantenimiento |
| `zabbix/sync_to_netbox_zabbix.py` | Manual/cron | Zabbix → NetBox |

### Pandora FMS (NetBox → Monitoreo)

| Script | Evento | Acción |
|--------|--------|--------|
| `pandora/alta_agente.py` | Device creado | Crea agente |
| `pandora/baja_agente.py` | Device decommissioning | Deshabilita agente |
| `pandora/cambio_agente.py` | Device actualizado | Actualiza agente |
| `pandora/mantenimiento.py` | Device planned | Modo silencioso |
| `pandora/sync_to_netbox_pandora.py` | Manual/cron | Pandora → NetBox |

### Cacti (NetBox → Monitoreo)

| Script | Evento | Acción |
|--------|--------|--------|
| `cacti/alta_device.py` | Device creado | Crea device (API/CLI) |
| `cacti/baja_device.py` | Device eliminado | Elimina device |
| `cacti/cambio_device.py` | Device actualizado | Actualiza device |
| `cacti/sync_to_netbox_cacti.py` | Manual/cron | Cacti → NetBox |

## Sincronización inversa (manual)

```bash
# Sincronizar DNS existentes → NetBox
python -m scripts.powerdns.sync_to_netbox_dns --dry-run

# Sincronizar hosts de Zabbix → NetBox
python -m scripts.zabbix.sync_to_netbox_zabbix --dry-run

# Sincronizar agentes de Pandora → NetBox
python -m scripts.pandora.sync_to_netbox_pandora --dry-run

# Sincronizar devices de Cacti → NetBox
python -m scripts.cacti.sync_to_netbox_cacti --dry-run
```

> Quita `--dry-run` para ejecutar la sincronización real.

## Uso manual de scripts

Cada script puede ejecutarse directamente:

```bash
# Crear un registro DNS manualmente
python -m scripts.powerdns.alta_dns --ip 10.0.0.5 --hostname servidor01

# Crear un host en Zabbix manualmente
python -m scripts.zabbix.alta_host --name servidor01 --ip 10.0.0.5

# Eliminar un agente de Pandora
python -m scripts.pandora.baja_agente --name servidor01 --action delete
```

## Logs

Los logs del dispatcher se guardan en `integracion/logs/dispatcher.log` y también se emiten por stdout.

## Estructura de carpetas

```
cacti-install/
├── playbook.yml
├── inventory.ini
└── templates/

pandora-install/
├── playbook.yml
├── inventory.ini
└── templates/

zabbix-install/
├── playbook.yml
├── inventory.ini
└── templates/

integracion/
├── README.md
├── inventory.ini
├── requirements.txt
├── scripts/
│   ├── common/              (config, netbox_client)
│   ├── powerdns/             (alta, baja, cambio, sync)
│   ├── zabbix/               (alta, baja, cambio, mantenimiento, sync)
│   ├── pandora/              (alta, baja, cambio, mantenimiento, sync)
│   ├── cacti/                (alta, baja, cambio, sync)
│   └── webhook_dispatcher.py
└── netbox-webhooks/
    └── setup_webhooks.py
```
