"""The Bluetooth mesh link: one connection that reaches every Cync node.

Holds at most one BLE connection (through whichever Home Assistant Bluetooth
adapter or ESPHome proxy hears a node best), authenticates with the mesh
credentials, sends commands, reconnects once if the link drops mid-send, and
lets the connection go after a period with no commands so the proxy slot is
freed.

Home Assistant specifics (finding the device, opening the connection) are
injected as two callables, which keeps this class testable without Home
Assistant or real hardware.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from cync_lan.ble_mesh import CONTROL_CHAR, BleMeshSession, build_command, encrypt_packet

from .protocol import Command

_LOGGER = logging.getLogger(__name__)


class MeshError(Exception):
    """The mesh could not be reached or used."""


class MeshUnavailable(MeshError):
    """No known Cync node is currently heard by any Bluetooth adapter or proxy."""


class MeshAuthError(MeshError):
    """A node rejected the mesh name/password."""


@dataclass
class LinkStats:
    """Timings from the most recent connection, for the speed test and diagnostics."""

    node: str | None = None
    rssi: int | None = None
    connect_ms: float | None = None
    auth_ms: float | None = None
    connected_at: float | None = None
    connections: int = 0
    reconnects: int = 0
    commands_sent: int = 0
    last_error: str | None = None
    history: list[str] = field(default_factory=list)


# (mac, rssi) of nodes currently heard, best first
CandidateFn = Callable[[], list[tuple[str, int]]]
# opens a GATT connection to the given MAC and returns the client
ConnectFn = Callable[[str], Awaitable[Any]]


def _default_session_factory(client: Any, mac: str, name: str, password: str) -> Any:
    return BleMeshSession(client, mac, name, password)


class MeshLink:
    """A single, shared, self-healing connection into the Cync mesh."""

    def __init__(
        self,
        *,
        mesh_name: str,
        mesh_password: str,
        candidates: CandidateFn,
        connect: ConnectFn,
        idle_timeout: float,
        session_factory: Callable[[Any, str, str, str], Any] = _default_session_factory,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._mesh_name = mesh_name
        self._mesh_password = mesh_password
        self._candidates = candidates
        self._connect = connect
        self._session_factory = session_factory
        self._clock = clock
        self.idle_timeout = idle_timeout

        self._lock = asyncio.Lock()
        self._client: Any = None
        self._session: Any = None
        self._idle_handle: asyncio.TimerHandle | None = None
        self._closing = False
        self.stats = LinkStats()

    # ------------------------------------------------------------------ state

    @property
    def connected(self) -> bool:
        return (
            self._session is not None
            and self._client is not None
            and bool(getattr(self._client, "is_connected", False))
        )

    def on_disconnect(self) -> None:
        """Called by the BLE stack when the link drops."""
        if self._session is not None:
            _LOGGER.debug("Mesh link to %s dropped", _short(self.stats.node))
        self._session = None
        self._client = None

    # ------------------------------------------------------------- connecting

    async def _ensure_connected(self) -> None:
        if self.connected:
            return
        await self._drop()
        heard = self._candidates()
        if not heard:
            raise MeshUnavailable(
                "No Cync node is in range of any Home Assistant Bluetooth adapter or proxy"
            )
        last_exc: Exception | None = None
        for mac, rssi in heard[:3]:
            try:
                await self._open(mac, rssi)
                return
            except MeshAuthError:
                raise
            except Exception as exc:  # noqa: BLE001 - try the next node
                last_exc = exc
                self._record(f"connect to {_short(mac)} failed: {exc}")
                await self._drop()
        raise MeshUnavailable(f"Could not connect to any Cync node: {last_exc}")

    async def _open(self, mac: str, rssi: int) -> None:
        start = self._clock()
        client = await self._connect(mac)
        connected = self._clock()
        self._client = client
        session = self._session_factory(
            client, mac, self._mesh_name, self._mesh_password
        )
        verified = await session.authenticate()
        done = self._clock()
        if not verified:
            await self._drop()
            self.stats.last_error = "mesh credentials rejected"
            raise MeshAuthError(
                "The Cync node rejected the mesh credentials. Remove and re-add "
                "Light-Sink to export them again."
            )
        self._session = session
        self.stats.node = mac
        self.stats.rssi = rssi
        self.stats.connect_ms = round((connected - start) * 1000, 1)
        self.stats.auth_ms = round((done - connected) * 1000, 1)
        self.stats.connected_at = done
        self.stats.connections += 1
        self._record(
            f"connected via {_short(mac)} (rssi {rssi}) in "
            f"{self.stats.connect_ms} ms + auth {self.stats.auth_ms} ms"
        )

    async def _drop(self) -> None:
        client, self._client, self._session = self._client, None, None
        if client is not None:
            try:
                await client.disconnect()
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("Ignoring error while disconnecting: %s", exc)

    # ---------------------------------------------------------------- sending

    async def _write(self, cmd: Command, confirmed: bool) -> None:
        """Write one command.

        Unconfirmed (the default, as cync-lan sends): a GATT write without
        response, which returns as soon as the Bluetooth stack has queued it -
        through a proxy, many can be queued at once and go out in a burst.
        Confirmed: a GATT write *with* response, which returns only when the
        connected node has acknowledged it, so packets go out one at a time.
        (The node acknowledges receipt; relaying through the mesh is still
        unacknowledged.)
        """
        if not confirmed:
            await self._session.send(cmd.target, cmd.opcode, cmd.data)
            return
        session = self._session
        packet = build_command(session._counter, cmd.target, cmd.opcode, cmd.data)
        session._counter = 1 if session._counter >= 0xFFFF else session._counter + 1
        encrypted = encrypt_packet(session._session_key, session._address, packet)
        await self._client.write_gatt_char(CONTROL_CHAR, bytes(encrypted), response=True)

    async def send(
        self, commands: Iterable[Command], *, pace: float = 0.0, confirmed: bool = False
    ) -> int:
        """Send commands in order. Returns how many were written.

        Writes are fire-and-forget (the mesh sends no acknowledgement). If the
        link drops part way, it reconnects once and sends the rest.
        """
        pending = list(commands)
        if not pending:
            return 0
        async with self._lock:
            self._cancel_idle()
            sent = 0
            retried = False
            try:
                while pending:
                    await self._ensure_connected()
                    try:
                        while pending:
                            cmd = pending[0]
                            await self._write(cmd, confirmed)
                            pending.pop(0)
                            sent += 1
                            self.stats.commands_sent += 1
                            if pace and pending:
                                await asyncio.sleep(pace)
                    except MeshAuthError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        if retried:
                            self.stats.last_error = str(exc)
                            raise MeshError(f"Mesh write failed after reconnect: {exc}") from exc
                        retried = True
                        self.stats.reconnects += 1
                        self._record(f"write failed ({exc}); reconnecting")
                        await self._drop()
            finally:
                self._schedule_idle()
            return sent

    # ------------------------------------------------------------------- idle

    def _cancel_idle(self) -> None:
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None

    def _schedule_idle(self) -> None:
        self._cancel_idle()
        if self._closing or self._client is None:
            return
        loop = asyncio.get_running_loop()
        self._idle_handle = loop.call_later(
            self.idle_timeout, lambda: loop.create_task(self._idle_disconnect())
        )

    async def _idle_disconnect(self) -> None:
        async with self._lock:
            self._idle_handle = None
            if self._client is not None:
                self._record("idle; releasing the Bluetooth connection")
                await self._drop()

    async def close(self) -> None:
        self._closing = True
        self._cancel_idle()
        async with self._lock:
            await self._drop()

    async def connect(self) -> None:
        """Open and log in now (e.g. before a show), instead of on the first command."""
        async with self._lock:
            self._cancel_idle()
            try:
                await self._ensure_connected()
            finally:
                self._schedule_idle()

    async def disconnect(self) -> None:
        """Drop the connection now (the next command reconnects)."""
        async with self._lock:
            self._cancel_idle()
            await self._drop()

    # ------------------------------------------------------------ speed test

    async def speed_test(
        self, commands: list[Command], *, fresh_connection: bool = True, confirmed: bool = False
    ) -> dict[str, Any]:
        """Time connecting, authenticating and sending `commands` back to back."""
        if fresh_connection:
            await self.disconnect()
        async with self._lock:
            self._cancel_idle()
            try:
                start = self._clock()
                await self._ensure_connected()
                ready = self._clock()
                for cmd in commands:
                    await self._write(cmd, confirmed)
                    self.stats.commands_sent += 1
                end = self._clock()
            finally:
                self._schedule_idle()
        elapsed = end - ready
        return {
            "node": self.stats.node,
            "rssi": self.stats.rssi,
            "connect_ms": self.stats.connect_ms if fresh_connection else 0.0,
            "auth_ms": self.stats.auth_ms if fresh_connection else 0.0,
            "ready_ms": round((ready - start) * 1000, 1),
            "commands": len(commands),
            "send_ms": round(elapsed * 1000, 1),
            "ms_per_command": round(elapsed * 1000 / len(commands), 2) if commands else None,
            "commands_per_second": round(len(commands) / elapsed, 1) if elapsed > 0 else None,
        }

    # ---------------------------------------------------------------- helpers

    def _record(self, text: str) -> None:
        _LOGGER.debug("Mesh: %s", text)
        self.stats.history.append(text)
        del self.stats.history[:-20]


def _short(mac: str | None) -> str:
    """Last two octets only, so logs don't carry whole device addresses."""
    if not mac:
        return "?"
    return "…" + mac[-5:]
