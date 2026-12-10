# Light-Sink

A Home Assistant custom integration that controls GE Cync light strips **locally**, over the Cync Bluetooth mesh, through Home Assistant's own Bluetooth (local adapters and ESPHome Bluetooth proxies). No Cync cloud round trip per command, so light shows can run in step.

It adds its own light entities alongside whatever Cync integration you already have. It does not change, rename or take over existing entities.

## What works, and what is not yet proven

Nothing here has been run against real lights yet. The protocol comes from [cync-lan-lib](https://github.com/Proxy-alt/cync-lan-lib), whose author confirmed on hardware: the mesh login, power, brightness, and that one connection reaches every node. Light-Sink's own code is covered by tests against a simulated node.

| Feature | Status |
|---|---|
| Mesh login, on/off, brightness | Confirmed by cync-lan-lib on hardware; untested here |
| Colour, white temperature | Documented layout, not yet seen working over Bluetooth |
| Factory effects and music modes | Documented layout, not yet seen working over Bluetooth |
| Per-segment colours (`set_segments`) | Experimental |

State is assumed (what Light-Sink last sent). The mesh doesn't acknowledge commands and Light-Sink does not ask for status reports, because subscribing can drop the connection on some firmware.

## Install

1. HACS → three dots → Custom repositories → add this repository's URL, type **Integration**. (The repository is private, so HACS's GitHub login must have access to it.)
2. Install **Light-Sink** in HACS.
3. Restart Home Assistant.
4. Settings → Devices & services → Add integration → **Light-Sink**.
5. Enter your Cync email and password. Cync emails a code; enter it. Pick the home and the lights.

## Using it

- Each chosen light appears as a new entity, e.g. `light.kitchen_left_strip_light_sink`, with the effects in its effect list.
- **Speed test**: Developer tools → Actions → `light_sink.speed_test` → Perform action. It sends commands to an unused mesh address, so no light changes, and reports connect, login and per-command times.
- **Segments** (experimental): `light_sink.set_segments` with `colors: ["#ff0000", "#000000", "#ffb81c"]`.
- Options: which lights have entities, and how long an idle Bluetooth connection is kept (default 300 s).

## Privacy and security

- The Cync password and login token are used once, during setup, and not stored.
- The mesh name and mesh key are stored in Home Assistant's config entry (like any integration's credentials). They are redacted from diagnostics and never logged.

## Development

```
pip install -r requirements_test.txt
pytest
```

Tests use synthetic data only.

Third-party notices: [NOTICE.md](NOTICE.md).
