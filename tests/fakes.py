"""A fake Telink mesh node that speaks the real pairing handshake.

It answers the pairing read with a correctly-formed proof for the
credentials it was given, and decrypts every control write, so tests can
check the actual bytes that would go on air.
"""

from __future__ import annotations

import os

from cync_lan.ble_mesh import CONTROL_CHAR, PAIRING_CHAR, mac_to_address
from cync_lan.ble_provision import (
    _aes_ecb_encrypt,
    _pad16,
    derive_session_key,
    key_encrypt,
)

MESH_NAME = "abcdef012345"  # synthetic
MESH_PASSWORD = "0011223344556677"  # synthetic
NODE_A = "AA:BB:CC:00:00:01"
NODE_B = "AA:BB:CC:00:00:02"


class FakeNode:
    def __init__(self, mac: str, name: str = MESH_NAME, password: str = MESH_PASSWORD):
        self.mac = mac
        self.name = name
        self.password = password
        self.is_connected = True
        self.fail_writes = 0
        self.r_dev = os.urandom(8)
        self.r_app: bytes | None = None
        self.session_key: bytes | None = None
        self.commands: list[tuple[int, int, bytes]] = []
        self.confirmed_writes = 0
        self.disconnects = 0

    async def write_gatt_char(self, char, data, response=False, **kw):
        if not self.is_connected:
            raise RuntimeError("Not connected")
        if char == PAIRING_CHAR:
            self.r_app = bytes(data[1:9])
            return
        if char == CONTROL_CHAR:
            if self.fail_writes:
                self.fail_writes -= 1
                self.is_connected = False
                raise RuntimeError("Not connected")
            self.commands.append(self._decrypt(bytes(data)))
            self.confirmed_writes += int(bool(response))
            return
        raise AssertionError(f"unexpected write to {char}")

    async def read_gatt_char(self, char, **kw):
        assert char == PAIRING_CHAR
        proof = key_encrypt(self.name.encode(), self.password.encode(), _pad16(self.r_dev))[:8]
        self.session_key = derive_session_key(self.name, self.password, self.r_app, self.r_dev)
        return bytearray(b"\x0d" + self.r_dev + proof)

    async def start_notify(self, *a, **kw):
        raise AssertionError("Light-Sink must not subscribe")

    async def disconnect(self):
        self.disconnects += 1
        self.is_connected = False

    def _decrypt(self, packet: bytes) -> tuple[int, int, bytes]:
        address = mac_to_address(self.mac)
        iv = b"\x00" + address[:4] + b"\x01" + packet[0:3] + b"\x00" * 7
        keystream = _aes_ecb_encrypt(self.session_key, _pad16(iv))
        plain = bytearray(packet)
        for i in range(15):
            plain[i + 5] ^= keystream[i]
        target = plain[5] | (plain[6] << 8)
        assert plain[8:10] == b"\x11\x02", "vendor id"
        return target, plain[7], bytes(plain[10:])
