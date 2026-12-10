"""Show-frame scheduling.

A show is a list of frames, each due at a time offset from the start. Each
frame says what every zone (strip over Bluetooth, bar over Matter) should do
at that moment. `play` sends each frame on time; if it falls behind (a slow
write, a busy event loop), it drops frames that are already superseded rather
than playing them late, so every zone stays in step. The last frame is never
dropped, so a show always ends in its final state.

Pure asyncio, no Home Assistant imports. Wired to services in a later release.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Frame:
    at: float  # seconds from the start of the show
    zones: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class PlayReport:
    sent: int = 0
    skipped: int = 0
    max_late: float = 0.0  # worst lateness of a frame that was sent, seconds


def plan(frames: Iterable[Frame]) -> list[Frame]:
    """Sort by time and check the frames make sense."""
    ordered = sorted(frames, key=lambda f: f.at)
    if not ordered:
        raise ValueError("a show needs at least one frame")
    if ordered[0].at < 0:
        raise ValueError("frame times must not be negative")
    return ordered


async def play(
    frames: Iterable[Frame],
    apply: Callable[[Frame], Awaitable[None]],
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    max_late: float = 0.25,
) -> PlayReport:
    """Send each frame at its time. Returns what was sent and skipped."""
    ordered = plan(frames)
    report = PlayReport()
    start = clock()
    for i, frame in enumerate(ordered):
        wait = start + frame.at - clock()
        if wait > 0:
            await sleep(wait)
        late = clock() - (start + frame.at)
        is_last = i == len(ordered) - 1
        next_due = not is_last and clock() >= start + ordered[i + 1].at
        if late > max_late and next_due:
            report.skipped += 1
            continue
        await apply(frame)
        report.sent += 1
        report.max_late = max(report.max_late, max(0.0, late))
    return report
