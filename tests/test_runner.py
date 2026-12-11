"""A whole show in Home Assistant, with the Bluetooth link mocked."""

from unittest.mock import AsyncMock, patch

from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.light_sink import protocol
from custom_components.light_sink.const import DOMAIN

from .test_init import ENTITY, entry, loaded  # noqa: F401 - fixtures

BAR = "light.bar_one"
SOURCE = "light.left_strip_cloud"


async def _instant(*_a, **_k):
    return None


async def test_show_plays_and_restores(hass: HomeAssistant, loaded):  # noqa: F811
    link = loaded.runtime_data.link
    link.connect = AsyncMock()
    turn_on = async_mock_service(hass, "light", "turn_on")
    turn_off = async_mock_service(hass, "light", "turn_off")

    # A bar that is warm white before the show
    hass.states.async_set(BAR, "on", {"color_mode": "color_temp", "color_temp_kelvin": 3000, "brightness": 200})
    # The strip's "real" entity from another integration, on the same-named device
    other = MockConfigEntry(domain="cync")
    other.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("cync", "x")}, name="Left Strip"
    )
    er.async_get(hass).async_get_or_create(
        "light", "cync", "x", device_id=dev.id, suggested_object_id="left_strip_cloud"
    )
    hass.states.async_set(SOURCE, "on", {"color_mode": "color_temp", "color_temp_kelvin": 4000, "brightness": 128})

    # The strip reports the show to the cloud, so its "real" entity follows
    # the show; restoring must use the state from before the show.
    async def follow_show(*_a, **_k):
        hass.states.async_set(SOURCE, "on", {"color_mode": "rgb", "rgb_color": [255, 150, 0], "brightness": 255})
        return 1

    link.send.side_effect = follow_show
    # (the mocked light services don't change state, so the bar's state stays at its
    # pre-show value and the restore check passes first time)
    with patch("custom_components.light_sink.show.asyncio.sleep", _instant), patch(
        "custom_components.light_sink.runner.asyncio.sleep", _instant
    ), patch("custom_components.light_sink.runner.SETTLE_SECONDS", 0):
        result = await hass.services.async_call(
            DOMAIN, "play_show",
            {"strips": [ENTITY], "lights": [BAR], "segment_counts": {ENTITY: 6}, "speed": 3},
            blocking=True, return_response=True,
        )
    await hass.async_block_till_done()

    assert result["frames"] > 30 and result["sent"] + result["skipped"] == result["frames"]
    link.connect.assert_awaited_once()
    sent = [c for call in link.send.await_args_list for c in call.args[0]]
    assert protocol.rgb(12, 255, 0, 0) in sent  # strobe
    assert protocol.segment_count(12, 6) in sent  # chase set-up
    # restored to the cloud entity's state: 4000 K at half brightness, sent twice
    tail = sent[-6:]
    assert tail.count(protocol.colour_temp(12, 4000)) == 2 and tail.count(protocol.brightness(12, 50)) == 2
    # the bar flashed red, changed at most twice a second, and ended back at its snapshot
    bar_calls = [c for c in [*turn_on, *turn_off] if c.data.get("entity_id") == BAR]
    assert len(bar_calls) < result["frames"]
    assert any(c.data.get("rgb_color") == [255, 0, 0] for c in turn_on)
    assert turn_off
    last = turn_on[-1].data
    assert last["entity_id"] == BAR and last["color_temp_kelvin"] == 3000 and last["brightness"] == 200
    state = hass.states.get(ENTITY)
    assert state.state == "on" and state.attributes["color_temp_kelvin"] == 4000


async def test_unknown_strip_is_refused(hass: HomeAssistant, loaded):  # noqa: F811
    import pytest
    from homeassistant.exceptions import HomeAssistantError

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "play_show", {"strips": ["light.not_ours"]}, blocking=True)


def test_matches():
    from homeassistant.core import State

    from custom_components.light_sink.runner import matches

    want = State("light.x", "on", {"color_mode": "color_temp", "color_temp_kelvin": 3003, "brightness": 255})
    assert matches(State("light.x", "on", {"color_mode": "color_temp", "color_temp_kelvin": 3000, "brightness": 253}), want)
    assert not matches(State("light.x", "on", {"color_mode": "hs", "brightness": 40}), want)
    assert not matches(State("light.x", "off", {}), want)
    assert matches(State("light.x", "off", {}), State("light.x", "off", {}))


async def test_matching_cync_group_gets_one_message(hass: HomeAssistant):
    """Two strips that form a Cync group: identical looks go out once, to the group."""
    from custom_components.light_sink.const import DOMAIN as D

    devices = [
        {"mesh_id": 7, "name": "Right Strip", "mac": "AA:BB:CC:00:00:02", "device_type": 72, "firmware": "1"},
        {"mesh_id": 12, "name": "Left Strip", "mac": "AA:BB:CC:00:00:01", "device_type": 72, "firmware": "1"},
    ]
    group_entry = MockConfigEntry(
        domain=D,
        unique_id="123456789",
        data={
            "home_id": "123456789", "home_name": "Test Home", "mesh_name": "ABCDEF012345",
            "mesh_password": "424242", "devices": devices, "selected_devices": [7, 12],
            "groups": [{"address": 32769, "name": "Tops", "mesh_ids": [7, 12]}],
        },
    )
    group_entry.add_to_hass(hass)
    with patch("homeassistant.components.bluetooth.async_setup", return_value=True), patch(
        "homeassistant.components.bluetooth_adapters.async_setup", return_value=True
    ):
        hass.config.components.update({"bluetooth", "bluetooth_adapters"})
        assert await hass.config_entries.async_setup(group_entry.entry_id)
        await hass.async_block_till_done()
    link = group_entry.runtime_data.link
    link.send = AsyncMock(return_value=1)
    link.connect = AsyncMock()

    result = await hass.services.async_call(
        D, "play_show",
        {"show": "penguins_goal_solid", "strips": ["light.left_strip_light_sink", "light.right_strip_light_sink"],
         "speed": 3, "restore": False},
        blocking=True, return_response=True,
    )
    assert result["group"] == 32769
    first = link.send.await_args_list[0].args[0]
    # strobe frame 1: power, colour, brightness to the group, sent twice
    assert first == [protocol.power(32769, True), protocol.rgb(32769, 255, 0, 0), protocol.brightness(32769, 100)] * 2
    targets = {c.target for call in link.send.await_args_list for c in call.args[0]}
    assert targets == {32769, 7, 12}  # group for shared looks, each strip for the alternating part
