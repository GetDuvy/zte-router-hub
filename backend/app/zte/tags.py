"""Model-aware ZTE Lua WebUI _tag registry."""

from __future__ import annotations

from typing import Literal

from app.errors import ErrorCode, ZteHubError

RouterModel = Literal["F6600P", "F670L"]
LogicalModule = Literal[
    "status",
    "pon",
    "wifi",
    "devices",
    "dhcp",
    "wan",
    "mac_filter",
    "menu_tree",
]

# Maps normalized router model -> logical module -> ZTE Lua `_tag` name (or None if unsupported).
TAG_REGISTRY: dict[str, dict[str, str | None]] = {
    "F6600P": {
        "status": "status_homepage_lua.lua",
        "pon": "pon_optical_info_lua.lua",
        "wifi": "wlan_homepage_lua.lua",
        "devices": "accessdev_homepage_lua.lua",
        "dhcp": "dhcp4s_server_lua.lua",
        "wan": "wan_internet_lua.lua",
        "mac_filter": "firewall_homepage_lua.lua",
        "menu_tree": "menu_tree_lua.lua",
    },
    "F670L": {
        "status": "status_homepage_lua.lua",
        "pon": None,
        "wifi": "wlan_homepage_lua.lua",
        "devices": "accessdev_homepage_lua.lua",
        "dhcp": "dhcp4s_server_lua.lua",
        "wan": "wan_internet_lua.lua",
        "mac_filter": "firewall_homepage_lua.lua",
        "menu_tree": "menu_tree_lua.lua",
    },
}


# Logical module -> list of (menu_view_page, lua_tag, extra_params) verified on live F6600P / F670L
LIVE_MODULE_ENDPOINTS: dict[str, list[tuple[str, str, dict[str, str]]]] = {
    "status": [
        ("statusMgr", "devmgr_statusmgr_lua.lua", {}),
        ("localNetStatus", "status_lan_info_lua.lua", {}),
        ("localNetStatus", "wlan_wlanstatus_lua.lua", {}),
        ("ethWanStatus", "wan_internetstatus_lua.lua", {"TypeUplink": "2", "pageType": "1"}),
    ],
    "pon": [
        ("ponopticalinfo", "optical_info_lua.lua", {}),
    ],
    "wan": [
        ("ethWanStatus", "wan_internetstatus_lua.lua", {"TypeUplink": "2", "pageType": "1"}),
    ],
    "wifi": [
        ("wlanBasic", "wlan_wlanbasicadconf_lua.lua", {}),
        ("wlanBasic", "wlan_wlansssidconf_lua.lua", {}),
        ("wifibandsteer", "wlan_BandSteering_lua.lua", {}),
        ("localNetStatus", "wlan_wlanstatus_lua.lua", {}),
    ],
    "devices": [
        ("localNetStatus", "wlan_client_stat_lua.lua", {}),
        ("localNetStatus", "accessdev_landevs_lua.lua", {}),
    ],
    "dhcp": [
        ("lanMgrIpv4", "Localnet_LanMgrIpv4_DHCPBasicCfg_lua.lua", {}),
        ("lanMgrIpv4", "Localnet_LanMgrIpv4_DHCPHostInfo_lua.lua", {}),
        ("lanMgrIpv4", "Localnet_LanMgrIpv4_DHCPStaticRule_lua.lua", {}),
    ],
    "mac_filter": [
        ("wlanAdvanced", "wlan_macfilterrule_lua.lua", {}),
        ("filterCriteria", "firewall_macfilterv3_lua.lua", {}),
    ],
}


def get_live_endpoints(
    model: str,
    module: str,
    router_id: str | None = None,
) -> list[tuple[str, str, dict[str, str]]]:
    """Return live (menu_view_page, lua_tag, extra_params) endpoints for a module."""
    norm_model = normalize_model(model)
    if norm_model not in TAG_REGISTRY:
        raise ZteHubError(
            code=ErrorCode.UNSUPPORTED_TAG,
            message=f"Unsupported router model '{model}' for module '{module}'",
            status_code=501,
            router_id=router_id,
            details={"model": model, "module": module},
        )
    endpoints = LIVE_MODULE_ENDPOINTS.get(module)
    if not endpoints:
        raise ZteHubError(
            code=ErrorCode.UNSUPPORTED_TAG,
            message=f"Module '{module}' is not supported on router model '{norm_model}'",
            status_code=501,
            router_id=router_id,
            details={"model": norm_model, "module": module},
        )
    return endpoints


def normalize_model(model: str) -> str:
    """Normalize a router model identifier to uppercase."""
    return model.strip().upper()


def is_tag_supported(model: str, module: str) -> bool:
    """Return True if the given router model supports the requested logical module."""
    norm_model = normalize_model(model)
    model_tags = TAG_REGISTRY.get(norm_model)
    if model_tags is None:
        return False
    return model_tags.get(module) is not None


def list_supported_modules(model: str) -> list[str]:
    """Return all logical modules supported by the given router model."""
    norm_model = normalize_model(model)
    model_tags = TAG_REGISTRY.get(norm_model, {})
    return [module for module, tag in model_tags.items() if tag is not None]


def get_tag(model: str, module: str, router_id: str | None = None) -> str:
    """Resolve the ZTE Lua `_tag` for a model and logical module.

    Raises ZteHubError(ErrorCode.UNSUPPORTED_TAG) when the model or module is unsupported.
    """
    norm_model = normalize_model(model)
    model_tags = TAG_REGISTRY.get(norm_model)
    if model_tags is None:
        raise ZteHubError(
            code=ErrorCode.UNSUPPORTED_TAG,
            message=f"Unsupported router model '{model}' for module '{module}'",
            status_code=501,
            router_id=router_id,
            details={"model": model, "module": module},
        )

    if module not in model_tags or model_tags[module] is None:
        raise ZteHubError(
            code=ErrorCode.UNSUPPORTED_TAG,
            message=f"Module '{module}' is not supported on router model '{norm_model}'",
            status_code=501,
            router_id=router_id,
            details={"model": norm_model, "module": module},
        )

    tag = model_tags[module]
    assert tag is not None
    return tag
