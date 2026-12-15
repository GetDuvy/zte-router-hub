# Configuration & Credential Guide

## Environment Variables (`.env`)

Copy `.env.example` to `.env` for local overrides. `.env` is ignored by git and loaded automatically by `app.config.load_dotenv_file()` (unless `ZTE_DISABLE_DOTENV=1`).

| Variable | Default | Description |
| :--- | :--- | :--- |
| `ZTE_MOCK` | `false` | Run against synthetic XML fixtures (`MockZteClient`) instead of live routers |
| `ZTE_HOST` | `127.0.0.1` | FastAPI bind host |
| `ZTE_PORT` | `8000` | FastAPI bind port |
| `ZTE_POLL_INTERVAL` | `10` | Background telemetry poll interval in seconds (minimum `1`) |
| `ZTE_DATA_DIR` | `./data` | Override directory for `config.yaml`, `registry.db`, `audit.jsonl`, `snapshots/`, `backups/` |
| `ZTE_API_URL` | `http://127.0.0.1:8000` | Target backend URL probed by `ztectl` and `mcp_server.py` |
| `ZTE_USERNAME_<ID>` | _(from YAML)_ | Override router username (for example `ZTE_USERNAME_ROUTER_1`) |
| `ZTE_PASSWORD_<ID>` | _(keyring/enc)_ | Override router password (for example `ZTE_PASSWORD_ROUTER_1` or `ZTE_ROUTER_1_PASSWORD`) |

## YAML Configuration (`data/config.yaml`)

Copy `config.example.yaml` to `data/config.yaml` to configure live routers. Passwords are **never** stored in YAML.

```yaml
server:
  host: "127.0.0.1"
  port: 8000
  poll_interval_seconds: 10
  idle_logout_seconds: 120
  mock_mode: false

safety:
  # Keep false unless you explicitly intend to unlock WAN/GPON/PLOAM/VLAN/TR-069 writes.
  # The API and UI never flip this flag automatically.
  allow_danger_zone_writes: false
  require_confirm_for_writes: true

alerts:
  webhook_url: null

backups:
  auto_weekly_enabled: false
  retention_per_router: 5
  interval_days: 7

routers:
  - id: "router-1"
    name: "Primary ONT"
    model: "F6600P"
    role: "primary_ont"
    base_url: "http://192.168.1.1"
    username: "admin"
    enabled: true

  - id: "router-2"
    name: "Secondary AP"
    model: "F670L"
    role: "secondary_ap"
    base_url: "http://192.168.1.2"
    username: "admin"
    enabled: true
```

## Credential Resolution Priority

When authenticating with a router (`router_id`), `app.core.credentials.get_credential` checks in order:

1. **Environment variables**: `ZTE_PASSWORD_<NORMALIZED_ID>` or `ZTE_<NORMALIZED_ID>_PASSWORD` (hyphens converted to underscores, uppercased).
2. **OS Keyring**: `keyring` service `"zte-router-hub"` (populated via `uv run ztectl auth set <router_id>` or `PUT /api/v1/config/routers/{router_id}/credentials`).
3. **Encrypted Local Fallback**: `data/secrets.enc` encrypted with `data/.secret.key` (Fernet) when no OS keyring backend is available.

## Read-Only Firmware Tag Discovery (`discover_tags.py`)

Before connecting a new ZTE router, run the read-only probe once to inspect which ZTE XML endpoints and parameter names your firmware exposes:

```bash
cd backend
ZTE_PASSWORD_ROUTER_1="your-router-password" uv run python discover_tags.py \
  --router-id router-1 \
  --url http://192.168.1.1 \
  --username admin \
  --password-env ZTE_PASSWORD_ROUTER_1
```

This writes a discovery report to `data/discovery_router-1.json` without performing any mutating requests.

## Optional `zcu` Backup Decryption

The hub always stores raw router `config.bin` backups in `data/backups/`. If the optional [`zcu`](https://github.com/mkst/zte-config-utility) package is installed in the backend environment, `GET /api/v1/backup/capabilities` reports `zcu_available: true` and backup preview checks header metadata when `--decrypt-xml` / `decrypt_xml=true` is requested.
