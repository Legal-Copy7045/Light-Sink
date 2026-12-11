"""Constants for Light-Sink."""

from __future__ import annotations

DOMAIN = "light_sink"

# Config entry data keys
CONF_HOME_ID = "home_id"
CONF_HOME_NAME = "home_name"
CONF_MESH_NAME = "mesh_name"
CONF_MESH_PASSWORD = "mesh_password"
CONF_DEVICES = "devices"
CONF_SELECTED = "selected_devices"
CONF_GROUPS = "groups"

# Options
CONF_IDLE_TIMEOUT = "idle_timeout"
DEFAULT_IDLE_TIMEOUT = 300  # seconds a BLE connection is held after the last command
MIN_IDLE_TIMEOUT = 30
MAX_IDLE_TIMEOUT = 3600

# Device dict keys stored in the config entry (one per Cync device)
DEV_MESH_ID = "mesh_id"
DEV_NAME = "name"
DEV_MAC = "mac"
DEV_TYPE = "device_type"
DEV_FIRMWARE = "firmware"

# Cync colour temperature is a 0-100 scale across the device's kelvin range.
MIN_KELVIN = 2000
MAX_KELVIN = 7000

# Services
SERVICE_SPEED_TEST = "speed_test"
SERVICE_SET_SEGMENTS = "set_segments"
SERVICE_SEND_RAW = "send_raw"
SERVICE_CAPTURE_REPORT = "capture_report"
SERVICE_PLAY_SHOW = "play_show"
SERVICE_STOP_SHOW = "stop_show"

# Mesh id used for the silent speed test. Commands to an address no device
# holds are relayed and ignored, so they measure the link without changing
# any light. Chosen from the top of the 0-999 id range that Cync uses.
SILENT_TEST_TARGET = 999
