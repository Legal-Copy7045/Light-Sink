"""Payload building for Cync/Telink mesh commands.

Pure functions, no Home Assistant imports, so they can be unit tested.

The opcodes and payload layouts follow cync-lan-lib (cync_lan.ble_mesh and
cync_lan.devices, MIT). What has been confirmed on hardware by that project:
the session handshake, power, brightness and mesh relay. Everything else here
(RGB, colour temperature, effects, segments) uses the documented layouts but
has NOT been seen working over Bluetooth yet.
"""

from __future__ import annotations

from dataclasses import dataclass

from .const import MAX_KELVIN, MIN_KELVIN

OP_SET_POWER = 0xD0
OP_SET_LEVEL = 0xF0
OP_LIGHT_RUN_MODE = 0xE2
OP_VENDOR_SETTINGS = 0xF7

SUB_LIGHT_RUN_MODE = 0x07
SUB_MULTICOLOR = 0x4E

MAX_SEGMENT_POSITION = 120
SEGMENTS_PER_PACKET = 2

# Light-run-mode presets: name -> (mode code, index, nonce).
# Mirrors cync_lan.const.LIGHT_RUN_MODE_EFFECTS; copied rather than imported so
# the list shown in Home Assistant is stable and testable on its own. A test
# checks it still matches the library.
EFFECTS: dict[str, tuple[int, int, int]] = {
    "candle": (0x01, 0x01, 0xF1),
    "cyber": (0x01, 0x43, 0x9F),
    "rainbow": (0x01, 0x02, 0x7A),
    "fireworks": (0x01, 0x03, 0xDA),
    "volcanic": (0x01, 0x04, 0xF4),
    "aurora": (0x01, 0x05, 0x1C),
    "happy_holidays": (0x01, 0x06, 0x54),
    "red_white_blue": (0x01, 0x07, 0x4F),
    "vegas": (0x01, 0x08, 0xE3),
    "party_time": (0x01, 0x09, 0x06),
    "static": (0x00, 0x00, 0x00),
    "music_midnight": (0x02, 1, 0x00),
    "music_earth_tones": (0x02, 2, 0x00),
    "music_heat_wave": (0x02, 3, 0x00),
    "music_solar_flare": (0x02, 4, 0x00),
    "music_breeze": (0x02, 5, 0x00),
    "music_tropical": (0x02, 6, 0x00),
    "music_spectrum": (0x02, 7, 0x00),
    "music_supernova": (0x02, 8, 0x00),
    "music_burst": (0x02, 65, 0x00),
    "reveal": (0x03, 0x00, 0x00),
    "multicolor": (0x04, 1, 0x00),
    "cool_blues": (0x04, 2, 0x00),
}


def effect_label(key: str) -> str:
    """Name shown in Home Assistant's effect list, e.g. 'Music: Heat Wave'."""
    if key.startswith("music_"):
        return "Music: " + key[len("music_") :].replace("_", " ").title()
    return key.replace("_", " ").title()


EFFECT_LABELS: dict[str, str] = {effect_label(k): k for k in EFFECTS}


def effect_key(name: str) -> str | None:
    """Accept either the label ('Music: Heat Wave') or the key ('music_heat_wave')."""
    if name in EFFECT_LABELS:
        return EFFECT_LABELS[name]
    folded = name.strip().casefold().replace(" ", "_").replace(":", "")
    if folded in EFFECTS:
        return folded
    return None


@dataclass(frozen=True)
class Command:
    """One mesh command: who it is for, the opcode and the payload after the vendor id."""

    target: int
    opcode: int
    data: bytes


def power(target: int, on: bool) -> Command:
    return Command(target, OP_SET_POWER, bytes([1 if on else 0]))


def ha_to_percent(brightness: int) -> int:
    """HA brightness 0-255 to Cync 0-100. Any non-zero HA level stays at least 1."""
    brightness = max(0, min(255, int(brightness)))
    if brightness == 0:
        return 0
    return max(1, round(brightness * 100 / 255))


def percent_to_ha(percent: int) -> int:
    percent = max(0, min(100, int(percent)))
    return round(percent * 255 / 100)


def brightness(target: int, percent: int) -> Command:
    pct = max(0, min(100, int(percent)))
    return Command(target, OP_SET_LEVEL, bytes([0x01, pct, 0xFF, 0xFF, 0xFF, 0xFF]))


def kelvin_to_cync(kelvin: int) -> int:
    """Kelvin to Cync's 0 (warmest) - 100 (coolest) scale."""
    kelvin = max(MIN_KELVIN, min(MAX_KELVIN, int(kelvin)))
    return round((kelvin - MIN_KELVIN) * 100 / (MAX_KELVIN - MIN_KELVIN))


def cync_to_kelvin(value: int) -> int:
    value = max(0, min(100, int(value)))
    return round(MIN_KELVIN + value * (MAX_KELVIN - MIN_KELVIN) / 100)


def colour_temp(target: int, kelvin: int) -> Command:
    return Command(
        target, OP_SET_LEVEL, bytes([0x01, 0xFF, kelvin_to_cync(kelvin), 0, 0, 0])
    )


def rgb(target: int, red: int, green: int, blue: int) -> Command:
    r, g, b = (max(0, min(255, int(c))) for c in (red, green, blue))
    return Command(target, OP_SET_LEVEL, bytes([0x01, 0xFF, 0xFE, r, g, b]))


def effect(target: int, name: str) -> Command:
    key = effect_key(name)
    if key is None:
        raise ValueError(f"unknown effect: {name!r}")
    mode, index, nonce = EFFECTS[key]
    return Command(
        target, OP_LIGHT_RUN_MODE, bytes([SUB_LIGHT_RUN_MODE, mode, index, nonce])
    )


def segment_count(target: int, count: int) -> Command:
    if not 1 <= count <= MAX_SEGMENT_POSITION:
        raise ValueError(f"segment count must be 1-{MAX_SEGMENT_POSITION}, got {count}")
    return Command(target, OP_VENDOR_SETTINGS, bytes([SUB_MULTICOLOR, 0xFF, count]))


def gradient_mode(target: int, enabled: bool) -> Command:
    return Command(
        target, OP_VENDOR_SETTINGS, bytes([SUB_MULTICOLOR, 0x00, 1 if enabled else 0])
    )


def segments(
    target: int, colours: list[tuple[int, int, int]], *, start: int = 1
) -> list[Command]:
    """Per-segment colours, two segments per packet.

    `colours[0]` goes to position `start`, the next to `start + 1` and so on.
    Layout per packet: [0x4E, first, pos, R, G, B, pos, R, G, B]. Confirmed on
    hardware: the byte after 0x4E is the first segment the packet writes (with
    it fixed at 1, every packet overwrote segments 1-2). An odd final packet is
    padded with 0xFF bytes.
    """
    if not colours:
        raise ValueError("no segment colours given")
    last = start + len(colours) - 1
    if start < 1 or last > MAX_SEGMENT_POSITION:
        raise ValueError(
            f"segment positions must be 1-{MAX_SEGMENT_POSITION}, got {start}-{last}"
        )
    out: list[Command] = []
    for i in range(0, len(colours), SEGMENTS_PER_PACKET):
        body = bytearray([SUB_MULTICOLOR, start + i])
        for offset, colour in enumerate(colours[i : i + SEGMENTS_PER_PACKET]):
            r, g, b = (max(0, min(255, int(c))) for c in colour)
            body += bytes([start + i + offset, r, g, b])
        body += b"\xff" * (2 + 4 * SEGMENTS_PER_PACKET - len(body))
        out.append(Command(target, OP_VENDOR_SETTINGS, bytes(body)))
    return out


def with_repeats(commands: list[Command], repeats: int) -> list[Command]:
    """Send the whole list `repeats` times.

    The mesh sends no acknowledgement and segment packets are lost now and
    then (seen on hardware); writing a segment twice is harmless, so
    repeating the list is the cheap fix.
    """
    return list(commands) * max(1, repeats)


def parse_colour(value: object) -> tuple[int, int, int]:
    """A colour from a service call: [r, g, b] or '#rrggbb'."""
    if isinstance(value, str):
        text = value.strip().lstrip("#")
        if len(text) != 6:
            raise ValueError(f"not a #rrggbb colour: {value!r}")
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    if isinstance(value, (list, tuple)) and len(value) == 3:
        r, g, b = (int(c) for c in value)
        if not all(0 <= c <= 255 for c in (r, g, b)):
            raise ValueError(f"colour channels must be 0-255: {value!r}")
        return (r, g, b)
    raise ValueError(f"not a colour: {value!r}")


# Opcodes the raw test action may send. Light-only commands: power, level and
# colour, light run mode (effects) and vendor settings (segments, indicator).
# Anything that could re-provision or reset a device (Wi-Fi credentials 0xF6,
# Telink kick-out/reset, mesh credential changes) is refused.
RAW_ALLOWED_OPCODES = frozenset({OP_SET_POWER, 0xD2, OP_LIGHT_RUN_MODE, OP_SET_LEVEL, OP_VENDOR_SETTINGS})
MAX_PAYLOAD = 10  # bytes after the vendor id in one 20-byte mesh packet


def parse_hex_bytes(value: object) -> bytes:
    """'4E FF 04', '4eff04', '0x4E,0xFF,0x04' or [78, 255, 4] -> bytes."""
    if isinstance(value, (list, tuple)):
        out = [int(v, 0) if isinstance(v, str) else int(v) for v in value]
    else:
        tokens = [t[2:] if t.lower().startswith("0x") else t for t in str(value).replace(",", " ").split()]
        if len(tokens) == 1 and len(tokens[0]) > 2:
            if len(tokens[0]) % 2:
                raise ValueError(f"odd number of hex digits: {value!r}")
            tokens = [tokens[0][i : i + 2] for i in range(0, len(tokens[0]), 2)]
        if any(not 1 <= len(t) <= 2 for t in tokens):
            raise ValueError(f"not hex bytes: {value!r}")
        try:
            out = [int(t, 16) for t in tokens]
        except ValueError as exc:
            raise ValueError(f"not hex bytes: {value!r}") from exc
    if not all(0 <= b <= 255 for b in out):
        raise ValueError(f"byte values must be 0-255: {value!r}")
    return bytes(out)


def raw(target: int, opcode: object, data: object) -> Command:
    """A raw command for testing, limited to light opcodes and one packet."""
    op = int(opcode, 16) if isinstance(opcode, str) else int(opcode)
    if op not in RAW_ALLOWED_OPCODES:
        allowed = ", ".join(f"0x{o:02X}" for o in sorted(RAW_ALLOWED_OPCODES))
        raise ValueError(f"opcode 0x{op:02X} is not allowed (allowed: {allowed})")
    payload = parse_hex_bytes(data)
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload is {len(payload)} bytes; one packet holds {MAX_PAYLOAD}")
    return Command(target, op, payload)
