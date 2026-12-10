from custom_components.light_sink.capture import find_matches, parse_log, scan

# Synthetic capture: a login packet (must never be returned) and a cloud
# command carrying a MultiColor segment payload split over two hex lines.
LOG = """\
2026/12/10 19:00:00.001 [MITM dev:192.0.2.10] > to_cloud length=12 from=0 to=11
 23 00 00 00 07 de ad be ef 00 11 22              #.........."
--
2026/12/10 19:00:05.500 [MITM dev:192.0.2.10] < from_cloud length=30 from=0 to=29
 73 00 00 00 19 01 02 03 04 00 05 00 7e 01 00 00  s...........~...
 f7 11 02 4e 01 01 ff 00 00 02 00 ff 00 7e        ...N.........~
--
2026/12/10 19:00:06.000 [MITM dev:192.0.2.10] < from_cloud length=20 from=30 to=49
 73 00 00 00 0f 01 02 03 04 00 06 00 e2 11 02 07  s...............
 04 03 00 7e                                      ...~
--
"""


def test_parse_and_match_only_pattern_commands():
    blocks = parse_log(LOG)
    assert len(blocks) == 3 and blocks[1].direction == "from_cloud"
    matches = find_matches(blocks)
    assert [m.kind for m in matches] == ["multicolor", "run_mode"]
    assert matches[0].hex.endswith("f7 11 02 4e 01 01 ff 00 00 02 00 ff 00 7e")
    assert "de ad be ef" not in " ".join(m.hex for m in matches)
    assert matches[1].hex.endswith("e2 11 02 07 04 03 00 7e")


def test_scan(tmp_path):
    (tmp_path / "mitm_dev_40-20261210.log").write_text(LOG)
    (tmp_path / "other.log").write_text(LOG)
    result = scan([tmp_path, tmp_path / "missing"])
    assert result["files_found"] == 1 and len(result["matches"]) == 2


def test_summary_lists_cloud_commands_but_never_logins():
    from custom_components.light_sink.capture import split_packets, summarise

    blocks = parse_log(LOG)
    summary = summarise(blocks)
    assert summary["packet_types"]["to_cloud"] == {"0x23": 1}
    assert summary["packet_types"]["from_cloud"] == {"0x73": 2}
    assert len(summary["cloud_commands"]) == 2
    assert all("de ad be ef" not in c["hex"] for c in summary["cloud_commands"])
    # two packets in one TCP chunk are split apart
    two = bytes.fromhex("7300000002aabb" + "d80000000100")
    assert split_packets(two) == [bytes.fromhex("7300000002aabb"), bytes.fromhex("d80000000100")]
