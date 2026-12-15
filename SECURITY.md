# Security Policy

## Local-Only Deployment Model

ZTE Router Hub is designed as a **local-first** control plane for your own LAN routers:

- By default, the backend binds strictly to loopback (`127.0.0.1:8000`) and restricts CORS to local Vite dev origins (`127.0.0.1:5173`, `localhost:5173`).
- **Do not expose the hub directly to the public internet.** There is no built-in multi-user authentication layer on the FastAPI/MCP endpoints because it is intended for trusted local loopback or private VPN/SSH-tunnel access only. If you place it behind a reverse proxy on a LAN, enforce strong authentication and TLS at the proxy.

## Credential Storage & Redaction

Router passwords are never written to `data/config.yaml`, audit logs, or snapshots:

1. **Environment override**: `ZTE_PASSWORD_<ROUTER_ID>` (e.g., `ZTE_PASSWORD_ROUTER_1`) or `ZTE_<ROUTER_ID>_PASSWORD`.
2. **OS Keyring (recommended)**: Stored via `keyring` under service name `zte-router-hub` using `ztectl auth set <router_id>` or the Settings UI.
3. **Encrypted local fallback**: When no OS keyring backend is available (for example, headless Linux containers), credentials are stored in `data/secrets.enc` encrypted with a Fernet key at `data/.secret.key`.
4. **Automatic redaction**: `app.core.credentials.redact_secrets` recursively scrubs sensitive keys (`password`, `passwd`, `token`, `sess_token`, `_sessionTOKEN`, `secret`, `wifi_qr_payload`, `authorization`, `cookie`, `psk`, `keypassphrase`, `wepkey`, and `*_password`/`*_token`/`*_secret` suffixes) before writing `data/audit.jsonl` or module snapshots in `data/snapshots/`.

## Router Write & XML Guardrails

- **Guarded writes**: All mutating REST endpoints, CLI write commands, and MCP write tools require either `dry_run=true` (preview only) or explicit `confirm=true`. Sending `dry_run=false, confirm=false` fails closed with `400 CONFIRMATION_REQUIRED`.
- **Pre-write snapshots**: Before applying router mutations, the affected module state is captured in `data/snapshots/` with snapshot diff support.
- **Danger Zone lock**: High-risk modules (`wan`, `gpon`, `ploam`, `vlan`, `tr069`) are blocked with `403 DANGER_ZONE_BLOCKED` unless `safety.allow_danger_zone_writes: true` is manually edited in `data/config.yaml`.
- **Anti-lockout circuit breaker**: Login failures, `lockingTime > 0`, or session conflicts halt retries immediately with exponential backoff to prevent router lockout.
- **XXE protection**: All ZTE XML payloads are parsed with `defusedxml` rather than the standard library XML parser.

## Reporting a Vulnerability

If you discover a security vulnerability in ZTE Router Hub, please report it privately via **GitHub Security Advisories**:

- https://github.com/GetDuvy/zte-router-hub/security/advisories

Please include:
- A clear description of the issue and affected component/endpoint
- Steps to reproduce (using mock mode or synthetic payloads whenever possible)
- Potential impact and any suggested remediation

Please do not open public GitHub issues for undisclosed security vulnerabilities.
