"""Setup, light entities and the speed-test service, with the mesh link mocked."""

from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.light_sink import protocol
from custom_components.light_sink.const import DOMAIN

DEVICES = [
    {"mesh_id": 7, "name": "Right Strip", "mac": "AA:BB:CC:00:00:02", "device_type": 72, "firmware": "1"},
    {"mesh_id": 12, "name": "Left Strip", "mac": "AA:BB:CC:00:00:01", "device_type": 72, "firmware": "1"},
]
ENTITY = "light.left_strip_light_sink"


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="123456789",
        data={
            "home_id": "123456789",
            "home_name": "Test Home",
            "mesh_name": "ABCDEF012345",
            "mesh_password": "424242",
            "devices": DEVICES,
            "selected_devices": [12],
        },
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def loaded(hass: HomeAssistant, entry):
    with patch("homeassistant.components.bluetooth.async_setup", return_value=True), patch(
        "homeassistant.components.bluetooth_adapters.async_setup", return_value=True
    ):
        hass.config.components.add("bluetooth")
        hass.config.components.add("bluetooth_adapters")
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    link = entry.runtime_data.link
    link.send = AsyncMock(return_value=1)
    return entry


def sent(link):
    return [c for call in link.send.await_args_list for c in call.args[0]]


async def test_only_selected_lights_get_new_entities(hass: HomeAssistant, loaded):
    reg = er.async_get(hass)
    ids = [e.entity_id for e in er.async_entries_for_config_entry(reg, loaded.entry_id)]
    assert ids == [ENTITY]
    state = hass.states.get(ENTITY)
    assert state.attributes["assumed_state"] is True
    assert "Rainbow" in state.attributes["effect_list"]
    assert "Music: Spectrum" in state.attributes["effect_list"]


async def test_turn_on_with_colour_and_brightness(hass: HomeAssistant, loaded):
    await hass.services.async_call(
        "light", "turn_on",
        {"entity_id": ENTITY, "rgb_color": [255, 0, 0], "brightness": 128},
        blocking=True,
    )
    assert sent(loaded.runtime_data.link) == [
        protocol.power(12, True), protocol.rgb(12, 255, 0, 0), protocol.brightness(12, 50)
    ]
    state = hass.states.get(ENTITY)
    assert state.state == "on" and state.attributes["rgb_color"] == (255, 0, 0)


async def test_effect_and_off(hass: HomeAssistant, loaded):
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": ENTITY, "effect": "Music: Spectrum"}, blocking=True
    )
    await hass.services.async_call("light", "turn_off", {"entity_id": ENTITY}, blocking=True)
    assert sent(loaded.runtime_data.link) == [
        protocol.power(12, True), protocol.effect(12, "music_spectrum"), protocol.power(12, False)
    ]
    assert hass.states.get(ENTITY).state == "off"


async def test_set_segments_service(hass: HomeAssistant, loaded):
    await hass.services.async_call(
        DOMAIN, "set_segments",
        {"entity_id": ENTITY, "colors": ["#ff0000", [0, 0, 0], "#ffb81c"], "segment_count": 3},
        blocking=True,
    )
    once = [protocol.segment_count(12, 3), *protocol.segments(12, [(255, 0, 0), (0, 0, 0), (255, 184, 28)])]
    assert sent(loaded.runtime_data.link) == once * 2
    assert loaded.runtime_data.link.send.await_args.kwargs["pace"] == 0.4


async def test_speed_test_uses_an_unused_address(hass: HomeAssistant, loaded):
    link = loaded.runtime_data.link
    link.speed_test = AsyncMock(return_value={"commands": 5, "node": "AA:BB:CC:00:00:01"})
    result = await hass.services.async_call(
        DOMAIN, "speed_test", {"commands": 5}, blocking=True, return_response=True
    )
    cmds = link.speed_test.await_args.args[0]
    assert len(cmds) == 5 and all(c.target == 999 for c in cmds)
    assert result["silent_target"] == 999


async def test_unload_closes_link(hass: HomeAssistant, loaded):
    link = loaded.runtime_data.link
    with patch.object(link, "close", AsyncMock()) as close:
        assert await hass.config_entries.async_unload(loaded.entry_id)
    close.assert_awaited_once()


async def test_diagnostics_hide_credentials(hass: HomeAssistant, loaded):
    from custom_components.light_sink.diagnostics import async_get_config_entry_diagnostics

    diag = await async_get_config_entry_diagnostics(hass, loaded)
    text = repr(diag)
    assert "ABCDEF012345" not in text and "424242" not in text and "AA:BB:CC" not in text


async def test_send_raw_service(hass: HomeAssistant, loaded):
    await hass.services.async_call(
        DOMAIN, "send_raw",
        {"entity_id": ENTITY, "messages": [{"opcode": "F7", "data": "4E FF 04"}, {"opcode": "E2", "data": [7, 4, 3, 0]}]},
        blocking=True,
    )
    assert sent(loaded.runtime_data.link) == [
        protocol.Command(12, 0xF7, b"\x4e\xff\x04"), protocol.Command(12, 0xE2, bytes([7, 4, 3, 0]))
    ]


async def test_send_raw_refuses_wifi_opcode(hass: HomeAssistant, loaded):
    from homeassistant.exceptions import HomeAssistantError

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN, "send_raw", {"entity_id": ENTITY, "messages": [{"opcode": "F6", "data": "00"}]}, blocking=True
        )
    loaded.runtime_data.link.send.assert_not_awaited()
