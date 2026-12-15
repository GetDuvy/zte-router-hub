# Architecture Overview

ZTE Router Hub is a local-first control plane unifying multiple ZTE GPON/Ethernet routers behind a single serialized FastAPI backend, SQLite device registry, React dashboard, Typer CLI (`ztectl`), and FastMCP server.

## High-Level Components

```text
+-----------------------------------------------------------------------+
|  Clients: React 19 SPA (/)  |  ztectl CLI  |  MCP (/mcp or stdio)    |
+-----------------------------------------------------------------------+
                 |                    |                    |
                 v                    v                    v
+-----------------------------------------------------------------------+
|  FastAPI Application (backend/app/main.py)                            |
|  - /api/v1/* REST endpoints + X-ZTE-Actor attribution                 |
|  - /mcp Streamable HTTP mount sharing RouterManager lock              |
|  - Background Poller (10s default) & Scheduler (Guest Wi-Fi / Backup) |
+-----------------------------------------------------------------------+
                 |                                      |
      per-router asyncio.Lock                per-router asyncio.Lock
                 v                                      v
+-------------------------------+    +----------------------------------+
|  ZteClient / MockZteClient    |    |  ZteClient / MockZteClient       |
|  Router 1: ZTE F6600P (ONT)   |    |  Router 2: ZTE F670L (AP)        |
+-------------------------------+    +----------------------------------+
```

## Single-Session Serialization & Anti-Lockout

Stock ZTE firmware allows only **one active authenticated web session** per router at a time and locks logins temporarily after repeated errors (`lockingTime > 0`).

1. **Per-Router `asyncio.Lock`**: Every read poll, tag discovery, or guarded write acquires the router's lock before logging in or querying XML endpoints.
2. **Session Idle Logout & Manual Handoff**: `ZteRouterSession` tracks activity and automatically logs out after `idle_logout_seconds` (default `120s`). Operators can also click **Pause Polling** in the UI (or run `ztectl polling pause` / `pause_polling` MCP tool) to release the router session immediately before logging into the stock router web portal.
3. **Anti-Lockout Circuit Breaker**: Responses containing `lockingTime > 0`, `loginErrMsg`, or `SESSION_CONFLICT` trip a circuit breaker with exponential backoff instead of retrying blindly.
4. **Shared Manager Across Interfaces**: When FastAPI is running on `127.0.0.1:8000`, `/mcp` shares the live `RouterManager` instance in-process, and both `ztectl` and stdio `mcp_server.py` automatically detect and proxy requests to the running server so two processes never fight over the router session.

## Cross-Router MAC Deduplication & Device Registry

In an ONT + Ethernet AP topology, wireless clients connected to Router 2 (`F670L`) also appear in Router 1's (`F6600P`) LAN/ARP/DHCP tables.

- **Normalized MAC Merging**: `app.services.poller` merges client entries by uppercase colon-separated MAC (`AA:BB:CC:DD:EE:FF`).
- **Source Preference**: Router 2's wireless telemetry (RSSI, SSID, band, link rate) is preserved as the client's attachment point, while Router 1's DHCP lease table supplies IP address, hostname, and lease expiration.
- **SQLite Registry (`data/registry.db`)**: `app.core.device_registry` tracks first-seen/last-seen timestamps, resolved IEEE OUI vendor (`app/core/oui.py` + `app/data/oui_prefixes.json`), trust status, custom nicknames, and notes. Unknown devices trigger `device.unknown_detected` audit events and optional webhook notifications.

## Safety Pipeline for Mutations

All Phase 2/3 write operations pass through `app.core.safety`:

1. **Confirmation Gate**: Requests with `dry_run=false` and `confirm=false` fail closed with HTTP `400 CONFIRMATION_REQUIRED`.
2. **Danger Zone Guard**: Modules in `{"wan", "gpon", "ploam", "vlan", "tr069"}` fail with `403 DANGER_ZONE_BLOCKED` unless `safety.allow_danger_zone_writes: true` is manually enabled in `data/config.yaml`.
3. **Pre-Write Snapshots**: Before applying a mutation, `app.core.snapshots` captures the current module state in `data/snapshots/` so operators can inspect exact before/after diffs via `GET /api/v1/snapshots/{snapshot_id}/diff`.
4. **Redacted Audit Trail**: Every action logs to `data/audit.jsonl` with `actor` (`ui`, `cli`, or `mcp`) after passing through `redact_secrets()`.

## Mock Isolation (`data/mock/`)

When `ZTE_MOCK=true` or `--mock` is enabled (without an explicit `ZTE_DATA_DIR`), `app.config.load_config` redirects all runtime storage to `<data_dir>/mock/` (`config.yaml`, `audit.jsonl`, `registry.db`, `snapshots/`, `backups/`). Synthetic XML fixtures live in `backend/app/zte/fixtures/` and are served by `MockZteClient`.
