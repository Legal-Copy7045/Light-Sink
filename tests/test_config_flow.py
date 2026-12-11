"""Config flow, with the Cync cloud replaced by synthetic answers."""

from unittest.mock import AsyncMock, patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.light_sink.cloud import CyncAuthError
from custom_components.light_sink.const import DOMAIN

from .test_cloud import HOME, PROPERTIES

CLOUD = "custom_components.light_sink.config_flow.CyncCloud"


def fake_cloud(homes=None):
    cloud = AsyncMock()
    cloud.homes.return_value = homes if homes is not None else [HOME]
    cloud.home_properties.return_value = PROPERTIES
    return cloud


async def start(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})


async def test_full_flow_stores_mesh_credentials_not_password(hass: HomeAssistant):
    cloud = fake_cloud()
    with patch(CLOUD, return_value=cloud), patch(
        "custom_components.light_sink.async_setup_entry", return_value=True
    ):
        result = await start(hass)
        assert result["step_id"] == "user"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "someone@example.invalid", "password": "pw-synthetic"}
        )
        cloud.request_code.assert_awaited_once_with("someone@example.invalid")
        assert result["step_id"] == "code"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "012345"})
        cloud.login.assert_awaited_once_with("someone@example.invalid", "pw-synthetic", "012345")
        assert result["step_id"] == "devices"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"selected_devices": ["12"]}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data["mesh_name"] == "ABCDEF012345" and data["mesh_password"] == "424242"
    assert data["selected_devices"] == [12]
    assert [d["mesh_id"] for d in data["devices"]] == [7, 12]
    flat = repr(data)
    assert "pw-synthetic" not in flat and "someone@example.invalid" not in flat


async def test_wrong_code_shows_what_cync_said(hass: HomeAssistant):
    cloud = fake_cloud()
    cloud.login.side_effect = CyncAuthError("code error (4041011)")
    with patch(CLOUD, return_value=cloud):
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "a@example.invalid", "password": "x"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "1"})
    assert result["step_id"] == "code" and result["errors"] == {"base": "code_rejected"}
    assert result["description_placeholders"]["reason"] == "Cync said: code error (4041011)"


async def test_wrong_password_goes_back_to_the_password(hass: HomeAssistant):
    cloud = fake_cloud()
    cloud.login.side_effect = CyncAuthError("password error (4001007)", password_wrong=True)
    with patch(CLOUD, return_value=cloud):
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "a@example.invalid", "password": "x"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "1"})
    assert result["step_id"] == "user" and result["errors"] == {"base": "invalid_password"}


async def test_pasted_code_is_cleaned(hass: HomeAssistant):
    cloud = fake_cloud()
    with patch(CLOUD, return_value=cloud):
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "a@example.invalid", "password": "x"}
        )
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"code": "\u200b 012\u00a0345\n"}
        )
    cloud.login.assert_awaited_once_with("a@example.invalid", "x", "012345")


async def test_choose_between_homes(hass: HomeAssistant):
    other = {**HOME, "id": 987654321, "name": "Other"}
    cloud = fake_cloud(homes=[HOME, other])
    with patch(CLOUD, return_value=cloud):
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "a@example.invalid", "password": "x"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "1"})
        assert result["step_id"] == "home"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"home": "987654321"})
    assert result["step_id"] == "devices"
    cloud.home_properties.assert_awaited_once_with(other)


async def test_no_homes_aborts(hass: HomeAssistant):
    with patch(CLOUD, return_value=fake_cloud(homes=[])):
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "a@example.invalid", "password": "x"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "1"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "no_homes"


async def test_reconfigure_refreshes_devices_and_groups(hass: HomeAssistant):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="123456789",
        data={"home_id": "123456789", "home_name": "Test Home", "mesh_name": "old", "mesh_password": "old",
              "devices": [], "groups": [], "selected_devices": [12]},
    )
    entry.add_to_hass(hass)
    cloud = fake_cloud()
    with patch(CLOUD, return_value=cloud), patch(
        "custom_components.light_sink.async_setup_entry", return_value=True
    ):
        result = await entry.start_reconfigure_flow(hass)
        assert result["step_id"] == "user"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "a@example.invalid", "password": "x"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "1"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert entry.data["mesh_name"] == "ABCDEF012345"
    assert entry.data["groups"][0]["address"] == 32769
    assert entry.data["selected_devices"] == [12]  # the choice of lights is kept
