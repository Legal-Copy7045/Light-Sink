"""One-time export of mesh credentials and the device list from the Cync cloud.

Used only by the config flow. The Cync password is sent to GE's API once to
get a token and is never stored. What is kept is the mesh name and mesh
password (needed to talk to the lights over Bluetooth) and the device list.

The parsing functions are pure so they can be unit tested with synthetic data.
"""

from __future__ import annotations

import logging
import random
import string
from typing import Any

import aiohttp

from .const import DEV_FIRMWARE, DEV_MAC, DEV_MESH_ID, DEV_NAME, DEV_TYPE

_LOGGER = logging.getLogger(__name__)

API_BASE = "https://api.gelighting.com/v2/"
CORP_ID = "1007d2ad150c4000"
PASSWORD_MAX_LENGTH = 16  # Cync stores only the first 16 characters
TIMEOUT = aiohttp.ClientTimeout(total=20)


class CyncCloudError(Exception):
    """The Cync cloud refused a request or returned something unexpected."""


class CyncAuthError(CyncCloudError):
    """Cync refused the login. `password_wrong` tells a bad password from a bad code."""

    def __init__(self, message: str, *, password_wrong: bool = False) -> None:
        super().__init__(message)
        self.password_wrong = password_wrong


PASSWORD_ERROR_CODE = 4001007  # {"error": {"msg": "password error", "code": 4001007}}


def clean_code(text: str) -> str:
    """Keep only the digits of a pasted code.

    Codes copied out of an email often carry invisible characters (zero-width
    spaces, non-breaking spaces) or a label, which Cync then rejects.
    """
    return "".join(ch for ch in str(text) if ch in string.digits)


def login_error(status: int, data: Any) -> CyncAuthError:
    """Turn a refused login into an error that says what Cync said."""
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        err = data["error"]
        msg = str(err.get("msg") or "error")
        code = err.get("code")
        wrong_password = code == PASSWORD_ERROR_CODE or "password" in msg.casefold()
        return CyncAuthError(f"{msg} ({code})", password_wrong=wrong_password)
    return CyncAuthError(f"HTTP {status}")


def normalise_mac(value: str) -> str:
    """'aabbcc000001', 'AA-BB-CC-00-00-01' or 'aa:bb:cc:00:00:01' -> 'AA:BB:CC:00:00:01'."""
    hexdigits = "".join(ch for ch in str(value) if ch in string.hexdigits)
    if len(hexdigits) != 12:
        raise ValueError(f"not a MAC address: {value!r}")
    hexdigits = hexdigits.upper()
    return ":".join(hexdigits[i : i + 2] for i in range(0, 12, 2))


def mesh_id_from_device_id(device_id: object) -> int:
    """The mesh address of a device: the last three digits of its cloud deviceID.

    Matches cync_lan.cloud_api._parse_raw_export, which strips the 9-digit
    home prefix and keeps the last three digits of what is left.
    """
    raw = str(device_id).strip()
    if not raw.isdigit() or len(raw) <= 9:
        raise ValueError(f"deviceID is not a Cync device id: {device_id!r}")
    mesh_id = int(raw[9:][-3:])
    if mesh_id == 0:
        raise ValueError(f"deviceID {device_id!r} maps to the broadcast address 0")
    return mesh_id


def homes_from_subscriptions(data: Any) -> list[dict[str, Any]]:
    """Pick the real homes out of GET user/{id}/subscribe/devices.

    The cloud also returns a nameless entry per Wi-Fi hub; those are skipped,
    as cync-lan does.
    """
    if isinstance(data, dict) and "error" in data:
        raise CyncCloudError(_error_text(data))
    if not isinstance(data, list):
        raise CyncCloudError("unexpected device list from Cync")
    homes = []
    for item in data:
        if not isinstance(item, dict):
            continue
        if not item.get("name") or "id" not in item or "product_id" not in item:
            continue
        homes.append(item)
    return homes


def parse_home(home: dict[str, Any], properties: dict[str, Any]) -> dict[str, Any]:
    """Mesh credentials and Bluetooth device list for one home.

    Returns {"mesh_name", "mesh_password", "devices": [...], "groups": [...]};
    each device is {mesh_id, name, mac, device_type, firmware}; each group is
    {address, name, mesh_ids}. Devices without a Bluetooth MAC or a usable id
    are skipped.
    """
    if "mac" not in home or "access_key" not in home:
        raise CyncCloudError("home has no mesh credentials (mac/access_key)")
    bulbs = properties.get("bulbsArray") if isinstance(properties, dict) else None
    if not bulbs:
        raise CyncCloudError("home has no devices")

    devices: list[dict[str, Any]] = []
    seen: set[int] = set()
    for raw in bulbs:
        try:
            mesh_id = mesh_id_from_device_id(raw["deviceID"])
            mac = normalise_mac(raw["mac"])
            device_type = int(raw["deviceType"])
        except (KeyError, TypeError, ValueError) as exc:
            _LOGGER.debug("Skipping a Cync device without usable ids: %s", exc)
            continue
        if mesh_id in seen:
            _LOGGER.warning("Two Cync devices share mesh id %s; keeping the first", mesh_id)
            continue
        seen.add(mesh_id)
        devices.append(
            {
                DEV_MESH_ID: mesh_id,
                DEV_NAME: str(raw.get("displayName") or f"Cync device {mesh_id}"),
                DEV_MAC: mac,
                DEV_TYPE: device_type,
                DEV_FIRMWARE: str(raw.get("firmwareVersion", "")),
            }
        )
    devices.sort(key=lambda d: d[DEV_MESH_ID])
    return {
        "mesh_name": str(home["mac"]),
        "mesh_password": str(home["access_key"]),
        "devices": devices,
        "groups": parse_groups(properties, {d[DEV_MESH_ID] for d in devices}),
    }


def parse_groups(properties: dict[str, Any], known: set[int]) -> list[dict[str, Any]]:
    """Cync groups: their mesh group address (32768+) and member mesh ids.

    As cync-lan's export parses them: groupID is the group's mesh address and
    deviceIDArray holds the members' short mesh ids. Members not in `known`
    are dropped; a group left empty is skipped.
    """
    out: list[dict[str, Any]] = []
    for raw in properties.get("groupsArray") or []:
        try:
            address = int(raw["groupID"])
            members = sorted({int(m) for m in raw["deviceIDArray"]} & known)
        except (KeyError, TypeError, ValueError):
            continue
        if not 0x8000 <= address <= 0xFFFF or not members:
            continue
        out.append({"address": address, "name": str(raw.get("displayName") or f"Group {address}"), "mesh_ids": members})
    out.sort(key=lambda g: g["address"])
    return out


def _error_text(data: dict[str, Any]) -> str:
    err = data.get("error")
    if isinstance(err, dict):
        return f"{err.get('msg', 'error')} ({err.get('code', '?')})"
    return str(err)


class CyncCloud:
    """Minimal async client for the four calls the config flow needs."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session
        self._token: str | None = None
        self._user_id: str | None = None

    async def request_code(self, email: str) -> None:
        """Ask Cync to email a one-time code."""
        async with self._session.post(
            f"{API_BASE}two_factor/email/verifycode",
            json={"corp_id": CORP_ID, "email": email, "local_lang": "en-us"},
            timeout=TIMEOUT,
        ) as resp:
            if resp.status >= 400:
                raise CyncAuthError(f"Cync refused to send a code (HTTP {resp.status})")

    async def login(self, email: str, password: str, code: str) -> None:
        payload = {
            "corp_id": CORP_ID,
            "email": email,
            "password": password[:PASSWORD_MAX_LENGTH],
            "two_factor": clean_code(code),
            "resource": "".join(random.choices(string.ascii_lowercase, k=16)),
        }
        async with self._session.post(
            f"{API_BASE}user_auth/two_factor", json=payload, timeout=TIMEOUT
        ) as resp:
            try:
                data = await resp.json(content_type=None)
            except ValueError:
                data = None
            if resp.status >= 400 or not isinstance(data, dict) or "access_token" not in data:
                raise login_error(resp.status, data)
        self._token = str(data["access_token"])
        self._user_id = str(data["user_id"])

    async def homes(self) -> list[dict[str, Any]]:
        data = await self._get(f"user/{self._user_id}/subscribe/devices")
        return homes_from_subscriptions(data)

    async def home_properties(self, home: dict[str, Any]) -> dict[str, Any]:
        data = await self._get(f"product/{home['product_id']}/device/{home['id']}/property")
        if isinstance(data, dict) and "error" in data:
            raise CyncCloudError(_error_text(data))
        return data

    async def _get(self, path: str) -> Any:
        if not self._token:
            raise CyncAuthError("not logged in")
        async with self._session.get(
            f"{API_BASE}{path}", headers={"Access-Token": self._token}, timeout=TIMEOUT
        ) as resp:
            if resp.status >= 400:
                raise CyncCloudError(f"Cync API error (HTTP {resp.status})")
            return await resp.json(content_type=None)
