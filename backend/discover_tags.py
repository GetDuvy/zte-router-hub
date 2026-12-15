"""Standalone read-only ZTE Lua _tag discovery tool for F6600P and F670L routers."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_data_dir, load_dotenv_file  # noqa: E402
from app.core.credentials import get_password  # noqa: E402
from app.errors import ErrorCode, ZteHubError  # noqa: E402
from app.zte import auth as zte_auth  # noqa: E402
from app.zte.xml_parser import (  # noqa: E402
    ZteXmlParseError,
    extract_zte_error,
    parse_dhcp,
    parse_xml_objects,
)

TARGET_READONLY_PAGES: tuple[str, ...] = (
    "homePage",
    "statusMgr",
    "ponopticalinfo",
    "ethWanStatus",
    "ethWanConfig",
    "localNetStatus",
    "wlanBasic",
    "wlanAdvanced",
    "wifibandsteer",
    "lanMgrIpv4",
    "dns",
    "filterCriteria",
    "portForwarding",
    "dmz",
    "parentCtrl",
    "mmTopology",
)

_DANGEROUS_TAG_KEYWORDS: tuple[str, ...] = (
    "reboot",
    "reset",
    "upgrade",
    "upload",
    "download",
    "prevent_ctl",
)

_MENU_DATA_TAG_RE = re.compile(r"_type=menuData&_tag=([A-Za-z0-9_.-]+\.lua)")
_LUA_TAG_LITERAL_RE = re.compile(r"([A-Za-z0-9_]+_lua\.lua)")


def _is_safe_readonly_tag(tag: str) -> bool:
    lowered = tag.lower()
    return not any(kw in lowered for kw in _DANGEROUS_TAG_KEYWORDS)


def _summarize_objects(objects: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    """Return sanitized schema summary (OBJ names, counts, and parameter names only — no values)."""
    summary: dict[str, Any] = {}
    for obj_name, instances in objects.items():
        param_names: list[str] = []
        seen: set[str] = set()
        for inst in instances:
            for key in inst:
                if key not in seen:
                    seen.add(key)
                    param_names.append(key)
        summary[obj_name] = {
            "instance_count": len(instances),
            "param_names": param_names,
        }
    return summary


def _extract_menu_pages(menu_tree_json: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Recursively flatten ZTE menuTreeJSON into sanitized {id, name} entries."""
    pages: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item)
            return
        if not isinstance(node, dict):
            return

        page_id = str(node.get("page") or node.get("id") or "").strip()
        name = str(node.get("name") or "").strip()
        if page_id and page_id not in seen_ids:
            seen_ids.add(page_id)
            pages.append({"id": page_id, "name": name})

        for child_key in (
            "children",
            "subMenu",
            "child",
            "menu",
            "menus",
            "items",
            "sub",
            "secondMenu",
            "thirdMenu",
        ):
            child = node.get(child_key)
            if child is not None:
                _walk(child)

        for k, v in node.items():
            if k not in (
                "area",
                "children",
                "subMenu",
                "child",
                "menu",
                "menus",
                "items",
                "sub",
                "secondMenu",
                "thirdMenu",
            ) and isinstance(v, (dict, list)):
                _walk(v)

    _walk(menu_tree_json)
    return pages


def _detect_dhcp_enabled(
    objects: dict[str, list[dict[str, str]]],
    router_id: str,
    raw_xml: str,
    sess_token: str | None,
) -> bool | None:
    """Safely inspect DHCP enabled boolean without recording leases or IPs."""
    for obj_name, instances in objects.items():
        if "DHCP" in obj_name.upper():
            for inst in instances:
                for key in ("ServerEnable", "Enable", "DhcpEnable"):
                    if key in inst:
                        raw_val = inst[key].strip()
                        if sess_token:
                            raw_val = zte_auth.decode_zte_value(raw_val, sess_token).strip()
                        val = raw_val.lower()
                        if val in ("1", "true", "yes", "on"):
                            return True
                        if val in ("0", "false", "no", "off"):
                            return False
    if any(k in objects for k in ("OBJ_Br0AndDhcpsHosCfg_ID", "OBJ_DHCP4S_ID", "OBJ_DHCP_SERVER_ID")):
        try:
            dhcp_cfg = parse_dhcp(raw_xml, router_id=router_id)
            return dhcp_cfg.enabled
        except Exception:
            return None
    return None


async def _probe_tag(
    client: httpx.AsyncClient,
    tag: str,
    page_id: str,
    router_id: str,
    sess_token: str | None,
) -> tuple[dict[str, Any], bool, bool, bool | None]:
    """Probe one menuData _tag immediately while page_id is active."""
    try:
        resp = await client.get(
            "/",
            params={"_type": "menuData", "_tag": tag},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
    except httpx.RequestError as exc:
        return {"page": page_id, "supported": False, "error": f"request_error: {exc}"}, False, False, None

    if resp.status_code == 403:
        return (
            {"page": page_id, "supported": False, "status_code": 403, "permission_denied": True},
            False,
            True,
            None,
        )

    if resp.status_code >= 400:
        return {"page": page_id, "supported": False, "status_code": resp.status_code}, False, False, None

    text = resp.text
    try:
        zte_err = extract_zte_error(text)
    except ZteXmlParseError as exc:
        return {"page": page_id, "supported": False, "error": f"xml_parse_error: {exc}"}, False, False, None

    if zte_err is not None:
        err_id, err_str = zte_err
        is_perm = any(
            kw in err_str.lower()
            for kw in ("permission", "privilege", "authority", "no right", "user role")
        )
        return (
            {
                "page": page_id,
                "supported": False,
                "permission_denied": is_perm,
                "error_id": err_id,
                "error_str": err_str,
            },
            False,
            is_perm,
            None,
        )

    objects = parse_xml_objects(text)
    entry: dict[str, Any] = {
        "page": page_id,
        "supported": True,
        "objects": _summarize_objects(objects),
    }

    dhcp_enabled: bool | None = None
    if "dhcp" in tag.lower():
        dhcp_enabled = _detect_dhcp_enabled(objects, router_id=router_id, raw_xml=text, sess_token=sess_token)

    return entry, True, False, dhcp_enabled


async def discover_router(
    router_id: str,
    base_url: str,
    username: str,
    password: str,
    timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    """Perform a single-login read-only discovery pass and always log out cleanly."""
    report: dict[str, Any] = {
        "router_id": router_id,
        "base_url": base_url.rstrip("/"),
        "username": username,
        "discovered_at": datetime.now(timezone.utc).isoformat(),
        "auth_mode": "unknown",
        "login_succeeded": False,
        "detected_role": "unknown",
        "cur_right": None,
        "comm_conf": {},
        "dhcp_server_enabled": None,
        "menu_tree_pages": [],
        "menu_view_tags": {},
        "probed_tags": {},
        "errors": [],
    }

    sess_token: str | None = None
    async with httpx.AsyncClient(
        base_url=base_url.rstrip("/"),
        timeout=httpx.Timeout(timeout_seconds),
        verify=False,
        follow_redirects=True,
    ) as client:
        try:
            login_res = await zte_auth.login(
                client=client,
                username=username,
                password=password,
                router_id=router_id,
                check_common_lib=True,
            )
            sess_token = login_res.sess_token
            report["auth_mode"] = login_res.auth_mode
            report["login_succeeded"] = True
            report["cur_right"] = login_res.cur_right
            report["comm_conf"] = {
                k: login_res.comm_conf.get(k)
                for k in ("getEncode", "setEncode", "IntegCheck", "DHCPpage")
                if k in login_res.comm_conf
            }

            menu_pages = _extract_menu_pages(login_res.menu_tree_json)
            report["menu_tree_pages"] = menu_pages
            available_page_ids = {p["id"] for p in menu_pages}

            pages_to_probe = [p for p in TARGET_READONLY_PAGES if not available_page_ids or p in available_page_ids]
            if not pages_to_probe:
                pages_to_probe = list(TARGET_READONLY_PAGES)

            permission_denied_count = 0
            allowed_count = 0

            for page_id in pages_to_probe:
                try:
                    view_resp = await client.get(
                        "/",
                        params={"_type": "menuView", "_tag": page_id, "Menu3Location": "0"},
                        headers={"X-Requested-With": "XMLHttpRequest"},
                    )
                except httpx.RequestError as exc:
                    report["menu_view_tags"][page_id] = []
                    report["errors"].append({"page": page_id, "message": f"menuView request error: {exc}"})
                    continue

                if view_resp.status_code >= 400:
                    report["menu_view_tags"][page_id] = []
                    continue

                found_tags: list[str] = []
                for pattern in (_MENU_DATA_TAG_RE, _LUA_TAG_LITERAL_RE):
                    for match in pattern.finditer(view_resp.text):
                        lua_tag = match.group(1).strip()
                        if lua_tag and _is_safe_readonly_tag(lua_tag) and lua_tag not in found_tags:
                            found_tags.append(lua_tag)

                report["menu_view_tags"][page_id] = found_tags

                # Probe each tag IMMEDIATELY while this menuView is active
                for tag in found_tags:
                    entry, is_ok, is_perm, dhcp_enabled = await _probe_tag(
                        client=client,
                        tag=tag,
                        page_id=page_id,
                        router_id=router_id,
                        sess_token=sess_token,
                    )
                    report["probed_tags"][tag] = entry
                    if is_ok:
                        allowed_count += 1
                    if is_perm:
                        permission_denied_count += 1
                    if dhcp_enabled is not None and report["dhcp_server_enabled"] is None:
                        report["dhcp_server_enabled"] = dhcp_enabled

            if permission_denied_count > 0 and allowed_count <= 2:
                report["detected_role"] = "user"
            elif allowed_count > 0:
                report["detected_role"] = "admin"
            elif login_res.cur_right:
                report["detected_role"] = f"role_{login_res.cur_right}"

        except ZteHubError as exc:
            report["errors"].append(
                {
                    "code": exc.code.value,
                    "message": exc.message,
                    "retry_after_seconds": exc.retry_after_seconds,
                }
            )
            if exc.code == ErrorCode.PERMISSION_DENIED_USER_ROLE:
                report["detected_role"] = "user"
        finally:
            if report["login_succeeded"]:
                await zte_auth.logout(client, sess_token=sess_token, router_id=router_id)

    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only ZTE Lua _tag discovery tool (never mutates router state or writes secrets).",
    )
    parser.add_argument("--router-id", required=True, help="Logical router identifier (e.g. router-1)")
    parser.add_argument("--url", required=True, help="Router base URL (e.g. http://192.168.1.1)")
    parser.add_argument("--username", default=None, help="Router login username (default: env or admin)")
    parser.add_argument(
        "--password-env",
        default=None,
        help="Environment variable containing router password (prompts interactively if unset)",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Output JSON file path (default: data/discovery_<router_id>.json)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv_file()
    parser = _build_parser()
    args = parser.parse_args(argv)

    norm_id = args.router_id.upper().replace("-", "_")
    username = (
        args.username
        or os.environ.get(f"ZTE_USERNAME_{norm_id}")
        or os.environ.get(f"ZTE_{norm_id}_USERNAME")
        or "admin"
    )

    password = os.environ.get(args.password_env, "") if args.password_env else ""
    if not password:
        password = get_password(args.router_id) or ""
    if not password:
        if not sys.stdin.isatty():
            print(
                f"Missing password for '{args.router_id}'. Add ZTE_PASSWORD_{norm_id} to .env "
                f"or store via 'ztectl auth set {args.router_id}'.",
                file=sys.stderr,
            )
            return 2
        password = getpass.getpass(f"Password for {username}@{args.url}: ")

    report = asyncio.run(
        discover_router(
            router_id=args.router_id,
            base_url=args.url,
            username=username,
            password=password,
        )
    )

    out_path = Path(args.out) if args.out else get_data_dir() / f"discovery_{args.router_id}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote sanitized discovery report to {out_path}")
    return 0 if report["login_succeeded"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
