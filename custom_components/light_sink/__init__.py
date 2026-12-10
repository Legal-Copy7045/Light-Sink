"""Light-Sink: local Bluetooth-mesh control of GE Cync light strips.

Talks to the Cync/Telink mesh through Home Assistant's own Bluetooth (local
adapters and ESPHome Bluetooth proxies). Adds its own light entities next to
whatever Cync integration is already installed; it never touches those.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import voluptuous as vol

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
import homeassistant.helpers.config_validation as cv

from . import protocol
from .const import (
    CONF_DEVICES,
    CONF_IDLE_TIMEOUT,
    CONF_MESH_NAME,
    CONF_MESH_PASSWORD,
    DEFAULT_IDLE_TIMEOUT,
    DEV_MAC,
    DEV_MESH_ID,
    DOMAIN,
    SERVICE_CAPTURE_REPORT,
    SERVICE_SPEED_TEST,
    SILENT_TEST_TARGET,
)
from .mesh import MeshError, MeshLink

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.LIGHT]


@dataclass
class LightSinkData:
    link: MeshLink
    devices: list[dict[str, Any]]


type LightSinkConfigEntry = ConfigEntry[LightSinkData]

SPEED_TEST_SCHEMA = vol.Schema(
    {
        vol.Optional("config_entry_id"): cv.string,
        vol.Optional("commands", default=50): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=500)
        ),
        vol.Optional("fresh_connection", default=True): cv.boolean,
    }
)


def _node_candidates(hass: HomeAssistant, macs: list[str]) -> list[tuple[str, int]]:
    """Known Cync nodes that an adapter or proxy can connect to now, strongest first."""
    heard: list[tuple[str, int]] = []
    for mac in macs:
        info = bluetooth.async_last_service_info(hass, mac, connectable=True)
        if info is not None:
            heard.append((mac, info.rssi))
    heard.sort(key=lambda item: item[1], reverse=True)
    return heard


async def async_setup_entry(hass: HomeAssistant, entry: LightSinkConfigEntry) -> bool:
    from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

    devices: list[dict[str, Any]] = entry.data[CONF_DEVICES]
    macs = sorted({d[DEV_MAC] for d in devices})
    link: MeshLink

    async def _connect(mac: str) -> Any:
        ble_device = bluetooth.async_ble_device_from_address(hass, mac, connectable=True)
        if ble_device is None:
            raise MeshError("node is no longer in range")
        return await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            "Light-Sink",
            disconnected_callback=lambda _client: link.on_disconnect(),
            max_attempts=3,
        )

    link = MeshLink(
        mesh_name=entry.data[CONF_MESH_NAME],
        mesh_password=entry.data[CONF_MESH_PASSWORD],
        candidates=lambda: _node_candidates(hass, macs),
        connect=_connect,
        idle_timeout=entry.options.get(CONF_IDLE_TIMEOUT, DEFAULT_IDLE_TIMEOUT),
    )
    entry.runtime_data = LightSinkData(link=link, devices=devices)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _register_services(hass)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: LightSinkConfigEntry) -> None:
    # Device selection may have changed, so rebuild the entities.
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: LightSinkConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.link.close()
    return unloaded


@callback
def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_SPEED_TEST):
        return

    async def _speed_test(call: ServiceCall) -> ServiceResponse:
        entry = _pick_entry(hass, call.data.get("config_entry_id"))
        data: LightSinkData = entry.runtime_data
        used = {d[DEV_MESH_ID] for d in data.devices}
        target = next(t for t in range(SILENT_TEST_TARGET, 0, -1) if t not in used)
        # Power-on commands to a mesh address no device holds: every node
        # relays them, none acts on them, so no light changes.
        commands = [protocol.power(target, True)] * call.data["commands"]
        try:
            result = await data.link.speed_test(
                commands, fresh_connection=call.data["fresh_connection"]
            )
        except MeshError as exc:
            raise HomeAssistantError(f"Speed test failed: {exc}") from exc
        result["silent_target"] = target
        _LOGGER.info("Light-Sink speed test: %s", {k: v for k, v in result.items() if k != "node"})
        return result

    async def _capture_report(call: ServiceCall) -> ServiceResponse:
        from pathlib import Path

        from . import capture

        dirs = [Path(hass.config.path("cync_lan_captures"))]
        try:
            from cync_lan.const import CYNC_MITM_LOG_DIR

            dirs.insert(0, Path(CYNC_MITM_LOG_DIR))
        except Exception:  # noqa: BLE001
            pass
        return await hass.async_add_executor_job(capture.scan, dirs)

    hass.services.async_register(
        DOMAIN,
        SERVICE_CAPTURE_REPORT,
        _capture_report,
        supports_response=SupportsResponse.ONLY,
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_SPEED_TEST,
        _speed_test,
        schema=SPEED_TEST_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )


def _pick_entry(hass: HomeAssistant, entry_id: str | None) -> LightSinkConfigEntry:
    entries = [
        e for e in hass.config_entries.async_loaded_entries(DOMAIN)
        if entry_id is None or e.entry_id == entry_id
    ]
    if not entries:
        raise HomeAssistantError("No loaded Light-Sink entry")
    return entries[0]
