"""Offline IEEE OUI MAC vendor lookup helper."""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re

_OUI_JSON_PATH = Path(__file__).resolve().parents[1] / "data" / "oui_prefixes.json"
_HEX_RE = re.compile(r"[^0-9A-Fa-f]")


@lru_cache(maxsize=1)
def _load_oui_table() -> dict[str, str]:
    if not _OUI_JSON_PATH.is_file():
        return {}
    raw = json.loads(_OUI_JSON_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    return {str(k).strip().upper(): str(v).strip() for k, v in raw.items() if k and v}


def lookup_oui_vendor(mac: str | None) -> str | None:
    """Resolve an offline IEEE OUI vendor name or flag randomized/private MACs."""
    if not mac:
        return None
    cleaned = _HEX_RE.sub("", mac).upper()
    if len(cleaned) < 6:
        return None
    prefix = f"{cleaned[0:2]}:{cleaned[2:4]}:{cleaned[4:6]}"
    table = _load_oui_table()
    if prefix in table:
        return table[prefix]
    try:
        first_octet = int(cleaned[0:2], 16)
    except ValueError:
        return None
    if first_octet & 0x02:
        return "Randomized / Private MAC"
    return None
