"""Decode a phone's Bluetooth capture of the Cync app talking to the mesh.

Reads an iPhone PacketLogger capture (.pklg, found inside a sysdiagnose
.tar.gz) or an Android btsnoop log, finds each mesh login the app made
(the pairing write and the node's reply), derives that session's key from
the mesh name and password, and decrypts every command the app wrote.

Only decrypted light commands are returned: time, mesh target, opcode and
payload. The mesh credentials never leave Home Assistant.

Pure apart from cync-lan's crypto helpers; no Home Assistant imports.
"""

from __future__ import annotations

import io
import struct
import tarfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from cync_lan.ble_mesh import mac_to_address
from cync_lan.ble_provision import (
    _aes_ecb_encrypt,
    _pad16,
    derive_session_key,
    verify_pairing_response,
)

ATT_CID = 0x0004
ATT_READ_RSP = 0x0B
ATT_WRITE_REQ = 0x12
ATT_WRITE_CMD = 0x52
PAIRING_WRITE = 0x0C
PAIRING_REPLY = 0x0D
VENDOR = b"\x11\x02"

SENT, RECEIVED = "sent", "received"


@dataclass(frozen=True)
class HciRecord:
    time: float
    kind: str  # "acl" or "event"
    direction: str  # SENT (phone -> device) or RECEIVED
    data: bytes


@dataclass
class _Conn:
    address: str | None = None
    r_app: bytes | None = None
    key: bytes | None = None
    verified: bool = False
    node: str | None = None


@dataclass
class DecodeResult:
    logins: int = 0
    logins_verified: int = 0
    commands: list[dict] = field(default_factory=list)
    undecoded_writes: int = 0


# ---------------------------------------------------------------- file formats


def parse_pklg(blob: bytes) -> list[HciRecord]:
    """Apple PacketLogger: [len][secs][usecs][type][data], either byte order."""
    for order in (">", "<"):
        records = _parse_pklg(blob, order)
        if records is not None:
            return records
    raise ValueError("not a PacketLogger file")


def _parse_pklg(blob: bytes, order: str) -> list[HciRecord] | None:
    out: list[HciRecord] = []
    i = 0
    while i + 13 <= len(blob):
        (length,) = struct.unpack_from(order + "I", blob, i)
        if length < 9 or i + 4 + length > len(blob) or length > 0x10000:
            return None if not out else out
        secs, usecs = struct.unpack_from(order + "II", blob, i + 4)
        ptype = blob[i + 12]
        data = blob[i + 13 : i + 4 + length]
        kind_dir = {0x01: ("event", RECEIVED), 0x02: ("acl", SENT), 0x03: ("acl", RECEIVED)}.get(ptype)
        if kind_dir:
            out.append(HciRecord(secs + usecs / 1e6, kind_dir[0], kind_dir[1], data))
        i += 4 + length
    return out


def parse_btsnoop(blob: bytes) -> list[HciRecord]:
    """Android btsnoop (H4 datalink)."""
    if not blob.startswith(b"btsnoop\0"):
        raise ValueError("not a btsnoop file")
    out: list[HciRecord] = []
    i = 16
    while i + 24 <= len(blob):
        _orig, incl, flags, _drops, ts = struct.unpack_from(">IIIIq", blob, i)
        data = blob[i + 24 : i + 24 + incl]
        i += 24 + incl
        if not data:
            continue
        direction = RECEIVED if flags & 1 else SENT
        seconds = ts / 1e6 - 62168256000  # btsnoop epoch is year 0
        if data[0] == 0x02:
            out.append(HciRecord(seconds, "acl", direction, data[1:]))
        elif data[0] == 0x04:
            out.append(HciRecord(seconds, "event", RECEIVED, data[1:]))
    return out


def find_captures(path: Path) -> Iterator[tuple[str, bytes]]:
    """Yield (name, bytes) of every Bluetooth log in a file or folder.

    Looks inside sysdiagnose .tar.gz archives for .pklg files without
    unpacking anything else.
    """
    paths = sorted(path.iterdir()) if path.is_dir() else [path]
    for p in paths:
        name = p.name.lower()
        if name.endswith((".pklg", ".btsnoop", ".log", ".cfa")) and p.is_file():
            yield p.name, p.read_bytes()
        elif name.endswith((".tar.gz", ".tgz", ".tar")) and p.is_file():
            with tarfile.open(p, "r:*") as tar:
                for member in tar:
                    if member.isfile() and member.name.lower().endswith((".pklg", ".btsnoop")):
                        fh = tar.extractfile(member)
                        if fh is not None:
                            yield f"{p.name}:{member.name}", fh.read()


def parse_any(blob: bytes) -> list[HciRecord]:
    if blob.startswith(b"btsnoop\0"):
        return parse_btsnoop(blob)
    return parse_pklg(blob)


# --------------------------------------------------------------------- decoding


def _att(record: HciRecord) -> tuple[int, int, bytes] | None:
    """(connection handle, ATT opcode, rest) for a single-fragment ATT packet."""
    d = record.data
    if len(d) < 9:
        return None
    handle_flags, _acl_len, l2_len, cid = struct.unpack_from("<HHHH", d, 0)
    if cid != ATT_CID or (handle_flags >> 12) & 0x3 == 0x1:  # continuation fragment
        return None
    att = d[8 : 8 + l2_len]
    if not att:
        return None
    return handle_flags & 0x0FFF, att[0], att[1:]


def _connection_event(record: HciRecord) -> tuple[int, str] | None:
    """LE (enhanced) connection complete -> (handle, peer MAC)."""
    d = record.data
    if len(d) < 14 or d[0] != 0x3E or d[2] not in (0x01, 0x0A) or d[3] != 0:
        return None
    handle = struct.unpack_from("<H", d, 4)[0] & 0x0FFF
    peer = d[8:14]
    return handle, ":".join(f"{b:02X}" for b in reversed(peer))


def _decrypt(key: bytes, mac: str, packet: bytes) -> bytes:
    address = mac_to_address(mac)
    iv = b"\x00" + address[:4] + b"\x01" + packet[0:3] + b"\x00" * 7
    stream = _aes_ecb_encrypt(key, _pad16(iv))
    plain = bytearray(packet)
    for i in range(15):
        plain[i + 5] ^= stream[i]
    return bytes(plain)


def decode(
    records: list[HciRecord], mesh_name: str, mesh_password: str, node_macs: list[str]
) -> DecodeResult:
    result = DecodeResult()
    conns: dict[int, _Conn] = {}
    for rec in records:
        if rec.kind == "event":
            ev = _connection_event(rec)
            if ev:
                conns[ev[0]] = _Conn(address=ev[1])
            continue
        att = _att(rec)
        if att is None:
            continue
        handle, op, rest = att
        conn = conns.setdefault(handle, _Conn())
        if rec.direction == SENT and op in (ATT_WRITE_REQ, ATT_WRITE_CMD) and len(rest) >= 2:
            value = rest[2:]
            if len(value) == 17 and value[0] == PAIRING_WRITE:
                conn.r_app, conn.key, conn.verified, conn.node = value[1:9], None, False, None
            elif len(value) == 20 and conn.key is not None:
                cmd = _decode_write(conn, value, node_macs)
                if cmd is None:
                    result.undecoded_writes += 1
                else:
                    cmd["time"] = datetime.fromtimestamp(rec.time, UTC).isoformat(timespec="milliseconds")
                    result.commands.append(cmd)
        elif rec.direction == RECEIVED and op == ATT_READ_RSP:
            if len(rest) >= 17 and rest[0] == PAIRING_REPLY and conn.r_app is not None:
                reply = bytes(rest[:17])
                conn.key = derive_session_key(mesh_name, mesh_password, conn.r_app, reply[1:9])
                conn.verified = verify_pairing_response(mesh_name, mesh_password, reply)
                result.logins += 1
                result.logins_verified += int(conn.verified)
    return result


def _decode_write(conn: _Conn, packet: bytes, node_macs: list[str]) -> dict | None:
    candidates = [conn.node] if conn.node else []
    if conn.address and conn.address not in candidates:
        candidates.append(conn.address)
    candidates += [m for m in node_macs if m not in candidates]
    for mac in candidates:
        plain = _decrypt(conn.key, mac, packet)
        if plain[8:10] == VENDOR:
            conn.node = mac
            payload = plain[10:].rstrip(b"\x00")
            return {
                "target": plain[5] | (plain[6] << 8),
                "opcode": f"0x{plain[7]:02X}",
                "data": payload.hex(" "),
                "full": plain[10:].hex(" "),
            }
    return None


def decode_path(path: Path, mesh_name: str, mesh_password: str, node_macs: list[str]) -> dict:
    files: list[dict] = []
    for name, blob in find_captures(path):
        try:
            records = parse_any(blob)
        except ValueError:
            files.append({"file": name, "error": "unreadable"})
            continue
        res = decode(records, mesh_name, mesh_password, node_macs)
        files.append(
            {
                "file": name,
                "records": len(records),
                "logins": res.logins,
                "logins_verified": res.logins_verified,
                "undecoded_writes": res.undecoded_writes,
                "commands": res.commands,
            }
        )
    return {"path": str(path), "files": files}


def build_pklg(records: list[HciRecord]) -> bytes:
    """Write records as a big-endian PacketLogger file (used by tests)."""
    types = {("event", RECEIVED): 0x01, ("acl", SENT): 0x02, ("acl", RECEIVED): 0x03}
    out = io.BytesIO()
    for r in records:
        secs = int(r.time)
        out.write(struct.pack(">IIIB", 9 + len(r.data), secs, int((r.time - secs) * 1e6), types[(r.kind, r.direction)]))
        out.write(r.data)
    return out.getvalue()
