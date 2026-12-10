"""Decode a synthetic phone Bluetooth capture end to end."""

import struct

from cync_lan.ble_mesh import CONTROL_CHAR, PAIRING_CHAR, BleMeshSession

from custom_components.light_sink.ble_capture import (
    RECEIVED,
    SENT,
    HciRecord,
    build_pklg,
    decode,
    decode_path,
    parse_pklg,
)

from .fakes import MESH_NAME, MESH_PASSWORD, NODE_A, NODE_B, FakeNode

HANDLE = 0x0041


def acl(att: bytes) -> bytes:
    l2 = struct.pack("<HH", len(att), 0x0004) + att
    return struct.pack("<HH", HANDLE | 0x2000, len(l2)) + l2


def conn_complete(mac: str) -> bytes:
    peer = bytes(int(x, 16) for x in reversed(mac.split(":")))
    params = bytes([0x01, 0x00]) + struct.pack("<H", HANDLE) + bytes([0x00, 0x00]) + peer + bytes(6)
    return bytes([0x3E, len(params)]) + params


class RecordingNode(FakeNode):
    """A fake node that also records what a phone capture would contain."""

    def __init__(self, mac):
        super().__init__(mac)
        self.records = [HciRecord(1.0, "event", RECEIVED, conn_complete(mac))]

    async def write_gatt_char(self, char, data, response=False, **kw):
        self.records.append(HciRecord(2.0, "acl", SENT, acl(bytes([0x12 if response else 0x52]) + b"\x0e\x00" + bytes(data))))
        await super().write_gatt_char(char, data, response, **kw)

    async def read_gatt_char(self, char, **kw):
        value = await super().read_gatt_char(char, **kw)
        self.records.append(HciRecord(3.0, "acl", RECEIVED, acl(b"\x0b" + bytes(value))))
        return value


async def capture(mac=NODE_A, connect_event=True):
    node = RecordingNode(mac)
    if not connect_event:
        node.records.clear()
    session = BleMeshSession(node, mac, MESH_NAME, MESH_PASSWORD)
    assert await session.authenticate()
    await session.send(87, 0xF7, bytes([0x4E, 0xFF, 0x04]))
    await session.send(87, 0xF7, bytes([0x4E, 0x01, 0x01, 255, 0, 0, 0x02, 0, 255, 0]))
    return node.records


async def test_decodes_app_commands_from_pklg():
    blob = build_pklg(await capture())
    records = parse_pklg(blob)
    res = decode(records, MESH_NAME, MESH_PASSWORD, [NODE_B, NODE_A])
    assert res.logins == 1 and res.logins_verified == 1
    assert [(c["target"], c["opcode"], c["data"]) for c in res.commands] == [
        (87, "0xF7", "4e ff 04"),
        (87, "0xF7", "4e 01 01 ff 00 00 02 00 ff"),
    ]


async def test_finds_node_without_connection_event(tmp_path):
    (tmp_path / "phone.pklg").write_bytes(build_pklg(await capture(NODE_B, connect_event=False)))
    out = decode_path(tmp_path, MESH_NAME, MESH_PASSWORD, [NODE_A, NODE_B])
    f = out["files"][0]
    assert f["logins_verified"] == 1 and len(f["commands"]) == 2


async def test_wrong_credentials_are_reported():
    res = decode(parse_pklg(build_pklg(await capture())), MESH_NAME, "wrong", [NODE_A])
    assert res.logins == 1 and res.logins_verified == 0 and not res.commands
