"""Play a show across Light-Sink strips and any other Home Assistant lights.

Strips get only what changed each frame, over the shared Bluetooth link.
Other lights (e.g. Matter under-cabinet bars) get light.turn_on/turn_off with
no transition, fired without waiting so every zone changes together.

Afterwards every light is put back to a snapshot taken just before the show:
- other lights from their own state;
- strips from their "real" entity (the existing Cync integration's light for
  the same device, found by device name), falling back to Light-Sink's own
  last state. The snapshot must be taken first: the strips report their
  state to the Cync cloud, so that entity follows the show (seen on hardware)
  and reading it afterwards would "restore" the show's last frame.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_HS_COLOR,
    ATTR_RGB_COLOR,
    ATTR_XY_COLOR,
    ColorMode,
)
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN
from .mesh import MeshError
from .show import Frame, play
from .shows import SHOWS, Look, StripState, interleave, strip_commands

if TYPE_CHECKING:
    from . import LightSinkConfigEntry

_LOGGER = logging.getLogger(__name__)

DEFAULT_SEGMENTS = 21
FINAL_REPEATS = 2


class ShowRunner:
    def __init__(self, hass: HomeAssistant, entry: LightSinkConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def stop(self) -> None:
        if self.running:
            assert self._task
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def play(
        self,
        show: str,
        strips: list[str],
        lights: list[str],
        *,
        speed: float = 1.0,
        segment_counts: dict[str, int] | None = None,
        packet_gap: float = 0.05,
        restore: bool = True,
    ) -> dict[str, Any]:
        if self.running:
            raise HomeAssistantError("A Light-Sink show is already playing")
        if show not in SHOWS:
            raise HomeAssistantError(f"Unknown show {show!r}; known: {', '.join(SHOWS)}")
        mesh_ids = self._mesh_ids(strips)
        counts = {s: int((segment_counts or {}).get(s, DEFAULT_SEGMENTS)) for s in strips}
        frames = SHOWS[show](counts, lights, speed=speed)
        self._task = asyncio.current_task()
        try:
            return await self._play(frames, strips, lights, mesh_ids, counts, packet_gap, restore)
        finally:
            self._task = None

    async def _play(
        self,
        frames: list[Frame],
        strips: list[str],
        lights: list[str],
        mesh_ids: dict[str, int],
        counts: dict[str, int],
        packet_gap: float,
        restore: bool,
    ) -> dict[str, Any]:
        link = self.entry.runtime_data.link
        snapshot = {e: self.hass.states.get(e) for e in lights}
        strip_snapshot = {s: self._source_state(s) for s in strips}
        strip_state = {s: StripState() for s in strips}
        light_last: dict[str, Look] = {}

        # Connect before the clock starts, so the first frame isn't late.
        try:
            await link.connect()
        except MeshError as exc:
            raise HomeAssistantError(f"Could not reach the Cync mesh: {exc}") from exc

        async def apply(frame: Frame, repeat: int = 1) -> None:
            for light in lights:
                look = frame.zones.get(light)
                if look is not None and (look != light_last.get(light) or repeat > 1):
                    light_last[light] = look
                    self._set_light(light, look)
            per_strip = [
                strip_commands(mesh_ids[s], counts[s], strip_state[s], frame.zones[s])
                for s in strips
                if s in frame.zones
            ]
            cmds = interleave(per_strip)
            if cmds:
                await link.send(cmds, pace=packet_gap)

        started = time.monotonic()
        report = None
        try:
            report = await play(frames, apply)
            # The mesh drops the odd packet: resend the final look in full.
            final = frames[-1]
            for _ in range(FINAL_REPEATS):
                for s in strips:
                    strip_state[s] = StripState()
                await apply(final, repeat=2)
        finally:
            if restore:
                await self._restore(strips, lights, snapshot, strip_snapshot)
        return {
            "frames": len(frames),
            "sent": report.sent if report else 0,
            "skipped": report.skipped if report else 0,
            "max_late_ms": round(report.max_late * 1000) if report else None,
            "seconds": round(time.monotonic() - started, 2),
        }

    # ------------------------------------------------------------- helpers

    def _mesh_ids(self, strips: list[str]) -> dict[str, int]:
        reg = er.async_get(self.hass)
        out: dict[str, int] = {}
        for entity_id in strips:
            ent = reg.async_get(entity_id)
            if ent is None or ent.platform != DOMAIN or ent.config_entry_id != self.entry.entry_id:
                raise HomeAssistantError(f"{entity_id} is not a Light-Sink strip")
            out[entity_id] = int(str(ent.unique_id).rsplit("-", 1)[1])
        return out

    def _set_light(self, entity_id: str, look: Look) -> None:
        if not look.on:
            data: dict[str, Any] = {"entity_id": entity_id, "transition": 0}
            self.hass.async_create_task(
                self.hass.services.async_call("light", "turn_off", data, blocking=False)
            )
            return
        data = {"entity_id": entity_id, "transition": 0, ATTR_BRIGHTNESS: look.brightness}
        if look.rgb is not None:
            data[ATTR_RGB_COLOR] = list(look.rgb)
        self.hass.async_create_task(
            self.hass.services.async_call("light", "turn_on", data, blocking=False)
        )

    async def _restore(
        self,
        strips: list[str],
        lights: list[str],
        snapshot: dict[str, State | None],
        strip_snapshot: dict[str, State | None],
    ) -> None:
        for entity_id in lights:
            state = snapshot.get(entity_id)
            if state is not None:
                await self._restore_light(entity_id, state)
        entities = self.entry.runtime_data.entities
        for entity_id in strips:
            entity = entities.get(entity_id)
            if entity is None:
                continue
            try:
                await entity.async_restore_from(strip_snapshot.get(entity_id))
            except HomeAssistantError as exc:
                _LOGGER.warning("Could not restore %s after the show: %s", entity_id, exc)

    async def _restore_light(self, entity_id: str, state: State) -> None:
        if state.state != STATE_ON:
            data: dict[str, Any] = {"entity_id": entity_id, "transition": 0}
            await self.hass.services.async_call("light", "turn_off", data, blocking=True)
            return
        await self.hass.services.async_call(
            "light", "turn_on", {"entity_id": entity_id, "transition": 0, **light_attrs(state)}, blocking=True
        )

    def _source_state(self, entity_id: str) -> State | None:
        """The existing (non Light-Sink) light for the same physical strip."""
        ent_reg = er.async_get(self.hass)
        dev_reg = dr.async_get(self.hass)
        ent = ent_reg.async_get(entity_id)
        device = dev_reg.async_get(ent.device_id) if ent and ent.device_id else None
        if device is None or not device.name:
            return None
        name = device.name.removesuffix(" (Light-Sink)").casefold()
        best: State | None = None
        for other in ent_reg.entities.values():
            if other.domain != "light" or other.platform == DOMAIN or not other.device_id:
                continue
            other_dev = dev_reg.async_get(other.device_id)
            if other_dev is None or (other_dev.name_by_user or other_dev.name or "").casefold() != name:
                continue
            state = self.hass.states.get(other.entity_id)
            if state is None:
                continue
            if other.platform == "cync":
                return state
            best = best or state
        return best


def light_attrs(state: State) -> dict[str, Any]:
    """Service data that recreates a light's colour and brightness."""
    attrs = state.attributes
    data: dict[str, Any] = {}
    if attrs.get(ATTR_BRIGHTNESS) is not None:
        data[ATTR_BRIGHTNESS] = attrs[ATTR_BRIGHTNESS]
    mode = attrs.get(ATTR_COLOR_MODE)
    if mode == ColorMode.COLOR_TEMP and attrs.get(ATTR_COLOR_TEMP_KELVIN):
        data[ATTR_COLOR_TEMP_KELVIN] = attrs[ATTR_COLOR_TEMP_KELVIN]
    elif mode == ColorMode.HS and attrs.get(ATTR_HS_COLOR):
        data[ATTR_HS_COLOR] = list(attrs[ATTR_HS_COLOR])
    elif mode == ColorMode.XY and attrs.get(ATTR_XY_COLOR):
        data[ATTR_XY_COLOR] = list(attrs[ATTR_XY_COLOR])
    elif attrs.get(ATTR_RGB_COLOR):
        data[ATTR_RGB_COLOR] = list(attrs[ATTR_RGB_COLOR])
    return data

