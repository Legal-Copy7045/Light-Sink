"""Light entities for Cync strips, controlled over the Bluetooth mesh.

The mesh sends no acknowledgement and Light-Sink does not subscribe to
status reports (that can drop the link on some firmware), so state is
assumed: it is whatever Light-Sink last sent, restored across restarts.
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import LightSinkConfigEntry
from . import protocol
from .const import (
    CONF_HOME_ID,
    CONF_SELECTED,
    DEV_FIRMWARE,
    DEV_MESH_ID,
    DEV_NAME,
    DEV_TYPE,
    DOMAIN,
    MAX_KELVIN,
    MIN_KELVIN,
    SERVICE_SEND_RAW,
    SERVICE_SET_SEGMENTS,
)
from .mesh import MeshError, MeshLink
from .models import model_name

_LOGGER = logging.getLogger(__name__)

SET_SEGMENTS_SCHEMA = {
    vol.Required("colors"): vol.All(cv.ensure_list, [vol.Any(cv.string, [vol.Coerce(int)])]),
    vol.Optional("start", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=120)),
    vol.Optional("segment_count"): vol.All(vol.Coerce(int), vol.Range(min=1, max=120)),
    vol.Optional("gradient"): cv.boolean,
    vol.Optional("repeats", default=2): vol.All(vol.Coerce(int), vol.Range(min=1, max=5)),
    vol.Optional("delay", default=0.4): vol.All(vol.Coerce(float), vol.Range(min=0, max=2)),
}


SEND_RAW_SCHEMA = {
    vol.Required("messages"): vol.All(
        cv.ensure_list,
        [vol.Schema({vol.Required("opcode"): vol.Any(cv.string, vol.Coerce(int)), vol.Optional("data", default=""): vol.Any(cv.string, [vol.Coerce(int)])})],
        vol.Length(min=1, max=64),
    ),
    vol.Optional("delay", default=0.0): vol.All(vol.Coerce(float), vol.Range(min=0, max=5)),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LightSinkConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    data = entry.runtime_data
    selected = set(entry.options.get(CONF_SELECTED, entry.data.get(CONF_SELECTED, [])))
    async_add_entities(
        CyncMeshLight(data.link, entry.data[CONF_HOME_ID], device, data.entities)
        for device in data.devices
        if device[DEV_MESH_ID] in selected
    )

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        SERVICE_SET_SEGMENTS, SET_SEGMENTS_SCHEMA, "async_set_segments"
    )
    platform.async_register_entity_service(
        SERVICE_SEND_RAW, SEND_RAW_SCHEMA, "async_send_raw"
    )


class CyncMeshLight(LightEntity, RestoreEntity):
    """One Cync light (or strip) reached through the shared mesh link."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_assumed_state = True
    _attr_should_poll = False
    _attr_supported_color_modes = {ColorMode.COLOR_TEMP, ColorMode.RGB}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_min_color_temp_kelvin = MIN_KELVIN
    _attr_max_color_temp_kelvin = MAX_KELVIN
    _attr_effect_list = list(protocol.EFFECT_LABELS)

    def __init__(
        self,
        link: MeshLink,
        home_id: str,
        device: dict[str, Any],
        registry: dict[str, Any] | None = None,
    ) -> None:
        self._link = link
        self._registry = registry if registry is not None else {}
        self._mesh_id: int = device[DEV_MESH_ID]
        self._attr_unique_id = f"{home_id}-{self._mesh_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            name=f"{device[DEV_NAME]} (Light-Sink)",
            manufacturer="GE Lighting (Cync)",
            model=model_name(device[DEV_TYPE]),
            sw_version=device.get(DEV_FIRMWARE) or None,
        )
        self._attr_is_on = None
        self._attr_brightness = None
        self._attr_color_mode = ColorMode.RGB
        self._attr_rgb_color = None
        self._attr_color_temp_kelvin = None
        self._attr_effect = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._registry[self.entity_id] = self
        self.async_on_remove(lambda: self._registry.pop(self.entity_id, None))
        last = await self.async_get_last_state()
        if last is None:
            return
        self._attr_is_on = last.state == STATE_ON
        attrs = last.attributes
        self._attr_brightness = attrs.get(ATTR_BRIGHTNESS)
        if attrs.get(ATTR_RGB_COLOR) and attrs.get("color_mode") == ColorMode.RGB:
            self._attr_rgb_color = tuple(attrs[ATTR_RGB_COLOR])
            self._attr_color_mode = ColorMode.RGB
        elif attrs.get(ATTR_COLOR_TEMP_KELVIN):
            self._attr_color_temp_kelvin = attrs[ATTR_COLOR_TEMP_KELVIN]
            self._attr_color_mode = ColorMode.COLOR_TEMP
        if attrs.get(ATTR_EFFECT) in protocol.EFFECT_LABELS:
            self._attr_effect = attrs[ATTR_EFFECT]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"mesh_id": self._mesh_id}

    async def _send(self, commands: list[protocol.Command]) -> None:
        try:
            await self._link.send(commands)
        except MeshError as exc:
            raise HomeAssistantError(f"{self.entity_id}: {exc}") from exc

    async def async_turn_on(self, **kwargs: Any) -> None:
        target = self._mesh_id
        cmds: list[protocol.Command] = []
        if self._attr_is_on is not True or not kwargs:
            cmds.append(protocol.power(target, True))

        if (name := kwargs.get(ATTR_EFFECT)) is not None:
            key = protocol.effect_key(name)
            if key is None:
                raise HomeAssistantError(f"Unknown effect: {name}")
            cmds.append(protocol.effect(target, key))
            self._attr_effect = protocol.effect_label(key)

        if (colour := kwargs.get(ATTR_RGB_COLOR)) is not None:
            cmds.append(protocol.rgb(target, *colour))
            self._attr_rgb_color = tuple(colour)
            self._attr_color_mode = ColorMode.RGB
            self._attr_effect = None
        elif (kelvin := kwargs.get(ATTR_COLOR_TEMP_KELVIN)) is not None:
            cmds.append(protocol.colour_temp(target, kelvin))
            self._attr_color_temp_kelvin = kelvin
            self._attr_color_mode = ColorMode.COLOR_TEMP
            self._attr_effect = None

        if (level := kwargs.get(ATTR_BRIGHTNESS)) is not None:
            cmds.append(protocol.brightness(target, protocol.ha_to_percent(level)))
            self._attr_brightness = level

        await self._send(cmds)
        self._attr_is_on = True
        if self._attr_brightness is None:
            self._attr_brightness = 255
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._send([protocol.power(self._mesh_id, False)])
        self._attr_is_on = False
        self.async_write_ha_state()

    async def async_set_segments(
        self,
        colors: list[Any],
        start: int = 1,
        segment_count: int | None = None,
        gradient: bool | None = None,
        repeats: int = 2,
        delay: float = 0.4,
    ) -> None:
        """Per-segment colours.

        Confirmed on a 21-segment strip. Packets are paced (`delay` seconds
        apart) and the whole set is sent `repeats` times, because the mesh
        drops back-to-back packets and occasionally single ones.
        """
        try:
            parsed = [protocol.parse_colour(c) for c in colors]
            cmds: list[protocol.Command] = []
            if segment_count is not None:
                cmds.append(protocol.segment_count(self._mesh_id, segment_count))
            if gradient is not None:
                cmds.append(protocol.gradient_mode(self._mesh_id, gradient))
            cmds.extend(protocol.segments(self._mesh_id, parsed, start=start))
            cmds = protocol.with_repeats(cmds, repeats)
        except ValueError as exc:
            raise HomeAssistantError(str(exc)) from exc
        try:
            await self._link.send(cmds, pace=delay)
        except MeshError as exc:
            raise HomeAssistantError(f"{self.entity_id}: {exc}") from exc
        self._attr_effect = None
        self.async_write_ha_state()

    async def async_send_raw(self, messages: list[dict[str, Any]], delay: float = 0.0) -> None:
        """Testing aid: send raw mesh commands to this light (light opcodes only)."""
        try:
            cmds = [protocol.raw(self._mesh_id, m["opcode"], m.get("data", "")) for m in messages]
        except (ValueError, TypeError) as exc:
            raise HomeAssistantError(str(exc)) from exc
        for cmd in cmds:
            _LOGGER.info("%s raw: op 0x%02X data %s", self.entity_id, cmd.opcode, cmd.data.hex(" "))
        try:
            await self._link.send(cmds, pace=delay)
        except MeshError as exc:
            raise HomeAssistantError(f"{self.entity_id}: {exc}") from exc

    async def async_restore_from(self, source: State | None, repeats: int = 2) -> None:
        """Put the strip back after a show, to match `source` (the strip's real entity).

        Without a source, re-sends this entity's own last state. Everything is
        sent `repeats` times because the mesh occasionally drops a packet.
        """
        target = self._mesh_id
        if source is not None:
            on = source.state == STATE_ON
            attrs = source.attributes
            brightness = attrs.get(ATTR_BRIGHTNESS)
            kelvin = attrs.get(ATTR_COLOR_TEMP_KELVIN) if attrs.get("color_mode") == ColorMode.COLOR_TEMP else None
            colour = None if kelvin else _rgb_of(attrs)
        else:
            on = self._attr_is_on is not False
            brightness = self._attr_brightness
            kelvin = self._attr_color_temp_kelvin if self._attr_color_mode == ColorMode.COLOR_TEMP else None
            colour = None if kelvin else self._attr_rgb_color
        if not on:
            cmds = [protocol.power(target, False)]
        else:
            cmds = [protocol.power(target, True)]
            if kelvin:
                cmds.append(protocol.colour_temp(target, kelvin))
            elif colour:
                cmds.append(protocol.rgb(target, *colour))
            else:
                cmds.append(protocol.colour_temp(target, 4000))
            cmds.append(protocol.brightness(target, protocol.ha_to_percent(brightness or 255)))
        try:
            await self._link.send(protocol.with_repeats(cmds, repeats), pace=0.15)
        except MeshError as exc:
            raise HomeAssistantError(f"{self.entity_id}: {exc}") from exc
        self._attr_is_on = on
        if on:
            self._attr_brightness = brightness or 255
            self._attr_effect = None
            if kelvin:
                self._attr_color_mode, self._attr_color_temp_kelvin = ColorMode.COLOR_TEMP, kelvin
            elif colour:
                self._attr_color_mode, self._attr_rgb_color = ColorMode.RGB, tuple(colour)
        self.async_write_ha_state()


def _rgb_of(attrs: Any) -> tuple[int, int, int] | None:
    from homeassistant.util import color as color_util

    if attrs.get(ATTR_RGB_COLOR):
        return tuple(int(c) for c in attrs[ATTR_RGB_COLOR][:3])
    if attrs.get("hs_color"):
        h, s = attrs["hs_color"]
        return color_util.color_hs_to_RGB(h, s)
    if attrs.get("xy_color"):
        x, y = attrs["xy_color"]
        return color_util.color_xy_to_RGB(x, y)
    return None
