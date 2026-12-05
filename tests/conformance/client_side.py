"""Client half of every conformance scenario. Must stay MicroPython compatible.

Each scenario is a coroutine ``fn(adapter, host, port)`` that only uses the
adapter API, so it runs unchanged against any client. The broker half with the
same name lives in ``broker_side.py`` and is picked by the client id
(``cf-<scenario>``), which is all the two halves need to find each other, on
one machine or with the client running on a board.
"""

import asyncio
import gc
import json

from .perf import Perf, mem_alloc, mem_free, platform_info, ticks_diff, ticks_us

CID_PREFIX = "cf-"
REPORT = "report"
REPORT_TOPIC = "cf/report"
SCENARIO_TIMEOUT_S = 60

# Values shared with the broker half, which checks them on the wire.
FULL_KEEPALIVE = 1234
FULL_USER = "usuário"
FULL_PASSWORD = "p@ss wörd"
FULL_WILL = {"topic": "cf/will", "message": b"gone", "qos": 1, "retain": True}

PUB_QOS0 = [
    ("cf/q0", b"hello", False),
    ("cf/q0/retain", b"r", True),
    ("cf/q0/empty", b"", False),
    ("cf/q0/ção", b"utf-8 topic", False),
    ("cf/q0/bin", bytes(range(256)), False),  # 2-byte remaining length
    ("cf/q0/big", b"x" * 17000, False),  # 3-byte remaining length
]
PUB_QOS1 = [
    ("cf/q1", b"one", False),
    ("cf/q1/retain", b"two", True),
    ("cf/q1/bin", bytes(range(256)) + b"\x00\xff", False),
]

SUBS = [("cf/in/a", 0), ("cf/in/+", 1)]
INBOUND = [("cf/in/a", b"m0", 0), ("cf/in/b", b"m1", 1)]
UNSUB = "cf/in/a"

BURST_PAYLOAD = b"0123456789abcdef" * 4  # 64 bytes
BURST_QOS0 = 50
BURST_QOS1 = 10
BURST_IN = 50
BURST_IN_TOPIC = "cf/perf/in"


KEEPALIVE_S = 2
SILENT_HOLD_S = KEEPALIVE_S * 4  # how long a client faces a silent broker
SLOW_PUBACK_S = 0.3
LOST = ("cf/q1/lost", b"must arrive once the link is back")
RESEND_WAIT_S = 2
AFTER_DROP = ("cf/after", b"back")


# Robustness: what the broker sends, and what only the client can judge.
EDGE_INBOUND = [
    ("cf/in/\ufeffbom", b"bom", "MQTT-1.5.3-3"),
    ("cf/in/empty", b"", "api:inbound empty payload"),
    ("cf/in/bin", bytes(range(256)), "api:inbound binary payload"),
    ("cf/in/big", b"y" * 20000, "api:inbound 20 kB payload"),
    ("cf/in/\u00e7\u00e3o", b"utf-8 topic", "api:inbound non-ASCII topic"),
]
FRAMED_JOINED = [("cf/in/j1", b"one"), ("cf/in/j2", b"two"), ("cf/in/j3", b"three")]
FRAMED_SPLIT = ("cf/in/split", b"s" * 300)
FRAMING = "\u00a72 packets joined or split by the transport"
SUB_LOWER = ("cf/in/lower", "api:subscribe granted a lower QoS is accepted")
SUB_REFUSED = ("cf/in/refused", "api:subscribe refused (0x80) is reported")
ORDERED = [("cf/q1/o1", b"first"), ("cf/q1/o2", b"second"), ("cf/q1/o3", b"third")]
VIOLATION_WAIT_S = 3  # how long the broker waits for the client to close
VIOLATION_HOLD_S = 4  # how long the client half stays up; must be longer
VIOLATIONS = [
    "bad_reserved_flags",
    "bad_qos3",
    "bad_null_in_topic",
    "bad_utf8_in_topic",
    "bad_packet_type",
    "bad_remaining_length",
]


def cid(name):
    return CID_PREFIX + name


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)


async def connect_minimal(a, host, port):
    expect(
        await a.connect(host, port, cid("connect_minimal"), keepalive=30),
        "connect failed",
    )
    await a.disconnect()


async def connect_full(a, host, port):
    ok = await a.connect(
        host,
        port,
        cid("connect_full"),
        keepalive=FULL_KEEPALIVE,
        clean_session=False,
        user=FULL_USER,
        password=FULL_PASSWORD,
        will=FULL_WILL,
    )
    expect(ok, "connect failed")
    await a.disconnect()


async def publish_qos0(a, host, port):
    expect(await a.connect(host, port, cid("publish_qos0")), "connect failed")
    for topic, payload, retain in PUB_QOS0:
        expect(await a.publish(topic, payload, 0, retain), "publish failed: " + topic)
    await a.disconnect()


async def publish_qos1(a, host, port):
    expect(await a.connect(host, port, cid("publish_qos1")), "connect failed")
    for topic, payload, retain in PUB_QOS1:
        expect(
            await a.publish(topic, payload, 1, retain), "publish not acked: " + topic
        )
    await a.disconnect()


async def subscribe_receive(a, host, port):
    expect(await a.connect(host, port, cid("subscribe_receive")), "connect failed")
    for topic, qos in SUBS:
        expect(await a.subscribe(topic, qos), "subscribe not acked: " + topic)
    n = await a.wait_messages(len(INBOUND), 5)
    expect(n == len(INBOUND), "received %d of %d messages" % (n, len(INBOUND)))
    for i in range(len(INBOUND)):
        got = a.messages[i]
        want = INBOUND[i]
        expect(
            got[0] == want[0] and got[1] == want[1], "message %d differs: %r" % (i, got)
        )
    expect(await a.unsubscribe(UNSUB), "unsubscribe failed")
    await a.disconnect()


async def perf_burst(a, host, port):
    expect(await a.connect(host, port, cid("perf_burst")), "connect failed")
    expect(await a.subscribe(BURST_IN_TOPIC, 1), "subscribe not acked")
    t0 = a.perf.start()
    for _ in range(BURST_QOS0):
        expect(await a.publish("cf/perf/q0", BURST_PAYLOAD, 0), "qos0 publish failed")
    a.perf.stop("burst_qos0_total", t0)
    t0 = a.perf.start()
    for _ in range(BURST_QOS1):
        expect(
            await a.publish("cf/perf/q1", BURST_PAYLOAD, 1), "qos1 publish not acked"
        )
    a.perf.stop("burst_qos1_total", t0)
    # Inbound rate is measured by the broker; by now most messages are in.
    n = await a.wait_messages(BURST_IN, 30)
    expect(n == BURST_IN, "received %d of %d messages" % (n, BURST_IN))
    await a.disconnect()


async def wait_disconnected(a, timeout_s):
    t0 = ticks_us()
    while a.is_connected():
        if ticks_diff(ticks_us(), t0) > timeout_s * 1000000:
            return False
        await asyncio.sleep(0.005)
    return True


async def qos1_puback_delayed(a, host, port):
    expect(await a.connect(host, port, cid("qos1_puback_delayed")), "connect failed")
    ok = await a.publish("cf/q1/slow", b"slow ack", 1)
    # The message was still the session's when its late PUBACK came.
    a.perf.check("MQTT-4.1.0-2", ok, "publish gave up before a PUBACK 0.3 s late")
    expect(ok, "publish not acked")
    await a.disconnect()


async def qos1_resend_order(a, host, port):
    ok = await a.connect(host, port, cid("qos1_resend_order"), clean_session=False)
    expect(ok, "connect failed")
    # Three messages in flight at once; the broker cuts the link on the third.
    await asyncio.gather(*[a.publish(t, p, 1) for t, p in ORDERED])
    expect(await a.reconnect(), "reconnect failed")
    await asyncio.sleep(RESEND_WAIT_S)
    await a.disconnect()


async def _listen(a, host, port, name):
    expect(await a.connect(host, port, cid(name)), "connect failed")
    expect(await a.subscribe("cf/in/#", 0), "subscribe not acked")


async def _receive(a, host, port, name, count):
    await _listen(a, host, port, name)
    return await a.wait_messages(count, 10)


def _same(a, i, topic, payload):
    return i < len(a.messages) and a.messages[i] == (topic, payload)


async def receive_edge_cases(a, host, port):
    n = await _receive(a, host, port, "receive_edge_cases", len(EDGE_INBOUND))
    for i in range(len(EDGE_INBOUND)):
        topic, payload, req = EDGE_INBOUND[i]
        got = repr(a.messages[i][0]) if i < n else "nothing"
        a.perf.check(req, _same(a, i, topic, payload), "got " + got)
    await a.disconnect()


async def receive_framing(a, host, port):
    want = list(FRAMED_JOINED)
    want.append(FRAMED_SPLIT)
    n = await _receive(a, host, port, "receive_framing", len(want))
    ok = n == len(want)
    for i in range(len(want)):
        ok = ok and _same(a, i, want[i][0], want[i][1])
    a.perf.check(FRAMING, ok, "received %d of %d messages intact" % (n, len(want)))
    await a.disconnect()


async def suback_codes(a, host, port):
    expect(await a.connect(host, port, cid("suback_codes")), "connect failed")
    ok = await a.subscribe(SUB_LOWER[0], 1)
    a.perf.check(SUB_LOWER[1], ok, "subscribe failed when the broker granted QoS 0")
    ok = await a.subscribe(SUB_REFUSED[0], 1, 2)
    a.perf.check(SUB_REFUSED[1], not ok, "subscribe reported success")
    await a.disconnect()


def _violation(name):
    async def scenario(a, host, port):
        await _listen(a, host, port, name)
        # Whether the client closes is for the broker to say: it watches the
        # connection for VIOLATION_WAIT_S and then closes it itself.
        await wait_disconnected(a, VIOLATION_HOLD_S)
        expect(len(a.messages) == 0, "delivered a message out of an invalid packet")

    return scenario


async def _puback_lost(a, host, port, name, clean_session):
    ok = await a.connect(host, port, cid(name), clean_session=clean_session)
    expect(ok, "connect failed")
    # The broker cuts the link instead of acknowledging. What publish() says
    # then is the client's business; what it re-sends later is the broker's.
    t0 = a.perf.start()
    await a.publish(LOST[0], LOST[1], 1)
    a.perf.stop("publish_qos1_link_cut", t0)
    expect(await a.reconnect(), "reconnect failed")
    await asyncio.sleep(RESEND_WAIT_S)
    await a.disconnect()


async def qos1_resend_after_reconnect(a, host, port):
    await _puback_lost(a, host, port, "qos1_resend_after_reconnect", False)


async def qos1_clean_session_no_resend(a, host, port):
    await _puback_lost(a, host, port, "qos1_clean_session_no_resend", True)


async def keepalive_ping(a, host, port):
    ok = await a.connect(host, port, cid("keepalive_ping"), keepalive=KEEPALIVE_S)
    expect(ok, "connect failed")
    await asyncio.sleep(KEEPALIVE_S * 2 + 0.5)
    expect(a.is_connected(), "connection lost although every PINGREQ was answered")
    await a.disconnect()


async def keepalive_no_pingresp(a, host, port):
    ok = await a.connect(
        host, port, cid("keepalive_no_pingresp"), keepalive=KEEPALIVE_S
    )
    expect(ok, "connect failed")
    t0 = a.perf.start()
    gone = await wait_disconnected(a, SILENT_HOLD_S)
    waited = a.perf.stop("detect_silent_broker", t0)
    # Keep the client alive while the broker watches whether it closes the
    # connection by itself; tearing the client down would close it for it.
    await asyncio.sleep(max(0, SILENT_HOLD_S - waited / 1000000))
    expect(gone, "still reports connected %ds into a silent broker" % SILENT_HOLD_S)


async def connack_refused(a, host, port):
    ok = await a.connect(host, port, cid("connack_refused"))
    expect(not ok, "connect reported success on a refused CONNACK")
    expect(not a.is_connected(), "reports connected after a refused CONNACK")


async def drop_mid_packet(a, host, port):
    expect(await a.connect(host, port, cid("drop_mid_packet")), "connect failed")
    expect(await a.subscribe("cf/in/a", 0), "subscribe not acked")
    t0 = a.perf.start()
    gone = await wait_disconnected(a, 10)
    a.perf.stop("detect_cut_link", t0)
    expect(gone, "does not notice that the link was cut")
    truncated = len(a.messages)
    expect(await a.reconnect(), "reconnect failed")
    expect(
        await a.publish(AFTER_DROP[0], AFTER_DROP[1], 0),
        "publish after reconnect failed",
    )
    await a.disconnect()
    expect(truncated == 0, "delivered a message out of a truncated packet")


SCENARIOS = [
    ("connect_minimal", connect_minimal),
    ("connect_full", connect_full),
    ("publish_qos0", publish_qos0),
    ("publish_qos1", publish_qos1),
    ("subscribe_receive", subscribe_receive),
    ("qos1_puback_delayed", qos1_puback_delayed),
    ("qos1_resend_after_reconnect", qos1_resend_after_reconnect),
    ("qos1_clean_session_no_resend", qos1_clean_session_no_resend),
    ("keepalive_ping", keepalive_ping),
    ("keepalive_no_pingresp", keepalive_no_pingresp),
    ("connack_refused", connack_refused),
    ("drop_mid_packet", drop_mid_packet),
    ("qos1_resend_order", qos1_resend_order),
    ("receive_edge_cases", receive_edge_cases),
    ("receive_framing", receive_framing),
    ("suback_codes", suback_codes),
    ("perf_burst", perf_burst),
]


SCENARIOS[-1:-1] = [(name, _violation(name)) for name in VIOLATIONS]


async def run_dut(
    make_adapter, host, port, names=None, report=False, echo=None, scenarios=None
):
    """Runs the client half of the scenarios in order; returns their results.

    With ``report`` the results are also published to the broker over MQTT, by
    the client under test, which is how a board hands in its numbers.
    """
    results = []
    for name, fn in scenarios or SCENARIOS:
        if names and name not in names:
            continue
        perf = Perf()
        adapter = make_adapter(perf)
        gc.collect()
        mem0 = mem_alloc()
        error = None
        t0 = ticks_us()
        try:
            await asyncio.wait_for(fn(adapter, host, port), SCENARIO_TIMEOUT_S)
        except Exception as e:
            error = type(e).__name__ + ": " + str(e)
        duration = ticks_diff(ticks_us(), t0)
        try:
            await adapter.disconnect()
        except Exception:
            pass
        # Drop the client before measuring, or its buffers count as retained.
        adapter = None
        gc.collect()
        result = {
            "scenario": name,
            "ok": error is None,
            "error": error,
            "duration_us": duration,
            "ops": perf.summary(),
            "checks": perf.checks,
            "mem_start": mem0,
            "mem_end": mem_alloc(),
            "mem_free": mem_free(),
        }
        results.append(result)
        if echo:
            echo(result)
        await asyncio.sleep(0.05)
    if report:
        await _send_report(make_adapter, host, port, results)
    return results


async def _send_report(make_adapter, host, port, results):
    adapter = make_adapter(Perf())
    head = {"platform": platform_info(), "client": adapter.name}
    head["client_version"] = getattr(adapter, "version", "?")
    if not await adapter.connect(host, port, cid(REPORT)):
        raise OSError("report: connect failed")
    await adapter.publish(REPORT_TOPIC, json.dumps(head), 0)
    for r in results:
        await adapter.publish(REPORT_TOPIC, json.dumps(r), 0)
    await adapter.disconnect()
