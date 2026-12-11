from custom_components.light_sink import protocol
from custom_components.light_sink.shows import (
    BLACK,
    GOLD,
    OFF,
    RED,
    Look,
    StripState,
    interleave,
    penguins_goal,
    penguins_goal_solid,
    sync_test,
    strip_commands,
)


def test_strobe_then_off_sends_power_and_colour_once():
    st = StripState()
    first = strip_commands(5, 21, st, Look(rgb=RED))
    assert first == [protocol.power(5, True), protocol.rgb(5, *RED), protocol.brightness(5, 100)]
    assert strip_commands(5, 21, st, Look(rgb=RED)) == []  # nothing changed
    assert strip_commands(5, 21, st, OFF) == [protocol.power(5, False)]
    assert strip_commands(5, 21, st, OFF) == []
    # back on: power only, colour and brightness are unchanged
    assert strip_commands(5, 21, st, Look(rgb=RED)) == [protocol.power(5, True)]


def test_segments_setup_then_only_changes():
    st = StripState(on=True)
    segs = [BLACK] * 21
    segs[0:3] = [RED] * 3
    first = strip_commands(5, 21, st, Look(segments=tuple(segs)))
    assert first[0] == protocol.segment_count(5, 21) and first[1] == protocol.gradient_mode(5, False)
    assert len(first) == 2 + 11  # all 21 segments, two per packet
    moved = list(segs)
    moved[0], moved[3] = BLACK, RED  # block moves one segment
    step = strip_commands(5, 21, st, Look(segments=tuple(moved)))
    assert step == [*protocol.segments(5, [BLACK], start=1), *protocol.segments(5, [RED], start=4)]


def test_adjacent_changes_share_a_packet():
    st = StripState(on=True)
    strip_commands(5, 4, st, Look(segments=(BLACK,) * 4))
    cmds = strip_commands(5, 4, st, Look(segments=(RED, RED, BLACK, BLACK)))
    assert cmds == protocol.segments(5, [RED, RED], start=1)


def test_colour_after_segments_leaves_segment_mode():
    st = StripState(on=True)
    strip_commands(5, 4, st, Look(segments=(RED,) * 4))
    cmds = strip_commands(5, 4, st, Look(rgb=RED))
    assert protocol.rgb(5, *RED) in cmds and st.segments is None
    # and segments again need the set-up packets
    again = strip_commands(5, 4, st, Look(segments=(GOLD,) * 4))
    assert again[0] == protocol.segment_count(5, 4)


def test_interleave():
    a = [protocol.power(1, True), protocol.power(1, False)]
    b = [protocol.power(2, True)]
    assert interleave([a, b]) == [a[0], b[0], a[1]]


def test_penguins_goal_frames():
    frames = penguins_goal({"strip.a": 21, "strip.b": 30}, ["bar.1", "bar.2"])
    times = [f.at for f in frames]
    assert times == sorted(times) and times[0] == 0
    assert 11 < times[-1] < 14
    assert frames[0].zones["bar.1"] == Look(rgb=RED) and frames[1].zones["strip.a"] == OFF
    chase = [f for f in frames if f.zones["strip.a"].segments and RED in f.zones["strip.a"].segments]
    assert len(chase) > 10
    assert all(len(f.zones["strip.b"].segments) == 30 for f in chase)
    last = frames[-1].zones
    assert GOLD in last["strip.a"].segments and BLACK in last["strip.a"].segments
    assert {last["bar.1"], last["bar.2"]} == {Look(rgb=GOLD), OFF}
    fast = penguins_goal({"strip.a": 21}, [], speed=2)
    assert abs(fast[-1].at - frames[-1].at / 2) < 0.01


def test_penguins_goal_solid_strips_fast_bars_slow():
    zones = {"strip.a": 12, "strip.b": 12}
    bars = ["bar.1", "bar.2", "bar.3"]
    frames = penguins_goal_solid(zones, bars)
    assert all(look.segments is None for f in frames for look in f.zones.values())
    assert 10 < frames[-1].at < 16
    # the bars change only between phases: red, then gold
    bar_looks = [f.zones["bar.1"] for f in frames]
    changes = sum(1 for a, b in zip(bar_looks, bar_looks[1:], strict=False) if a != b)
    assert changes == 1 and bar_looks[0] == Look(rgb=RED) and bar_looks[-1] == Look(rgb=GOLD)
    # strobe and black-and-gold: both strips identical in every frame
    same = [f.zones["strip.a"] == f.zones["strip.b"] for f in frames]
    assert all(same[:12]) and all(same[-9:])
    # alternating phase: exactly one strip bright at a time
    alt = frames[12:28]
    assert all({f.zones["strip.a"].brightness, f.zones["strip.b"].brightness} == {255, 40} for f in alt)


def test_runner_phase_sends_one_brightness_packet_per_change():
    st_a, st_b = StripState(), StripState()
    frames = penguins_goal_solid({"a": 12, "b": 12}, [])
    sizes = []
    for f in frames:
        sizes.append(len(strip_commands(1, 12, st_a, f.zones["a"])) + len(strip_commands(2, 12, st_b, f.zones["b"])))
    alternating = sizes[13:28]  # after the first alternating frame: brightness only
    assert max(alternating) <= 2


def test_sync_test():
    frames = sync_test({"a": 12, "b": 12}, [], speed=1)
    assert len(frames) == 21 and frames[1].at == 0.5
    assert all(f.zones["a"] == f.zones["b"] for f in frames)
    assert frames[-1].zones["a"] == Look(rgb=RED)
