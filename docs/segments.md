# Strip segments: what testing has shown (10 Dec 2026)

**Working:** the pantry strip has 21 addressable segments, and all 21 were set individually (three rainbows end to end).

Tested on a Cync Full Color Dynamic Effects strip (the Cync app's Segment Control shows 7 segments for it).
Message: opcode 0xF7, payload `4E <byte2> <pos> R G B <pos> R G B` (cync-lan's layout).

- `4E FF n` (segment count) and `4E 00 0/1` (gradient) are accepted; neither restarts the strip.
- The byte after `4E` is NOT a constant 1: it behaves as the first segment the message writes.
  Sending `4E 01 01 ...`, `4E 03 03 ...` gave segments 1-4 in the right colours; with byte2 = 1 on every
  message, each message overwrote segments 1-2.
- Messages sent back to back are lost; 0.35-0.4 s between messages worked.
- With segment count 4 the strip repeated a 4-segment pattern along its length (about 6 LEDs per segment),
  with every other copy dimmer.
- Segment count 21 covers the whole pantry strip (the Cync app's Segment Control shows 7, which seems to group them).
- Even with 0.4 s pacing, a few packets in a long run were lost (positions 13-16 twice running), so every
  packet is now sent twice by default; a third resend fixed the gap. Writing a segment twice is harmless.
- Mixed colours look off on these LEDs (yellow greenish, orange and magenta pinkish); the bytes are right.
- The Cync app's Segment Control works only over Bluetooth, so a cloud passthrough capture cannot see it.
- A plain colour or white command returns the strip to normal.

Done in 0.4.0: `protocol.segments` puts the first segment in byte 2; `set_segments` paces packets
(0.4 s) and sends everything twice. Next: per-strip segment counts (the top strips may differ), colour
correction, and chase frames for the show engine.
