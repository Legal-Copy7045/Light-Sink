# What the Cync strips can and can't do over Bluetooth (Dec 2026)

Tested on three Cync Full Color Dynamic Effects strips through Home Assistant's ESPHome Bluetooth proxy.

## Works reliably
- Mesh login with the exported credentials; one connection reaches every strip (mesh relay).
- On/off, brightness, RGB colour, white temperature.
- Factory effects (e.g. Rainbow) and music modes (each controller reacts to its own microphone).
- Per-segment colour: the pantry strip has 21 segments (the Cync app shows 7), the top strips most likely 12
  (app shows 4). Segment packets are lossy: space them ~0.4 s and send twice.
- Cync group addressing (one packet to a Cync group's mesh address) is accepted.
- Restoring lights after a show from a snapshot taken before it.

## Doesn't work
- Timed effects. A 1 Hz red/off flash, sent exactly on time as one group packet per change, came out
  uneven on each strip and out of step between strips. The delay and jitter are in the strips/mesh
  (fades on change, variable relay delay), not in Home Assistant. Confirmed (acknowledged) writes made no
  visible difference and add ~0.1 s per packet.
- Matter under-cabinet bars: a four-a-second strobe left one unresponsive until power-cycled; they also
  respond with their own variable delay. Fine for changes every few seconds.

## Conclusion
Light-Sink is good for local colour/white/effects/music control and slow scene changes. Synchronised light
shows need different hardware (e.g. WLED controllers with addressable strip, driven by DDP/E1.31).
