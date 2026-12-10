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


async def test_wrong_code_shows_error(hass: HomeAssistant):
    cloud = fake_cloud()
    cloud.login.side_effect = CyncAuthError("password error")
    with patch(CLOUD, return_value=cloud):
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "a@example.invalid", "password": "x"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "1"})
    assert result["step_id"] == "code" and result["errors"] == {"base": "invalid_auth"}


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
