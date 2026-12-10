"""Read cync-lan's cloud-passthrough capture logs, keeping only light-pattern commands.

When the separate cync_lan integration relays a strip's cloud connection, it
writes every packet to capture logs. Those logs also contain device login
codes, so they must not be read or shared wholesale. This module returns only
the bytes around two command signatures that matter for working out how the
Cync app programs strips:

    f7 11 02 4e   custom MultiColor scheme data (segments, count, gradient)
    e2 11 02 07   light run mode (effects, MultiColor scheme selection)

Pure functions; no Home Assistant imports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

SIGNATURES: dict[str, bytes] = {
    "multicolor": bytes.fromhex("f711024e"),
    "run_mode": bytes.fromhex("e2110207"),
}
BEFORE = 10  # bytes of packet header kept before a signature (type, length, ids)
AFTER = 14  # bytes kept after the signature (the command payload)

_HEADER = re.compile(
    r"^(?P<ts>\d{4}/\d\d/\d\d \d\d:\d\d:\d\d(?:\.\d+)?)\s+\[(?P<name>[^\]]*)\]\s+"
    r"(?P<arrow>[<>])\s+(?P<direction>\w+)\s+length=(?P<length>\d+)"
)
_HEX = re.compile(r"^ ((?:[0-9a-f]{2} ?){1,16})")


@dataclass(frozen=True)
class Block:
    time: str
    source: str
    direction: str
    data: bytes


@dataclass(frozen=True)
class Match:
    time: str
    source: str
    direction: str
    kind: str
    hex: str


def parse_log(text: str) -> list[Block]:
    """Split a socat-style capture log into packets."""
    blocks: list[Block] = []
    current: dict | None = None
    buf = bytearray()

    def flush() -> None:
        if current is not None:
            blocks.append(Block(current["ts"], current["name"], current["direction"], bytes(buf)))

    for line in text.splitlines():
        header = _HEADER.match(line)
        if header:
            flush()
            current, buf = header.groupdict(), bytearray()
            continue
        if current is None:
            continue
        if line.startswith("--"):
            flush()
            current, buf = None, bytearray()
            continue
        hexline = _HEX.match(line)
        if hexline:
            buf += bytes.fromhex(hexline.group(1).replace(" ", ""))
    flush()
    return blocks


def find_matches(blocks: list[Block]) -> list[Match]:
    out: list[Match] = []
    for block in blocks:
        for kind, sig in SIGNATURES.items():
            start = 0
            while (i := block.data.find(sig, start)) != -1:
                window = block.data[max(0, i - BEFORE) : i + len(sig) + AFTER]
                out.append(Match(block.time, block.source, block.direction, kind, window.hex(" ")))
                start = i + 1
    return out


def scan(directories: list[Path], *, max_bytes: int = 20_000_000) -> dict:
    """Scan mitm_*.log files (newest first) and return only the matches."""
    files: list[Path] = []
    for directory in directories:
        if directory.is_dir():
            files.extend(directory.glob("mitm_*.log*"))
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    matches: list[Match] = []
    read = 0
    scanned = 0
    for path in files:
        size = path.stat().st_size
        if read + size > max_bytes:
            break
        read += size
        scanned += 1
        matches.extend(find_matches(parse_log(path.read_text(errors="replace"))))
    matches.sort(key=lambda m: m.time)
    return {
        "directories": [str(d) for d in directories],
        "files_found": len(files),
        "files_scanned": scanned,
        "matches": [m.__dict__ for m in matches],
    }
