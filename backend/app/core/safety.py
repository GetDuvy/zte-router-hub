"""Danger Zone and write confirmation safety guardrails."""

from __future__ import annotations

from app.config import HubConfig
from app.errors import ErrorCode, ZteHubError

DANGER_ZONE_MODULES: frozenset[str] = frozenset({"wan", "gpon", "ploam", "vlan", "tr069"})


def is_danger_zone_module(module: str) -> bool:
    """Return True if the target router module is in the protected Danger Zone."""
    return module.strip().lower() in DANGER_ZONE_MODULES


def check_write_guard(
    module: str,
    *,
    dry_run: bool = False,
    confirm: bool = False,
    config: HubConfig | None = None,
    router_id: str | None = None,
) -> None:
    """Enforce Danger Zone protection and explicit confirmation requirements."""
    normalized_module = module.strip().lower()
    allow_danger_zone = bool(config.safety.allow_danger_zone_writes) if config is not None else False
    require_confirm = bool(config.safety.require_confirm_for_writes) if config is not None else True

    if normalized_module in DANGER_ZONE_MODULES and not allow_danger_zone:
        raise ZteHubError(
            code=ErrorCode.DANGER_ZONE_BLOCKED,
            message=(
                f"Write to protected Danger Zone module '{normalized_module}' is blocked. "
                "Set safety.allow_danger_zone_writes: true manually in data/config.yaml to allow."
            ),
            status_code=403,
            router_id=router_id,
            details={"module": normalized_module},
        )

    if not dry_run and require_confirm and not confirm:
        raise ZteHubError(
            code=ErrorCode.CONFIRMATION_REQUIRED,
            message=(
                f"Write operation on module '{normalized_module}' requires confirm=true "
                "or dry_run=true."
            ),
            status_code=400,
            router_id=router_id,
            details={"module": normalized_module},
        )
