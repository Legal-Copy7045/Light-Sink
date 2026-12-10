"""Diagnostics with the mesh credentials and device addresses removed."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import LightSinkConfigEntry
from .const import CONF_HOME_ID, CONF_HOME_NAME, CONF_MESH_NAME, CONF_MESH_PASSWORD, DEV_MAC

TO_REDACT = {CONF_MESH_NAME, CONF_MESH_PASSWORD, CONF_HOME_ID, CONF_HOME_NAME, DEV_MAC, "node"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: LightSinkConfigEntry
) -> dict[str, Any]:
    link = entry.runtime_data.link
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "link": async_redact_data(
            {"connected": link.connected, **asdict(link.stats)}, TO_REDACT
        ),
    }
