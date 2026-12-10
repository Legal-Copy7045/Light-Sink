# Strip segments: what testing has shown (10 Dec 2026)

Tested on a Cync Full Color Dynamic Effects strip (the Cync app's Segment Control shows 7 segments for it).
Message: opcode 0xF7, payload `4E <byte2> <pos> R G B <pos> R G B` (cync-lan's layout).

- `4E FF n` (segment count) and `4E 00 0/1` (gradient) are accepted; neither restarts the strip.
- The byte after `4E` is NOT a constant 1: it behaves as the first segment the message writes.
  Sending `4E 01 01 ...`, `4E 03 03 ...` gave segments 1-4 in the right colours; with byte2 = 1 on every
  message, each message overwrote segments 1-2.
- Messages sent back to back are lost; 0.35-0.4 s between messages worked.
- With segment count 4 the strip repeated a 4-segment pattern along its length (about 6 LEDs per segment),
  with every other copy dimmer.
- Segments 5-7 have not shown up yet (open question; the last paced test was not checked).
- The Cync app's Segment Control works only over Bluetooth, so a cloud passthrough capture cannot see it.
- A plain colour or white command returns the strip to normal.

Next: check segments 5-7 alone with pacing; then update `protocol.segments` to put the start segment in
byte 2 and pace messages in `set_segments`.
