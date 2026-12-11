"""Show definitions and the strip "send only what changed" logic.

A show is a list of `show.Frame`s. Each frame maps a zone name to a `Look`:
the state that zone should have from that moment. Zones are either Light-Sink
strips (driven over the Bluetooth mesh) or any other Home Assistant light
(driven through its own integration, e.g. Matter bars).

Pure: no Home Assistant imports, so shows and diffs are unit tested.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import protocol
from .show import Frame

RGB = tuple[int, int, int]

RED: RGB = (255, 0, 0)
BLACK: RGB = (0, 0, 0)
# Penguins gold. Pure yellow-gold renders greenish on these strips, so this
# leans orange; tune once colour correction exists.
GOLD: RGB = (255, 150, 0)


@dataclass(frozen=True)
class Look:
    """What one zone shows. `segments` only applies to strips."""

    on: bool = True
    rgb: RGB | None = None
    brightness: int = 255  # HA scale 0-255
    segments: tuple[RGB, ...] | None = None


OFF = Look(on=False)


# ------------------------------------------------------------------ strips


@dataclass
class StripState:
    """What Light-Sink last sent a strip during a show."""

    on: bool | None = None
    rgb: RGB | None = None
    brightness: int | None = None
    segments: list[RGB] | None = None
    segment_setup: bool = False


def strip_commands(
    mesh_id: int, segment_count: int, state: StripState, look: Look
) -> list[protocol.Command]:
    """Commands that take a strip from `state` to `look`; updates `state`."""
    cmds: list[protocol.Command] = []
    if not look.on:
        if state.on is not False:
            cmds.append(protocol.power(mesh_id, False))
            state.on = False
        return cmds

    if state.on is not True:
        cmds.append(protocol.power(mesh_id, True))
        state.on = True

    if look.segments is not None:
        wanted = _fit(list(look.segments), segment_count)
        if not state.segment_setup or state.segments is None:
            cmds.append(protocol.segment_count(mesh_id, segment_count))
            cmds.append(protocol.gradient_mode(mesh_id, False))
            state.segment_setup = True
            changed = list(range(segment_count))
        else:
            changed = [i for i in range(segment_count) if wanted[i] != state.segments[i]]
        cmds.extend(_segment_packets(mesh_id, wanted, changed))
        state.segments = wanted
        state.rgb = None
        return cmds

    # Whole-strip colour. A colour command also takes the strip out of
    # segment mode (seen on hardware), so segment state is forgotten.
    if look.rgb is not None and (look.rgb != state.rgb or state.segments is not None):
        cmds.append(protocol.rgb(mesh_id, *look.rgb))
        state.rgb = look.rgb
    if look.brightness != state.brightness:
        cmds.append(protocol.brightness(mesh_id, protocol.ha_to_percent(look.brightness)))
        state.brightness = look.brightness
    state.segments = None
    state.segment_setup = False
    return cmds


def _fit(colours: list[RGB], count: int) -> list[RGB]:
    if len(colours) >= count:
        return colours[:count]
    return colours + [BLACK] * (count - len(colours))


def _segment_packets(mesh_id: int, colours: list[RGB], changed: list[int]) -> list[protocol.Command]:
    """Packets for the changed segment indexes (0-based), pairing neighbours."""
    out: list[protocol.Command] = []
    i = 0
    while i < len(changed):
        idx = changed[i]
        if i + 1 < len(changed) and changed[i + 1] == idx + 1:
            out.extend(protocol.segments(mesh_id, [colours[idx], colours[idx + 1]], start=idx + 1))
            i += 2
        else:
            out.extend(protocol.segments(mesh_id, [colours[idx]], start=idx + 1))
            i += 1
    return out


def interleave(per_strip: list[list[protocol.Command]]) -> list[protocol.Command]:
    """Round-robin across strips so they change together, not one after another."""
    out: list[protocol.Command] = []
    longest = max((len(c) for c in per_strip), default=0)
    for i in range(longest):
        for cmds in per_strip:
            if i < len(cmds):
                out.append(cmds[i])
    return out


# ------------------------------------------------------------------- shows


def penguins_goal(
    strips: dict[str, int], lights: list[str], *, speed: float = 1.0
) -> list[Frame]:
    """Red strobe, red chase along the strips, then marching black and gold.

    `strips` maps strip zone -> segment count; `lights` are other lights (the
    under-cabinet bars). `speed` > 1 plays faster.
    """
    step = 1.0 / max(0.25, speed)
    frames: list[Frame] = []
    t = 0.0

    # 1. Red strobe: 12 flashes-worth of on/off, 0.25 s each.
    for i in range(12):
        look = Look(rgb=RED) if i % 2 == 0 else OFF
        frames.append(Frame(t, {z: look for z in [*strips, *lights]}))
        t += 0.25 * step

    # 2. Red chase: a 3-segment red block runs the length of each strip.
    chase_steps = 22
    for k in range(chase_steps):
        zones: dict[str, Look] = {}
        for zone, count in strips.items():
            head = round(k * (count + 2) / (chase_steps - 1))
            segs = [RED if head - 2 <= s <= head else BLACK for s in range(count)]
            zones[zone] = Look(segments=tuple(segs))
        for light in lights:
            zones[light] = Look(rgb=RED)
        frames.append(Frame(t, zones))
        t += 0.25 * step

    # 3. Black and gold: 3-segment blocks marching along; bars alternate.
    for k in range(8):
        zones = {}
        for zone, count in strips.items():
            shift = 3 * k
            segs = [GOLD if ((s + shift) // 3) % 2 == 0 else BLACK for s in range(count)]
            zones[zone] = Look(segments=tuple(segs))
        for n, light in enumerate(lights):
            zones[light] = Look(rgb=GOLD) if (n + k) % 2 == 0 else OFF
        frames.append(Frame(t, zones))
        t += 0.5 * step

    # Hold the last look briefly before the restore.
    frames.append(Frame(t, frames[-1].zones))
    return frames


def penguins_goal_solid(
    strips: dict[str, int], lights: list[str], *, speed: float = 1.0
) -> list[Frame]:
    """The Penguins goal show using whole-light commands only (no segments).

    The strips do the fast parts in step (sent as one group message when the
    strips form a Cync group); the other lights (slow Matter bars) do their own
    slow part and change only between phases.
      1. Goal: strips strobe red together; lights solid red (3 s).
      2. Strips flash red alternately, left/right; lights stay red (about 5 s).
      3. Black and gold: strips flash gold together; lights solid gold (4 s).
    """
    step = 1.0 / max(0.25, speed)
    names = list(strips)
    frames: list[Frame] = []
    t = 0.0

    def add(strip_looks: dict[str, Look], light_look: Look, dt: float) -> None:
        nonlocal t
        frames.append(Frame(t, {**strip_looks, **{light: light_look for light in lights}}))
        t += dt * step

    red, gold = Look(rgb=RED), Look(rgb=GOLD)
    for i in range(12):
        add({z: red if i % 2 == 0 else OFF for z in names}, red, 0.25)

    bright, dim = Look(rgb=RED, brightness=255), Look(rgb=RED, brightness=40)
    for k in range(16):
        add({z: bright if (n + k) % 2 == 0 else dim for n, z in enumerate(names)}, red, 0.3)

    for k in range(8):
        add({z: gold if k % 2 == 0 else OFF for z in names}, gold, 0.5)

    frames.append(Frame(t, frames[-1].zones))
    return frames


def sync_test(strips: dict[str, int], lights: list[str], *, speed: float = 1.0) -> list[Frame]:
    """Every strip (and light) flashes red / off together: 1 flash a second at
    speed 1, for about 10 s. For judging by eye whether the strips stay in step."""
    step = 1.0 / max(0.25, speed)
    zones = [*strips, *lights]
    frames = [
        Frame(i * 0.5 * step, {z: Look(rgb=RED) if i % 2 == 0 else OFF for z in zones})
        for i in range(int(20 * max(0.25, speed)))
    ]
    frames.append(Frame(len(frames) * 0.5 * step, {z: Look(rgb=RED) for z in zones}))
    return frames


SHOWS = {"sync_test": sync_test, "penguins_goal": penguins_goal, "penguins_goal_solid": penguins_goal_solid}
