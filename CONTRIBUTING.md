# Contributing to ZTE Router Hub

Thank you for helping improve ZTE Router Hub!

## Prerequisites

- **Python**: 3.11 – 3.13 (`requires-python = ">=3.11,<3.14"`)
- **uv**: [Astral uv](https://docs.astral.sh/uv/) for Python environment and dependency management
- **Node.js**: 20+ (22 LTS recommended) with `npm` for the React + Vite frontend

## Local Development Setup

1. Install backend dependencies and run the test suite:

   ```bash
   cd backend
   uv sync
   uv run pytest -q
   ```

2. Install frontend dependencies and verify TypeScript + Vite build:

   ```bash
   cd frontend
   npm ci
   npm run build
   ```

3. Run the app in mock mode (no physical ZTE hardware required):

   - **Windows (PowerShell)**: `.\scripts\start.ps1 -Mock`
   - **macOS / Linux (Bash)**: `./scripts/start.sh --mock`

## Mock Isolation Rules

- When running with `--mock` or `ZTE_MOCK=true` (without an explicit `ZTE_DATA_DIR`), all runtime state (`config.yaml`, `audit.jsonl`, `registry.db`, `snapshots/`, `backups/`) is isolated under `data/mock/` so live `data/` is never modified.
- Keep mock fixtures in `backend/app/zte/fixtures/` purely synthetic.

## Privacy & Security Checklist (Required for All PRs)

Before opening a pull request, verify that your diff contains **zero** real hardware, network, or personal data:

- [ ] No `.env`, `data/`, `*.db`, `*.enc`, or `.secret.key` files staged
- [ ] No real router passwords, Wi-Fi PSKs/passphrases, session tokens, or webhook URLs
- [ ] No real MAC addresses, BSSIDs, router serial numbers (`ZTEG...`), GPON/OLT IDs, or public WAN IPs
- [ ] No personal usernames, local home directory paths, or personal emails/handles
- [ ] Test fixtures and docs use synthetic placeholders only:
  - MACs: `AA:BB:CC:DD:EE:01` (or `02:00:00:00:00:xx`)
  - SSIDs: `ExampleNet_2G`, `ExampleNet_5G`, `NeighborNet_*`
  - Public WAN IPs (RFC 5737): `198.51.100.*`
  - Serial numbers: `ZTEGDEMO0001`
- [ ] `uv run pytest -q` (in `backend/`) and `npm run build` (in `frontend/`) both pass cleanly
