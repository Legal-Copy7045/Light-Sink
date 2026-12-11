# Changelog

## 0.7.1 - 2026-12-11

- New `confirmed` option for `play_show` and `speed_test`: each packet waits for the connected strip to acknowledge it before the next is sent, so packets can't bunch up in the Bluetooth proxy and arrive in bursts.
- New `sync_test` show: every strip flashes red/off together once a second for about 10 s (faster with `speed`), for checking by eye whether strips stay in step.
- After a show, the other lights are restored and checked in parallel, not one after another.

## 0.7.0 - 2026-12-11

- Cync groups: setup now reads your Cync groups (their mesh address and members). Existing installs pick them up with **Reconfigure** (log in to Cync again), which also refreshes the device list without losing your choice of lights.
- Shows send one group message when all the strips in a show should look the same and they form a Cync group on their own, so they change at the same moment. Otherwise each strip gets its own message, as before.
- Every show message is sent twice by default (`repeats`), because the mesh drops the odd packet.
- `penguins_goal_solid` reworked: the strips do the fast parts in step (strobe, left/right alternation, gold flashes); the bars do their own slow part (red, then gold), changing only between phases.

## 0.6.2 - 2026-12-11

- Shows send other lights (e.g. Matter under-cabinet bars) at most one change every 0.5 s. A four-a-second strobe left a Matter bar unresponsive until it was power-cycled; the bars now hold red through the fast strobe while the strips flash.
- The restore waits for the show's last light commands to finish, then checks each light really went back and retries up to three times.

## 0.6.1 - 2026-12-10

- Fix: after a show the top strips were left in the show's last frame. The strips report their state to the Cync cloud, so their Cync entities follow the show; strips are now restored from a snapshot taken before the show starts, like the other lights.

## 0.6.0 - 2026-12-10

- New show `penguins_goal_solid`: the Penguins goal show using whole-light commands only (red strobe, a bright red runner travelling light to light over dim red, then alternating black and gold), because segment packets are still being lost on the mesh. Now the first choice in the show list.

## 0.5.0 - 2026-12-10

- Show engine: `light_sink.play_show` plays a show across Light-Sink strips (over Bluetooth, sending only what changed each frame) and any other lights such as Matter under-cabinet bars, in step, then puts every light back. Strips are restored to their existing Cync entity's current state, other lights to a snapshot. `light_sink.stop_show` stops a show early (and still restores).
- First show, `penguins_goal` (about 12 s): red strobe, red chase along the strips, then marching black-and-gold blocks with the bars alternating gold. Speed, segment counts and packet spacing are adjustable.
- The Bluetooth link connects before a show starts, so the first frame isn't late.

## 0.4.0 - 2026-12-10

- Per-segment colours now work: `light_sink.set_segments` was writing every packet to segments 1-2. The byte after 0x4E is the first segment of the packet; with that fixed, all 21 segments of the pantry strip were set individually.
- `set_segments` spaces packets 0.4 s apart and sends everything twice by default (new `delay` and `repeats` options), because the mesh drops back-to-back packets and occasionally single ones.
- Added a decoder for phone Bluetooth captures of the Cync app (not yet exposed as an action).

## 0.3.1 - 2026-12-10

- `light_sink.capture_report` also lists packet-type counts and every command the cloud sent the strip, so commands in an unexpected format show up. Device logins are still never returned.

## 0.3.0 - 2026-12-10

- New testing action `light_sink.capture_report`: reads the capture logs the separate cync_lan integration writes in cloud-passthrough mode and returns only the strip-pattern and effect commands found, so the Cync app's own way of programming sections can be copied. Login codes and all other traffic are left out.

## 0.2.0 - 2026-12-10

- New testing action `light_sink.send_raw`: sends raw mesh commands to one light, to work out how the strips' per-section colours are programmed. Light commands only (power, level/colour, effects, vendor settings); anything that could reset or re-provision a device is refused.

## 0.1.1 - 2026-12-10

- Login: a rejected code now shows what Cync actually said, and is logged (no secrets). A wrong password sends you back to re-enter it instead of blaming the code.
- Pasted codes are cleaned to digits only, so invisible characters copied from the email no longer break them.

## 0.1.0 - 2026-12-10

First version, not yet tried on the real lights.

- Set up from Home Assistant's UI: log in to Cync once (email, password, emailed code), pick the home and the lights. The Cync password is not stored; the mesh key and device list are.
- One shared Bluetooth connection into the Cync mesh, through Home Assistant's own Bluetooth (ESPHome proxies included). Picks the strongest node, reconnects once if the link drops, and lets go of the proxy slot after 5 idle minutes (adjustable).
- New light entities, "<name> (Light-Sink)": on/off, brightness, colour, white temperature, and the strips' built-in effects and music modes. Existing Cync entities are untouched.
- `light_sink.speed_test`: times connecting and sending, without changing any light.
- `light_sink.set_segments` (experimental): per-segment colours on a strip.
- Diagnostics with the mesh key and addresses removed.
