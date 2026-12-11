"""Config flow: log in to Cync once, export the mesh credentials, pick the lights.

Steps: email + password -> one-time code from Cync's email -> choose a home
(if there is more than one) -> choose which devices get Light-Sink entities.

The Cync password and the login token live only in this flow's memory and are
discarded when it ends. The config entry keeps the mesh name, mesh password
and device list, which is what local Bluetooth control needs.
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import selector

from .cloud import CyncAuthError, CyncCloud, CyncCloudError, clean_code, parse_home
from .const import (
    CONF_DEVICES,
    CONF_GROUPS,
    CONF_HOME_ID,
    CONF_HOME_NAME,
    CONF_IDLE_TIMEOUT,
    CONF_MESH_NAME,
    CONF_MESH_PASSWORD,
    CONF_SELECTED,
    DEFAULT_IDLE_TIMEOUT,
    DEV_MESH_ID,
    DEV_NAME,
    DEV_TYPE,
    DOMAIN,
    MAX_IDLE_TIMEOUT,
    MIN_IDLE_TIMEOUT,
)
from .models import default_selection, model_name

_LOGGER = logging.getLogger(__name__)

CONF_CODE = "code"
CONF_HOME = "home"


def _device_options(devices: list[dict[str, Any]]) -> list[selector.SelectOptionDict]:
    return [
        selector.SelectOptionDict(
            value=str(d[DEV_MESH_ID]),
            label=f"{d[DEV_NAME]} ({model_name(d[DEV_TYPE])}, mesh id {d[DEV_MESH_ID]})",
        )
        for d in devices
    ]


def _devices_schema(devices: list[dict[str, Any]], selected: list[int]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_SELECTED, default=[str(i) for i in selected]
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=_device_options(devices),
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            )
        }
    )


class LightSinkConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._email: str | None = None
        self._password: str | None = None
        self._cloud: CyncCloud | None = None
        self._homes: list[dict[str, Any]] = []
        self._home: dict[str, Any] | None = None
        self._export: dict[str, Any] | None = None
        self._reconfiguring = False

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return LightSinkOptionsFlow()

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Log in again to refresh the device and group list (e.g. after making a group)."""
        self._reconfiguring = True
        return await self.async_step_user()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None, errors: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        errors = dict(errors or {})
        if user_input is not None:
            self._email = user_input[CONF_EMAIL].strip()
            self._password = user_input[CONF_PASSWORD]
            self._cloud = CyncCloud(async_get_clientsession(self.hass))
            try:
                await self._cloud.request_code(self._email)
            except CyncAuthError:
                errors["base"] = "code_refused"
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Cync code request failed", exc_info=True)
                errors["base"] = "cannot_connect"
            else:
                return await self.async_step_code()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_EMAIL, default=self._email or vol.UNDEFINED): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.EMAIL)
                    ),
                    vol.Required(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_code(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        reason = ""
        if user_input is not None:
            assert self._cloud and self._email and self._password is not None
            code = clean_code(user_input[CONF_CODE])
            try:
                if not code:
                    raise CyncAuthError("no digits in the code")
                await self._cloud.login(self._email, self._password, code)
                self._homes = await self._cloud.homes()
            except CyncAuthError as exc:
                _LOGGER.warning("Cync refused the login: %s", exc)
                if exc.password_wrong:
                    # The code is spent with a failed login; start again from the password.
                    self._password = None
                    return await self.async_step_user(errors={"base": "invalid_password"})
                errors["base"] = "code_rejected"
                reason = f"Cync said: {exc}"
            except CyncCloudError:
                errors["base"] = "cloud_error"
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Cync login failed", exc_info=True)
                errors["base"] = "cannot_connect"
            else:
                # The password has done its job; don't keep it any longer.
                self._password = None
                if not self._homes:
                    return self.async_abort(reason="no_homes")
                if len(self._homes) == 1:
                    return await self._load_home(self._homes[0])
                return await self.async_step_home()
        return self.async_show_form(
            step_id="code",
            data_schema=vol.Schema({vol.Required(CONF_CODE): str}),
            errors=errors,
            description_placeholders={"reason": reason},
        )

    async def async_step_home(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            home = next(h for h in self._homes if str(h["id"]) == user_input[CONF_HOME])
            return await self._load_home(home)
        return self.async_show_form(
            step_id="home",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOME): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                selector.SelectOptionDict(value=str(h["id"]), label=str(h["name"]))
                                for h in self._homes
                            ]
                        )
                    )
                }
            ),
        )

    async def _load_home(self, home: dict[str, Any]) -> ConfigFlowResult:
        await self.async_set_unique_id(str(home["id"]))
        if self._reconfiguring:
            self._abort_if_unique_id_mismatch(reason="wrong_home")
        else:
            self._abort_if_unique_id_configured()
        assert self._cloud
        try:
            properties = await self._cloud.home_properties(home)
            self._export = parse_home(home, properties)
        except CyncCloudError as exc:
            _LOGGER.warning("Could not read the Cync home's devices: %s", exc)
            return self.async_abort(reason="cloud_error")
        if not self._export["devices"]:
            return self.async_abort(reason="no_devices")
        self._home = home
        if self._reconfiguring:
            entry = self._get_reconfigure_entry()
            return self.async_update_reload_and_abort(
                entry,
                data_updates={
                    CONF_MESH_NAME: self._export["mesh_name"],
                    CONF_MESH_PASSWORD: self._export["mesh_password"],
                    CONF_DEVICES: self._export["devices"],
                    CONF_GROUPS: self._export["groups"],
                },
            )
        return await self.async_step_devices()

    async def async_step_devices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._export is not None and self._home is not None
        devices = self._export["devices"]
        if user_input is not None:
            return self.async_create_entry(
                title=f"Cync mesh: {self._home['name']}",
                data={
                    CONF_HOME_ID: str(self._home["id"]),
                    CONF_HOME_NAME: str(self._home["name"]),
                    CONF_MESH_NAME: self._export["mesh_name"],
                    CONF_MESH_PASSWORD: self._export["mesh_password"],
                    CONF_DEVICES: devices,
                    CONF_GROUPS: self._export.get("groups", []),
                    CONF_SELECTED: [int(v) for v in user_input[CONF_SELECTED]],
                },
            )
        return self.async_show_form(
            step_id="devices",
            data_schema=_devices_schema(devices, default_selection(devices)),
            description_placeholders={"count": str(len(devices))},
        )


class LightSinkOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        devices = entry.data[CONF_DEVICES]
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_SELECTED: [int(v) for v in user_input[CONF_SELECTED]],
                    CONF_IDLE_TIMEOUT: int(user_input[CONF_IDLE_TIMEOUT]),
                }
            )
        selected = entry.options.get(CONF_SELECTED, entry.data.get(CONF_SELECTED, []))
        schema = _devices_schema(devices, selected).extend(
            {
                vol.Required(
                    CONF_IDLE_TIMEOUT,
                    default=entry.options.get(CONF_IDLE_TIMEOUT, DEFAULT_IDLE_TIMEOUT),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=MIN_IDLE_TIMEOUT,
                        max=MAX_IDLE_TIMEOUT,
                        step=10,
                        unit_of_measurement="s",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                )
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
