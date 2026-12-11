import asyncio

import pytest

from custom_components.light_sink import protocol
from custom_components.light_sink.mesh import MeshAuthError, MeshError, MeshLink, MeshUnavailable

from .fakes import MESH_NAME, MESH_PASSWORD, NODE_A, NODE_B, FakeNode


def expect(cmds) -> list[tuple[int, int, bytes]]:
    """What the fake node should decrypt: the payload plus the packet's zero padding."""
    return [(c.target, c.opcode, c.data + bytes(10 - len(c.data))) for c in cmds]


def make_link(nodes: dict[str, FakeNode], heard: list[tuple[str, int]], **kw):
    opened: list[FakeNode] = []

    async def connect(mac: str):
        node = nodes[mac]
        if isinstance(node, Exception):
            raise node
        node.is_connected = True
        opened.append(node)
        return node

    link = MeshLink(
        mesh_name=kw.pop("name", MESH_NAME),
        mesh_password=kw.pop("password", MESH_PASSWORD),
        candidates=lambda: list(heard),
        connect=connect,
        idle_timeout=kw.pop("idle_timeout", 60),
    )
    return link, opened


async def test_sends_real_encrypted_commands_through_best_node():
    a, b = FakeNode(NODE_A), FakeNode(NODE_B)
    link, opened = make_link({NODE_A: a, NODE_B: b}, [(NODE_B, -50), (NODE_A, -70)])
    cmds = [protocol.power(12, True), protocol.rgb(12, 255, 0, 0), protocol.effect(7, "Rainbow")]
    assert await link.send(cmds) == 3
    assert opened == [b]
    assert b.commands == expect(cmds)
    assert link.stats.node == NODE_B and link.stats.connections == 1
    await link.close()
    assert b.disconnects == 1


async def test_reuses_the_connection():
    a = FakeNode(NODE_A)
    link, opened = make_link({NODE_A: a}, [(NODE_A, -60)])
    await link.send([protocol.power(1, True)])
    await link.send([protocol.power(1, False)])
    assert len(opened) == 1 and len(a.commands) == 2
    await link.close()


async def test_wrong_credentials_raise_and_release_the_slot():
    a = FakeNode(NODE_A)
    link, _ = make_link({NODE_A: a}, [(NODE_A, -60)], password="wrong-password")
    with pytest.raises(MeshAuthError):
        await link.send([protocol.power(1, True)])
    assert a.disconnects == 1 and a.commands == []
    assert not link.connected


async def test_nothing_in_range():
    link, _ = make_link({}, [])
    with pytest.raises(MeshUnavailable):
        await link.send([protocol.power(1, True)])


async def test_falls_back_to_next_node():
    b = FakeNode(NODE_B)
    link, opened = make_link(
        {NODE_A: RuntimeError("proxy busy"), NODE_B: b}, [(NODE_A, -40), (NODE_B, -80)]
    )
    await link.send([protocol.power(3, True)])
    assert opened == [b] and len(b.commands) == 1
    await link.close()


async def test_reconnects_once_when_link_drops_mid_send():
    a = FakeNode(NODE_A)
    link, opened = make_link({NODE_A: a}, [(NODE_A, -60)])
    await link.send([protocol.power(1, True)])
    a.fail_writes = 1
    cmds = [protocol.brightness(1, 10), protocol.brightness(1, 20)]
    assert await link.send(cmds) == 2
    # every command arrives exactly once, in order
    assert a.commands[1:] == expect(cmds)
    assert len(opened) == 2 and link.stats.reconnects == 1
    await link.close()


async def test_gives_up_after_second_failure():
    a = FakeNode(NODE_A)
    link, _ = make_link({NODE_A: a}, [(NODE_A, -60)])
    a.fail_writes = 5
    with pytest.raises(MeshError):
        await link.send([protocol.power(1, True)])
    await link.close()


async def test_idle_connection_is_released():
    a = FakeNode(NODE_A)
    link, _ = make_link({NODE_A: a}, [(NODE_A, -60)], idle_timeout=0.02)
    await link.send([protocol.power(1, True)])
    assert link.connected
    await asyncio.sleep(0.1)
    assert not link.connected and a.disconnects == 1
    # and the next command reconnects
    await link.send([protocol.power(1, False)])
    assert link.connected
    await link.close()


async def test_speed_test_reports_rates():
    a = FakeNode(NODE_A)
    link, _ = make_link({NODE_A: a}, [(NODE_A, -55)])
    result = await link.speed_test([protocol.power(999, True)] * 20)
    assert result["commands"] == 20 and len(a.commands) == 20
    assert result["rssi"] == -55
    assert result["commands_per_second"] is None or result["commands_per_second"] > 0
    assert all(c[0] == 999 for c in a.commands)
    await link.close()


async def test_confirmed_writes_use_write_with_response_and_same_encryption():
    a = FakeNode(NODE_A)
    link, _ = make_link({NODE_A: a}, [(NODE_A, -60)])
    cmds = [protocol.power(12, True), protocol.rgb(12, 255, 0, 0), protocol.power(12, False)]
    await link.send(cmds[:1])
    await link.send(cmds[1:], confirmed=True)
    assert a.commands == expect(cmds)  # decrypts correctly, counter continues
    assert a.confirmed_writes == 2
    await link.close()
