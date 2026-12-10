import pytest

from cync_lan import const as lib_const
from cync_lan.ble_mesh import build_command

from custom_components.light_sink import protocol


def test_effect_table_matches_cync_lan():
    assert protocol.EFFECTS == lib_const.LIGHT_RUN_MODE_EFFECTS


def test_effect_labels_round_trip():
    for key in protocol.EFFECTS:
        assert protocol.effect_key(protocol.effect_label(key)) == key
        assert protocol.effect_key(key) == key
    assert protocol.effect_label("music_heat_wave") == "Music: Heat Wave"
    assert protocol.effect_key("Party Time") == "party_time"
    assert protocol.effect_key("nope") is None


def test_effect_payload():
    cmd = protocol.effect(12, "Rainbow")
    assert (cmd.target, cmd.opcode, cmd.data) == (12, 0xE2, bytes([0x07, 0x01, 0x02, 0x7A]))
    music = protocol.effect(12, "music_spectrum")
    assert music.data == bytes([0x07, 0x02, 7, 0x00])
    with pytest.raises(ValueError):
        protocol.effect(12, "disco inferno")


def test_power_brightness_colour_payloads():
    assert protocol.power(5, True).data == b"\x01"
    assert protocol.power(5, False).data == b"\x00"
    assert protocol.power(5, True).opcode == 0xD0
    b = protocol.brightness(5, 140)
    assert b.opcode == 0xF0 and b.data == bytes([1, 100, 255, 255, 255, 255])
    c = protocol.rgb(5, 255, 0, 300)
    assert c.data == bytes([1, 0xFF, 0xFE, 255, 0, 255])
    t = protocol.colour_temp(5, 4500)
    assert t.data == bytes([1, 0xFF, 50, 0, 0, 0])


def test_brightness_scaling():
    assert protocol.ha_to_percent(0) == 0
    assert protocol.ha_to_percent(1) == 1  # never rounds a lit light to off
    assert protocol.ha_to_percent(255) == 100
    assert protocol.ha_to_percent(128) == 50
    assert protocol.percent_to_ha(100) == 255


def test_kelvin_scaling():
    assert protocol.kelvin_to_cync(2000) == 0
    assert protocol.kelvin_to_cync(7000) == 100
    assert protocol.kelvin_to_cync(1000) == 0
    assert protocol.kelvin_to_cync(9000) == 100
    assert protocol.kelvin_to_cync(3000) == 20
    assert protocol.cync_to_kelvin(protocol.kelvin_to_cync(4000)) == 4000


def test_segments_two_per_packet_and_padding():
    cmds = protocol.segments(7, [(255, 0, 0), (0, 0, 0), (255, 184, 28)])
    assert len(cmds) == 2
    assert all(c.opcode == 0xF7 and c.target == 7 for c in cmds)
    assert cmds[0].data == bytes([0x4E, 1, 1, 255, 0, 0, 2, 0, 0, 0])
    assert cmds[1].data == bytes([0x4E, 3, 3, 255, 184, 28, 0xFF, 0xFF, 0xFF, 0xFF])


def test_segments_start_offset_and_bounds():
    cmds = protocol.segments(7, [(1, 2, 3)] * 2, start=119)
    assert cmds[0].data[1] == 119 and cmds[0].data[2] == 119 and cmds[0].data[6] == 120
    with pytest.raises(ValueError):
        protocol.segments(7, [(1, 2, 3)] * 2, start=120)
    with pytest.raises(ValueError):
        protocol.segments(7, [], start=1)
    with pytest.raises(ValueError):
        protocol.segments(7, [(1, 2, 3)], start=0)


def test_segment_count_and_gradient():
    assert protocol.segment_count(3, 10).data == bytes([0x4E, 0xFF, 10])
    assert protocol.gradient_mode(3, True).data == bytes([0x4E, 0x00, 1])
    with pytest.raises(ValueError):
        protocol.segment_count(3, 0)


def test_every_payload_fits_one_mesh_packet():
    cmds = [
        protocol.power(1, True),
        protocol.brightness(1, 50),
        protocol.rgb(1, 1, 2, 3),
        protocol.colour_temp(1, 3000),
        protocol.segment_count(1, 60),
        protocol.gradient_mode(1, False),
        *protocol.segments(1, [(9, 9, 9)] * 5),
        *(protocol.effect(1, k) for k in protocol.EFFECTS),
    ]
    for c in cmds:
        packet = build_command(1, c.target, c.opcode, c.data)
        assert len(packet) == 20


@pytest.mark.parametrize(
    ("value", "expected"),
    [("#FFB81C", (255, 184, 28)), ("000000", (0, 0, 0)), ([1, 2, 3], (1, 2, 3))],
)
def test_parse_colour(value, expected):
    assert protocol.parse_colour(value) == expected


@pytest.mark.parametrize("value", ["#fff", [1, 2], [0, 0, 256], 7, "zzzzzz"])
def test_parse_colour_rejects(value):
    with pytest.raises(ValueError):
        protocol.parse_colour(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("4E FF 04", b"\x4e\xff\x04"),
        ("4eff04", b"\x4e\xff\x04"),
        ("0x4E,0xFF,0x04", b"\x4e\xff\x04"),
        ([78, 255, 4], b"\x4e\xff\x04"),
        ("", b""),
    ],
)
def test_parse_hex_bytes(value, expected):
    assert protocol.parse_hex_bytes(value) == expected


@pytest.mark.parametrize("value", ["4ef", "zz", "123 4", [256]])
def test_parse_hex_bytes_rejects(value):
    with pytest.raises(ValueError):
        protocol.parse_hex_bytes(value)


def test_raw_allows_light_opcodes_only():
    cmd = protocol.raw(40, "F7", "4E FF 04")
    assert (cmd.target, cmd.opcode, cmd.data) == (40, 0xF7, b"\x4e\xff\x04")
    assert protocol.raw(40, 0xE2, [7, 4, 3, 0]).opcode == 0xE2
    for forbidden in ("F6", "E3", 0x00):
        with pytest.raises(ValueError):
            protocol.raw(40, forbidden, "00")
    with pytest.raises(ValueError):
        protocol.raw(40, "F7", "00" * 11)


def test_matches_the_packets_that_worked_on_hardware():
    rainbow = [(255, 0, 0), (255, 128, 0), (255, 255, 0), (0, 255, 0), (0, 255, 255), (0, 0, 255), (255, 0, 255)]
    sent = [c.data.hex(" ").upper() for c in protocol.segments(87, rainbow)]
    assert sent == [
        "4E 01 01 FF 00 00 02 FF 80 00",
        "4E 03 03 FF FF 00 04 00 FF 00",
        "4E 05 05 00 FF FF 06 00 00 FF",
        "4E 07 07 FF 00 FF FF FF FF FF",
    ]


def test_with_repeats():
    cmds = protocol.segments(1, [(1, 1, 1)] * 3)
    assert protocol.with_repeats(cmds, 2) == cmds + cmds
    assert protocol.with_repeats(cmds, 0) == cmds
