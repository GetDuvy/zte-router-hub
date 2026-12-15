# ZTE Router Hub

[![CI](https://github.com/GetDuvy/zte-router-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/GetDuvy/zte-router-hub/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/badge/docs-GitHub%20Pages-2DD4A3?style=flat&logo=githubpages&logoColor=white)](https://getduvy.github.io/zte-router-hub/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11–3.13](https://img.shields.io/badge/python-3.11%E2%80%933.13-3776AB?logo=python&logoColor=white)](backend/pyproject.toml)
[![FastAPI + React 19](https://img.shields.io/badge/stack-FastAPI%20%2B%20React%2019-009688)](frontend/package.json)

Local-first unified dashboard, REST API, CLI (`ztectl`), and MCP server (33 tools) for monitoring and safely managing **ZTE F6600P** (Primary GPON ONT) and **ZTE F670L** (Secondary Ethernet AP) routers from a single control plane.

> **Documentation Site**: [https://getduvy.github.io/zte-router-hub/](https://getduvy.github.io/zte-router-hub/)
>
> Deep-dive guides: [Architecture](docs/architecture.md) · [Configuration & Credentials](docs/configuration.md) · [API, CLI & MCP Reference](docs/api-cli-mcp.md) · [Security Policy](SECURITY.md)

---

## Dashboard & Capabilities (8 Views)

1. **Overview & Optical Telemetry**: Real-time GPON Rx/Tx optical power (dBm), OLT status, CPU/RAM radial gauges, 60-sample rolling throughput sparklines, and fleet health scorecards.
2. **Interactive Network Topology**: Live Fiber WAN → Primary ONT → Secondary AP → Connected Clients topology graph with uplink/client inspection.
3. **Connected Devices**: Cross-router MAC deduplication, OUI vendor lookup, unknown-device trust registry & webhook alerts, custom device nicknames/tags, and one-click cross-router MAC blocking.
4. **Wi-Fi Radios & SSIDs**: Band steering status, 2.4 GHz / 5 GHz radio controls, SSID passphrases & QR code generation, and timed Guest Wi-Fi (`1h`, `2h`, `4h`, `8h`, or custom minutes) with automatic expiry.
5. **Wi-Fi Analyzer & Spectrum Scanner**: Neighbor BSSID spectrum overlap chart, RSSI timeline, BSSID ownership classification (`owned_router`, `owned_repeater`, `neighbor`, `ignored`), and multi-router optimal channel recommendations (with optional DFS).
6. **Network, DHCP & Safety**: DHCP pool configuration, static leases, port forwarding, DMZ, DNS servers, parental controls, Smart Idle Reboot scheduling (traffic-gated), automatic weekly `config.bin` backups, and webhook notifications.
7. **Audit Log & Snapshots**: Secret-redacted append-only JSONL audit trail (`data/audit.jsonl`) with pre-write module snapshots and unified snapshot diff viewer.
8. **Settings & MCP**: Non-secret router target editing, OS keyring credential setup, polling pause/resume handoff, and ready-to-copy MCP configuration snippets.

---

## Architecture

```text
+-------------------------------------------------------------------+
|  Browser UI (React + Vite)  |  ztectl CLI  |  AI Agent (MCP)      |
+-------------------------------------------------------------------+
                 |                    |                 |
                 v                    v                 v
+-------------------------------------------------------------------+
|  FastAPI Backend (127.0.0.1:8000) + Mounted /mcp Streamable HTTP  |
|  - Background 10s Poller & 60-sample Rolling Throughput Ring      |
|  - Cross-Router MAC Deduplication & Topology Guard                |
|  - Keyring Credential Vault + Fernet Fallback + Audit JSONL       |
+-------------------------------------------------------------------+
                 |                                      |
      per-router asyncio.Lock                per-router asyncio.Lock
                 v                                      v
+-------------------------------+    +------------------------------+
|  Router 1: ZTE F6600P         |    |  Router 2: ZTE F670L         |
|  Primary ONT / DHCP / GPON    |--->|  Secondary AP (Ethernet)     |
|  http://192.168.1.1           |    |  http://192.168.1.2          |
+-------------------------------+    +------------------------------+
```

### Key Design Properties

- **Single-Session Serialization**: Stock ZTE firmware only permits one active web session per router at a time. Each router client holds a dedicated `asyncio.Lock` and cleanly logs out on idle expiry or **Pause Polling** so you can open the stock web UI without conflict.
- **Anti-Lockout Circuit Breaker**: Any `lockingTime > 0`, `loginErrMsg`, or `SESSION_CONFLICT` immediately halts retries and applies exponential backoff so the hub never triggers a router login lockout.
- **Cross-Router MAC Deduplication**: Clients connected to Router 2's Wi-Fi also appear on Router 1's LAN/DHCP table. The hub merges them by normalized MAC, preferring Router 2's wireless attachment (RSSI, SSID, link rate) while enriching IP and lease expiry from Router 1's DHCP server.
- **Zero Plaintext Secrets on Disk**: Credentials live in `ZTE_PASSWORD_<ROUTER_ID>` environment variables or the OS Keyring (`zte-router-hub` service), with a Fernet-encrypted local fallback (`data/secrets.enc`) when no keyring backend is available. Audit logs and snapshots automatically redact sensitive keys.

---

## Safety Model & Phase 1–3 Workflow

| Phase | Scope | Guardrails |
| :--- | :--- | :--- |
| **Phase 1 (Read & Session)** | Telemetry, GPON optical health, Wi-Fi & QR codes, DHCP & WAN inspection, MAC deduplication, SQLite device registry & trust flags, `Pause Polling` handoff | Zero router-mutating writes; read-only tag probes; full redacted audit log (`data/audit.jsonl`) |
| **Phase 2 & 3 (Guarded Writes)** | Wi-Fi radio/SSID updates, timed Guest Wi-Fi, cross-router MAC blocking, DHCP pool & static leases, port forwarding, DMZ, DNS, parental controls, Smart Idle Reboot, config backup + snapshot diff | Requires `confirm=true` or `dry_run=true` preview (`WriteResult`) + pre-write module snapshot in `data/snapshots/` + `X-ZTE-Actor` audit attribution |
| **Danger Zone (Locked)** | `wan`, `gpon`, `ploam`, `vlan`, `tr069` mutations | Blocked (`403 DANGER_ZONE_BLOCKED`) unless `safety.allow_danger_zone_writes: true` is manually edited in `data/config.yaml` |

---

## Quick Start

### Prerequisites

- **Python** `3.11–3.13` and **[uv](https://docs.astral.sh/uv/)**
- **Node.js** `20+` (for building the React frontend SPA)

### 1. Install Dependencies & Build Frontend

#### Windows (PowerShell)

```powershell
cd backend
uv sync
cd ..\frontend
npm install
npm run build
cd ..
```

#### macOS / Linux (Bash)

```bash
cd backend && uv sync
cd ../frontend && npm install && npm run build
cd ..
```

### 2. Try Immediately in Mock Mode (No Hardware Required)

Mock mode runs against synthetic XML fixtures and isolates all generated runtime state under `data/mock/`.

#### Windows (PowerShell)

```powershell
.\scripts\start.ps1 -Mock
```

#### macOS / Linux (Bash)

```bash
chmod +x scripts/start.sh
./scripts/start.sh --mock
```

Or run directly with `uv`:

```bash
cd backend
ZTE_MOCK=true uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Then open **[http://127.0.0.1:8000](http://127.0.0.1:8000)** in your browser.

### 3. Connect Live ZTE Hardware

1. Copy the template config and customize router IPs/models:

   ```bash
   mkdir -p data
   cp config.example.yaml data/config.yaml
   ```

2. Run the read-only tag discovery probe once per router to verify firmware tags:

   - **PowerShell**:
     ```powershell
     cd backend
     $env:ZTE_PASSWORD_ROUTER_1 = "your-router-password"
     uv run python discover_tags.py --router-id router-1 --url http://192.168.1.1 --username admin --password-env ZTE_PASSWORD_ROUTER_1
     ```
   - **Bash**:
     ```bash
     cd backend
     ZTE_PASSWORD_ROUTER_1="your-router-password" uv run python discover_tags.py --router-id router-1 --url http://192.168.1.1 --username admin --password-env ZTE_PASSWORD_ROUTER_1
     ```

3. Store router passwords securely in your OS keyring (prompts without echoing):

   ```bash
   cd backend
   uv run ztectl auth set router-1
   uv run ztectl auth set router-2
   ```

4. Start the hub in live mode:
   - **Windows**: `.\scripts\start.ps1`
   - **macOS / Linux**: `./scripts/start.sh`

### 4. Mock Isolation & Stripping

All mock runtime state (`config.yaml`, `audit.jsonl`, `registry.db`, `snapshots/`, `backups/`) is strictly isolated under `data/mock/` so `--mock` / `ZTE_MOCK=true` never pollutes your live `data/` directory.

```powershell
# Preview mock cleanup
.\scripts\strip_mock.ps1 -DryRun

# Purge mock runtime data (data/mock/) only
.\scripts\strip_mock.ps1

# Strip mock runtime data AND mock client/fixture code, then verify live imports
.\scripts\strip_mock.ps1 -RemoveCode
```

---

## `ztectl` CLI Usage

Run from `backend/` via `uv run ztectl ...` (or `uv run python -m app.cli ...`):

```bash
# Inspect fleet status, routers, optical PON metrics, and topology as JSON
uv run ztectl --mock --json status
uv run ztectl --mock --json routers
uv run ztectl --mock --json pon router-1
uv run ztectl --mock --json topology

# List deduplicated devices, unknown devices, and trust a MAC
uv run ztectl --mock --json devices
uv run ztectl --mock --json unknown-devices
uv run ztectl --mock --json trust AA:BB:CC:DD:EE:01

# Inspect Wi-Fi, scan spectrum, get channel recommendations, DHCP, health audit & audit log
uv run ztectl --mock wifi router-1
uv run ztectl --mock --json wifi-scan
uv run ztectl --mock --json wifi-recommend
uv run ztectl --mock dhcp router-1
uv run ztectl --mock --json audit
uv run ztectl --mock --json audit-log

# Pause polling before opening http://127.0.0.1:8000/ (or router web UI) directly, then resume
uv run ztectl polling pause
uv run ztectl polling resume

# Store credentials securely in OS keyring (prompts without echoing)
uv run ztectl auth set router-1

# Guarded Writes (always preview with --dry-run first, apply with --confirm)
uv run ztectl --mock --json --dry-run block AA:BB:CC:DD:EE:01
uv run ztectl --mock --json --confirm block AA:BB:CC:DD:EE:01 --reason "Guest curfew"
uv run ztectl --mock --json --dry-run unblock AA:BB:CC:DD:EE:01
uv run ztectl --mock --json --dry-run wifi-set router-1 --band 5GHz --channel 36 --channel-width 80
uv run ztectl --mock --json --dry-run guest-wifi router-1 --duration 2h
uv run ztectl --mock --json --dry-run static-lease router-1 --mac AA:BB:CC:DD:EE:01 --ip 192.168.1.50 --hostname demo-host
uv run ztectl --mock --json --dry-run port-forward router-1 --name demo-web --protocol TCP --external-port 8080 --internal-ip 192.168.1.50 --internal-port 80
uv run ztectl --mock --json --dry-run dmz router-1 --enabled --internal-ip 192.168.1.50
uv run ztectl --mock --json --dry-run dns router-1 --server 1.1.1.1 --server 9.9.9.9 --domain lan.local
uv run ztectl --mock --json --dry-run reboot-idle router-1 --threshold-kbps 100 --sustain-seconds 60
uv run ztectl --mock --json --dry-run reboot router-1
uv run ztectl --mock --json --confirm backup router-1 --decrypt-xml
```

---

## Guarded REST API Examples

Every write endpoint accepts `{ "dry_run": true, "confirm": false, ... }` and an optional `X-ZTE-Actor` header (`ui`, `mcp`, `cli`; defaults to `ui`). Calling a write endpoint with `dry_run: false, confirm: false` returns `400 CONFIRMATION_REQUIRED`. Danger Zone modules (`wan`, `gpon`, `ploam`, `vlan`, `tr069`) return `403 DANGER_ZONE_BLOCKED`.

```bash
# Preview blocking a device across both routers (dry_run=true)
curl -X POST "http://127.0.0.1:8000/api/v1/devices/AA:BB:CC:DD:EE:01/block" \
  -H "Content-Type: application/json" \
  -H "X-ZTE-Actor: ui" \
  -d '{"dry_run": true, "confirm": false, "reason": "Curfew"}'

# Apply Wi-Fi update after previewing (creates pre-write snapshot + redacted audit log)
curl -X PATCH "http://127.0.0.1:8000/api/v1/routers/router-1/wifi" \
  -H "Content-Type: application/json" \
  -H "X-ZTE-Actor: ui" \
  -d '{"band": "5GHz", "channel_width_mhz": 80, "dry_run": false, "confirm": true}'

# Compare a saved snapshot against current router state
curl "http://127.0.0.1:8000/api/v1/snapshots/<snapshot_id>/diff"
```

---

## MCP Server Configuration (33 Tools)

The hub exposes **33 MCP tools** over both **Streamable HTTP (`/mcp`)** and **local stdio (`backend/mcp_server.py`)**. All mutating tools default to `dry_run=True, confirm=False` and attribute actions with `X-ZTE-Actor: mcp`.

- **Read & Telemetry (11)**: `list_routers`, `get_router_status`, `list_connected_devices`, `get_wifi_config`, `scan_wifi_environment`, `recommend_best_wifi_channels`, `get_dhcp_leases`, `get_pon_metrics`, `get_audit_log`, `audit_network_health`, `get_network_topology`
- **Session & Inventory Management (5)**: `pause_polling`, `resume_polling`, `classify_wifi_bssid`, `list_unknown_devices`, `trust_device`
- **Guarded Router Writes (8)**: `update_wifi_config`, `block_device`, `unblock_device`, `set_static_lease`, `update_dhcp_config`, `set_port_forward`, `reboot_router`, `backup_config`
- **Guest Wi-Fi, Idle Reboots, Backups & Automation (9)**: `enable_guest_wifi`, `list_guest_wifi_timers`, `disable_guest_wifi`, `schedule_idle_reboot`, `list_idle_reboots`, `cancel_idle_reboot`, `list_backups`, `get_automation_config`, `update_automation_config`

### Option A: Streamable HTTP (`/mcp`)

Start the FastAPI server (`./scripts/start.sh --mock` or `.\scripts\start.ps1 -Mock`), then point your MCP client at:

```json
{
  "mcpServers": {
    "zte-router-hub": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

### Option B: Local stdio (`backend/mcp_server.py`)

When FastAPI is already running at `http://127.0.0.1:8000`, `mcp_server.py` automatically proxies calls through the running hub so the single-session router lock is shared. Otherwise it runs in-process.

```json
{
  "mcpServers": {
    "zte-router-hub": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/path/to/zte-router-hub/backend",
        "python",
        "mcp_server.py",
        "--mock"
      ]
    }
  }
}
```

---

## Platform & Hardware Notes

- **Supported Hardware**: Tested against **ZTE F6600P** (Primary GPON ONT) and **ZTE F670L** (Secondary AP). Other ZTE routers using similar AJAX/XML web interfaces can be probed read-only using `backend/discover_tags.py`.
- **Cross-Platform Support**: The FastAPI backend, React dashboard, REST API, `ztectl` CLI, 33-tool MCP server, and mock Wi-Fi spectrum analyzer run on **Windows, macOS, and Linux**.
- **Live Host Wi-Fi BSSID Scanning**: Live neighbor BSSID scanning (`GET /api/v1/wifi/scan`) uses Windows `wlanapi.dll` (with `netsh` fallback and requires Windows Location Services). On Linux/macOS or without hardware, mock mode (`ZTE_MOCK=true`) provides synthetic neighbor scan telemetry while all live router management features continue to work normally.

---

## License

Released under the [MIT License](LICENSE).
