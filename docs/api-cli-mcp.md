# API, CLI & MCP Reference

## Guarded Write Contract

All mutating operations across REST API v1, `ztectl`, and MCP share the same safety contract:

- **`dry_run: true`** — Computes the exact `before`/`after` diff and warnings without touching router configuration.
- **`confirm: true`** (with `dry_run: false`) — Captures a pre-write snapshot in `data/snapshots/`, applies the change, verifies/updates state, and appends a secret-redacted entry to `data/audit.jsonl`.
- **`dry_run: false, confirm: false`** — Fails closed with HTTP `400 CONFIRMATION_REQUIRED`.
- **Actor Attribution** — Pass `X-ZTE-Actor: ui | cli | mcp` (or `X-Actor`); defaults to `ui`.

---

## REST API v1 (`/api/v1`)

Interactive OpenAPI docs are available at `http://127.0.0.1:8000/docs` when the server is running.

### Fleet, Telemetry & Polling

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/health` | Hub health, mock flag, polling status, and poll interval |
| `GET` | `/api/v1/health/audit` | Network health audit score and actionable findings |
| `GET` | `/api/v1/topology` | Fiber WAN → ONT → AP → Clients topology graph |
| `GET` | `/api/v1/routers` | Status list for all configured routers |
| `GET` | `/api/v1/routers/{router_id}/status` | Detailed status (`?fresh=true` forces live poll) |
| `GET` | `/api/v1/routers/{router_id}/pon` | GPON optical Rx/Tx power, temperature, voltage, OLT info |
| `POST` | `/api/v1/polling/pause` | Pause polling and log out active router sessions |
| `POST` | `/api/v1/polling/resume` | Resume background polling |
| `POST` | `/api/v1/routers/reboot-all` | Guarded reboot across all enabled routers |
| `POST` | `/api/v1/routers/{router_id}/reboot` | Guarded single-router reboot |
| `POST` | `/api/v1/routers/{router_id}/backup` | Trigger and store `config.bin` backup |
| `GET` | `/api/v1/routers/reboot/idle` | List pending/recent Smart Idle Reboot jobs |
| `POST` | `/api/v1/routers/{router_id}/reboot/idle` | Schedule traffic-gated Smart Idle Reboot |
| `DELETE` | `/api/v1/routers/{router_id}/reboot/idle` | Cancel pending Smart Idle Reboot job |
| `GET` | `/api/v1/backups` | List stored configuration backups |
| `GET` | `/api/v1/backups/{backup_id}/download` | Download a stored backup file |

### Devices & Access Control

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/devices` | Cross-router MAC-deduplicated client inventory |
| `GET` | `/api/v1/devices/unknown` | Untrusted / newly discovered devices from registry |
| `POST` | `/api/v1/devices/{mac}/trust` | Mark a MAC address trusted or untrusted |
| `PUT` | `/api/v1/devices/{mac}/metadata` | Set custom nickname, tags, or notes for a MAC |
| `POST` | `/api/v1/devices/{mac}/block` | Guarded MAC filter block across routers |
| `POST` | `/api/v1/devices/{mac}/unblock` | Guarded MAC filter unblock across routers |

### Wi-Fi, Guest Wi-Fi & Spectrum Analyzer

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/routers/{router_id}/wifi` | Radio configuration and SSID inventory |
| `GET` | `/api/v1/routers/{router_id}/wifi/{ssid_index}/qr` | Wi-Fi QR payload (`WIFI:T:...`) and SVG/data |
| `PATCH` | `/api/v1/routers/{router_id}/wifi` | Guarded radio/SSID/band-steering update |
| `GET` | `/api/v1/wifi/guest/timers` | List active Guest Wi-Fi auto-expiry timers |
| `POST` | `/api/v1/routers/{router_id}/wifi/guest` | Guarded enable timed Guest Wi-Fi (`1h`–`8h` or minutes) |
| `DELETE` | `/api/v1/routers/{router_id}/wifi/guest/{ssid_index}` | Guarded early Guest Wi-Fi disable |
| `GET` | `/api/v1/wifi/scan` | Scan neighbor BSSIDs (Windows `wlanapi`/`netsh` or mock) |
| `GET` | `/api/v1/wifi/channel-recommendations` | Multi-router non-overlapping channel plan (`?allow_dfs=`) |
| `PUT` | `/api/v1/wifi/bssid/{bssid}/classification` | Classify BSSID (`owned_router`, `owned_repeater`, `neighbor`, `ignored`) |

### Network, DHCP, Safety & Audit

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/routers/{router_id}/dhcp` | DHCP server pool & lease list |
| `PATCH` | `/api/v1/routers/{router_id}/dhcp` | Guarded DHCP pool / DNS update |
| `POST` | `/api/v1/routers/{router_id}/dhcp/static` | Guarded static DHCP lease add/remove |
| `GET` | `/api/v1/routers/{router_id}/port-forwards` | List port forwarding rules |
| `POST` | `/api/v1/routers/{router_id}/port-forwards` | Guarded port forward add/remove |
| `GET` | `/api/v1/routers/{router_id}/dmz` | Inspect DMZ state |
| `PUT` | `/api/v1/routers/{router_id}/dmz` | Guarded DMZ update |
| `GET` | `/api/v1/routers/{router_id}/dns` | Inspect DNS servers & local domain |
| `PUT` | `/api/v1/routers/{router_id}/dns` | Guarded DNS update |
| `GET` | `/api/v1/routers/{router_id}/parental-controls` | List parental control schedules |
| `POST` | `/api/v1/routers/{router_id}/parental-controls` | Guarded parental control rule add/remove |
| `GET` | `/api/v1/routers/{router_id}/wan` | Read-only WAN summary |
| `POST` | `/api/v1/routers/{router_id}/danger-zone/{module}` | Danger Zone endpoint (locked unless enabled in YAML) |
| `GET` | `/api/v1/backup/capabilities` | Check `zcu` availability and raw backup support |
| `GET` | `/api/v1/audit` | Query secret-redacted audit log |
| `GET` | `/api/v1/snapshots` | List pre-write module snapshots |
| `GET` | `/api/v1/snapshots/{snapshot_id}/diff` | Compute unified diff against current state |
| `GET` | `/api/v1/config/routers` | Non-secret router targets |
| `PUT` | `/api/v1/config/routers/{router_id}` | Update router name/URL/username/enabled |
| `PUT` | `/api/v1/config/routers/{router_id}/credentials` | Save password into OS keyring / encrypted fallback |
| `GET` | `/api/v1/config/automation` | Get webhook & weekly backup schedule |
| `PUT` | `/api/v1/config/automation` | Update webhook & weekly backup schedule |

---

## `ztectl` CLI Commands

Global flags (before subcommand): `--mock`, `--json`, `--dry-run`, `--confirm`, `--api-url <URL>`.

| Command | Purpose |
| :--- | :--- |
| `status` | Show hub health, polling state, and router summary |
| `routers` | List configured routers and status |
| `devices` | List MAC-deduplicated connected devices |
| `wifi <router_id>` | Show Wi-Fi radios and SSIDs |
| `wifi-scan` | Run Wi-Fi spectrum & neighbor BSSID scan |
| `wifi-recommend` | Compute optimal non-overlapping channel plan |
| `wifi-classify <bssid>` | Label a neighbor/repeater BSSID |
| `dhcp <router_id>` | Show DHCP pool and active leases |
| `pon <router_id>` | Show GPON optical power & OLT metrics |
| `audit` | Run network health & security audit |
| `audit-log` | Show recent entries from `audit.jsonl` |
| `unknown-devices` | List untrusted devices |
| `trust <mac>` | Mark a MAC address trusted/untrusted |
| `topology` | Show network topology nodes and edges |
| `polling pause` / `polling resume` | Release or resume router web sessions |
| `auth set <router_id>` | Securely prompt and store router password in OS keyring |
| `wifi-set <router_id>` | Guarded Wi-Fi radio/SSID update |
| `block <mac>` / `unblock <mac>` | Guarded cross-router MAC filter block/unblock |
| `static-lease <router_id>` | Guarded static DHCP lease management |
| `dhcp-set <router_id>` | Guarded DHCP pool configuration |
| `port-forward <router_id>` | Guarded port forwarding rule management |
| `dmz <router_id>` | Guarded DMZ configuration |
| `dns <router_id>` | Guarded DNS server configuration |
| `reboot <router_id \| --all>` | Guarded router reboot |
| `backup <router_id>` | Trigger and save `config.bin` backup |
| `guest-wifi <router_id>` | Guarded timed Guest Wi-Fi enable/disable |
| `reboot-idle <router_id>` | Guarded traffic-gated Smart Idle Reboot |
| `backups` | List locally stored configuration backups |
| `serve` | Launch the FastAPI + `/mcp` server |

---

## MCP Tools (33 Total)

Exposed on Streamable HTTP at `http://127.0.0.1:8000/mcp` and via `backend/mcp_server.py` (stdio).

| Category | Tools |
| :--- | :--- |
| **Read & Telemetry (11)** | `list_routers`, `get_router_status`, `list_connected_devices`, `get_wifi_config`, `scan_wifi_environment`, `recommend_best_wifi_channels`, `get_dhcp_leases`, `get_pon_metrics`, `get_audit_log`, `audit_network_health`, `get_network_topology` |
| **Session & Inventory (5)** | `pause_polling`, `resume_polling`, `classify_wifi_bssid`, `list_unknown_devices`, `trust_device` |
| **Guarded Router Writes (8)** | `update_wifi_config`, `block_device`, `unblock_device`, `set_static_lease`, `update_dhcp_config`, `set_port_forward`, `reboot_router`, `backup_config` |
| **Automation & Timers (9)** | `enable_guest_wifi`, `list_guest_wifi_timers`, `disable_guest_wifi`, `schedule_idle_reboot`, `list_idle_reboots`, `cancel_idle_reboot`, `list_backups`, `get_automation_config`, `update_automation_config` |
