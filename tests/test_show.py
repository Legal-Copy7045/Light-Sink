import pytest

from custom_components.light_sink.show import Frame, play, plan


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.now += seconds


def test_plan_sorts_and_validates():
    frames = plan([Frame(1.0), Frame(0.0), Frame(0.5)])
    assert [f.at for f in frames] == [0.0, 0.5, 1.0]
    with pytest.raises(ValueError):
        plan([])
    with pytest.raises(ValueError):
        plan([Frame(-1)])


async def test_frames_play_on_time():
    clock = FakeClock()
    sent = []

    async def apply(frame):
        sent.append((round(clock.now - 100.0, 3), frame.zones))

    frames = [Frame(0.0, {"strip": "red"}), Frame(0.5, {"strip": "off"}), Frame(1.0, {"strip": "red"})]
    report = await play(frames, apply, clock=clock, sleep=clock.sleep)
    assert sent == [(0.0, {"strip": "red"}), (0.5, {"strip": "off"}), (1.0, {"strip": "red"})]
    assert report.sent == 3 and report.skipped == 0 and report.max_late == 0


async def test_slow_sends_drop_superseded_frames_but_not_the_last():
    clock = FakeClock()
    sent = []

    async def slow_apply(frame):
        sent.append(frame.at)
        clock.now += 0.7  # each send takes longer than the frame spacing

    frames = [Frame(i * 0.2) for i in range(6)]  # 0.0 .. 1.0
    report = await play(frames, slow_apply, clock=clock, sleep=clock.sleep, max_late=0.1)
    assert sent[0] == 0.0
    assert sent[-1] == 1.0  # final state always sent
    assert report.skipped > 0
    assert report.sent + report.skipped == 6


async def test_late_but_not_superseded_frame_is_still_sent():
    clock = FakeClock()
    sent = []

    async def apply(frame):
        sent.append(frame.at)
        clock.now += 0.3

    report = await play([Frame(0.0), Frame(0.1), Frame(5.0)], apply, clock=clock, sleep=clock.sleep, max_late=0.1)
    # frame 0.1 is 0.2 s late but the next frame isn't due, so it is sent
    assert sent == [0.0, 0.1, 5.0] and report.skipped == 0
