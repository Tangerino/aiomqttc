"""The MQTT conformance suite as part of the unit tests (CPython only).

Two things are checked. That the scripted broker catches a client that breaks
the protocol: a checker nobody has seen fail proves nothing. And that aiomqttc
passes every scenario. The broker needs CPython, so on MicroPython these tests
return at once; there the client half runs with ``run_conformance.py --dut``.
"""

import asyncio
import struct
import sys

_CPYTHON = sys.implementation.name == "cpython"


def _s(data):
    return struct.pack("!H", len(data)) + data


def _failed(run):
    return sorted(req for req, c in run.checks.items() if c["fail"])


def _assert_fails(run, *reqs):
    failed = _failed(run)
    for req in reqs:
        if req not in failed:
            raise AssertionError(f"{req} not flagged in {run.name}; flagged: {failed}")


async def _wrong_client():
    """Speaks raw MQTT, wrong on purpose. Returns the broker with its runs."""
    from tests.conformance import broker as B
    from tests.conformance import broker_side

    b = B.Broker(broker_side.SCRIPTS, "127.0.0.1", 0, 1.0)
    port = await b.start()
    # Kept open until the end: a connection that is garbage collected closes,
    # and the broker would see that instead of what is being tested.
    open_connections = []

    async def connect(client_id, flags=0x02, extra=b""):
        r, w = await asyncio.open_connection("127.0.0.1", port)
        open_connections.append(w)
        body = _s(b"MQTT") + bytes([4, flags]) + struct.pack("!H", 60)
        w.write(B.encode(B.CONNECT, 0, body + _s(client_id) + extra))
        await w.drain()
        await r.readexactly(4)  # CONNACK
        return w

    # CONNECT: reserved flag, Will QoS and Will Retain without Will Flag,
    # Password without User Name, bytes the flags do not announce.
    w = await connect(
        b"cf-publish_qos0", 0x01 | 0x02 | 0x08 | 0x20 | 0x40, _s(b"pw") + b"junk"
    )
    # PUBLISH QoS 0 with DUP and a wildcard, then one with a Packet Identifier.
    w.write(B.encode(B.PUBLISH, 0x08, _s(b"cf/+/x") + b"hello"))
    w.write(B.encode(B.PUBLISH, 0x01, _s(b"cf/q0/retain") + b"\x00\x07r"))
    for _ in range(4):
        w.write(B.encode(B.PUBLISH, 0, _s(b"t") + b"p"))
    # DISCONNECT with a flag set, and a packet after it.
    w.write(B.encode(B.DISCONNECT, 1))
    w.write(B.encode(B.PINGREQ, 0))
    await w.drain()

    # SUBSCRIBE: wrong flags, Packet Identifier 0, QoS 3, misplaced wildcards.
    w = await connect(b"cf-subscribe_receive")
    w.write(B.encode(B.SUBSCRIBE, 0, struct.pack("!H", 0) + _s(b"a/#/b+") + bytes([3])))
    await w.drain()

    # QoS 1: the same PUBLISH sent twice without DUP, and never acknowledged.
    w = await connect(b"cf-qos1_puback_delayed")
    for _ in range(2):
        w.write(
            B.encode(B.PUBLISH, 0x02, _s(b"cf/q1/slow") + struct.pack("!H", 9) + b"x")
        )
    await w.drain()

    # Keep Alive of 60 s, but the scenario's broker waits for a PINGREQ.
    await connect(b"cf-keepalive_ping")

    # A connection that does not start with CONNECT.
    _, w = await asyncio.open_connection("127.0.0.1", port)
    open_connections.append(w)
    w.write(B.encode(B.PINGREQ, 0))
    await w.drain()

    await b.wait(list(b.runs), 6)
    await b.stop()
    for w in open_connections:
        w.close()
    return b


def test_broker_flags_a_client_that_breaks_the_protocol():
    if not _CPYTHON:
        return
    b = asyncio.run(_wrong_client())
    _assert_fails(
        b.runs["publish_qos0"],
        "MQTT-2.2.2-1",
        "MQTT-2.3.1-5",
        "MQTT-3.1.2-3",
        "MQTT-3.1.2-11",
        "MQTT-3.1.2-13",
        "MQTT-3.1.2-15",
        "MQTT-3.1.2-18",
        "MQTT-3.1.2-22",
        "MQTT-3.1.3-1",
        "MQTT-3.3.1-2",
        "MQTT-3.3.2-2",
        "MQTT-3.14.4-2",
        "MQTT-4.3.1-1",
        "MQTT-4.7.1-1",
    )
    _assert_fails(
        b.runs["subscribe_receive"],
        "MQTT-2.3.1-1",
        "MQTT-3.8.1-1",
        "MQTT-3.8.3-4",
        "MQTT-4.7.1-2",
        "MQTT-4.7.1-3",
    )
    _assert_fails(b.runs["qos1_puback_delayed"], "MQTT-3.3.1-1")
    _assert_fails(b.runs["keepalive_ping"], "MQTT-3.1.2-23")
    if not any("MQTT-3.1.0-1" in o for o in b.orphans):
        raise AssertionError(f"first packet not CONNECT went unnoticed: {b.orphans}")


def test_every_statement_the_suite_checks_is_in_the_specification():
    if not _CPYTHON:
        return
    import run_conformance
    from tests.conformance import report

    rep = run_conformance.local_report(only=["connect_full", "subscribe_receive"])
    unknown = report.unknown_requirements(rep)
    if unknown:
        raise AssertionError(f"not statements of MQTT 3.1.1: {unknown}")


def test_aiomqttc_passes_every_conformance_scenario():
    if not _CPYTHON:
        return
    import run_conformance

    rep = run_conformance.local_report()
    problems = []
    for s in rep["scenarios"]:
        if s["ok"]:
            continue
        failed = [req for req, c in s["checks"].items() if c["fail"]]
        client = s["client_side"]["error"] if s["client_side"] else "no result"
        problems.append(f"{s['scenario']}: {failed or s.get('error') or client}")
    if problems or rep["orphans"]:
        raise AssertionError("; ".join(problems + rep["orphans"]))
