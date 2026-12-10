"""Cync device-type lookups, from cync-lan's model table."""

from __future__ import annotations

from typing import Any

try:  # imported at load time (in HA's executor), not inside the event loop
    from cync_lan.metadata.model_info import device_type_map as _TYPES
except Exception:  # noqa: BLE001 - the table is a nicety, not a requirement
    _TYPES = {}


def _table() -> dict[int, Any]:
    return _TYPES


def model_name(device_type: int) -> str:
    info = _table().get(int(device_type))
    if info is None or not getattr(info, "model_name", None):
        return f"Cync device type {device_type}"
    return str(info.model_name)


def is_colour_light(device_type: int) -> bool:
    info = _table().get(int(device_type))
    caps = getattr(info, "capabilities", None)
    return bool(caps is not None and getattr(caps, "color", False))


def is_strip(device_type: int) -> bool:
    return "strip" in model_name(device_type).casefold()


def default_selection(devices: list[dict[str, Any]]) -> list[int]:
    """Strips if the home has any, otherwise every colour light."""
    from .const import DEV_MESH_ID, DEV_TYPE

    strips = [d[DEV_MESH_ID] for d in devices if is_strip(d[DEV_TYPE])]
    if strips:
        return strips
    return [d[DEV_MESH_ID] for d in devices if is_colour_light(d[DEV_TYPE])]
