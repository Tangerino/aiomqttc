"""Interoperability scenarios against a real broker. MicroPython compatible.

The scripted broker (``broker.py``) says whether the client's packets are
right; these scenarios say whether the client gets its work done with a broker
somebody else wrote: mosquitto, the Eclipse Paho Testing broker, a production
one. They only use the adapter API and what any MQTT 3.1.1 broker does, so
there is no broker half. The answers come back through the client itself:
it subscribes to what it publishes, or a second instance of the same client
(the "peer") watches from another connection.

Every topic is under ``ix/`` and every ClientId starts with ``ix-``. Retained
messages and sessions are removed at the end of the scenario that made them.
"""

import asyncio

from .client_side import expect, run_dut, wait_disconnected
from .perf import Perf

CID_PREFIX = "ix-"
QUIET_S = 0.3  # long enough for a message that should not come to show up

ROUNDTRIP = [
    ("ix/rt/plain", b"hello"),
    ("ix/rt/empty", b""),
    ("ix/rt/bin", bytes(range(256))),
    ("ix/rt/big", b"x" * 17000),
]
NON_ASCII = ("ix/rt/ção", b"utf-8 topic")
OFFLINE = [("ix/off", b"first"), ("ix/off", b"second"), ("ix/off", b"third")]
WILL = {"topic": "ix/will", "message": b"gone", "qos": 1, "retain": False}
KEEPALIVE_S = 2
IDLE_S = KEEPALIVE_S * 3 + 1  # a broker gives up after 1.5 x Keep Alive
PERF_PAYLOAD = b"0123456789abcdef" * 4  # 64 bytes
PERF_QOS0 = 100
PERF_QOS1 = 30
PERF_FLOOD = 100

_make = [None]  # adapter factory of the run, for the peers


def cid(name):
    return CID_PREFIX + name


def _scenario(fn):
    """Gives ``fn`` a ``peer()`` factory and closes the peers it made."""

    async def scenario(a, host, port):
        peers = []

        async def peer(client_id=None):
            p = _make[0](Perf())
            peers.append(p)
            client_id = client_id or cid(fn.__name__) + "-peer%d" % len(peers)
            expect(await p.connect(host, port, client_id), "peer connect failed")
            return p

        try:
            await fn(a, host, port, peer)
        finally:
            for p in peers:
                try:
                    await p.disconnect()
                except Exception:
                    pass

    return scenario


async def _echo(a, topic, payload, qos):
    """Publishes to a topic the client is subscribed to; times the way back."""
    n = len(a.messages)
    t0 = a.perf.start()
    ok = await a.publish(topic, payload, qos)
    got = await a.wait_messages(n + 1, 5)
    a.perf.stop("roundtrip_qos%d" % qos, t0)
    expect(ok, "publish failed: " + topic)
    expect(got == n + 1, "nothing came back on " + topic)
    expect(
        a.messages[n] == (topic, payload), "came back changed: %r" % (a.messages[n],)
    )


async def _exactly(a, want):
    """The messages received are ``want``, and nothing else turns up."""
    await a.wait_messages(len(want), 5)
    await asyncio.sleep(QUIET_S)
    expect(a.messages == want, "received %r" % ([m[0] for m in a.messages],))


async def _roundtrip(a, host, port, name, qos):
    expect(await a.connect(host, port, cid(name)), "connect failed")
    expect(await a.subscribe("ix/rt/#", qos), "subscribe not acked")
    for topic, payload in ROUNDTRIP:
        await _echo(a, topic, payload, qos)
    await a.disconnect()


async def roundtrip_qos0(a, host, port, peer):
    await _roundtrip(a, host, port, "roundtrip_qos0", 0)


async def roundtrip_qos1(a, host, port, peer):
    await _roundtrip(a, host, port, "roundtrip_qos1", 1)


async def non_ascii_topic(a, host, port, peer):
    # Apart from the round trips: the Paho Testing broker counts characters
    # where it should count bytes and drops the connection (so does Paho).
    expect(await a.connect(host, port, cid("non_ascii_topic")), "connect failed")
    expect(await a.subscribe("ix/rt/#", 1), "subscribe not acked")
    await _echo(a, NON_ASCII[0], NON_ASCII[1], 0)
    await _echo(a, NON_ASCII[0], NON_ASCII[1], 1)
    await a.disconnect()


async def wildcards(a, host, port, peer):
    expect(await a.connect(host, port, cid("wildcards")), "connect failed")
    expect(await a.subscribe("ix/w/+/t", 0), "subscribe + not acked")
    for topic in ("ix/w/a/t", "ix/w/a/b/t", "ix/w/a/u", "ix/w/t", "ix/w/z/t"):
        expect(await a.publish(topic, b"w", 0), "publish failed")
    await _exactly(a, [("ix/w/a/t", b"w"), ("ix/w/z/t", b"w")])
    del a.messages[:]
    expect(await a.subscribe("ix/h/#", 0), "subscribe # not acked")
    for topic in ("ix/h", "ix/h/a/b", "ix/hx", "ix/h/end"):
        expect(await a.publish(topic, b"h", 0), "publish failed")
    await _exactly(a, [("ix/h", b"h"), ("ix/h/a/b", b"h"), ("ix/h/end", b"h")])
    await a.disconnect()


async def unsubscribe(a, host, port, peer):
    expect(await a.connect(host, port, cid("unsubscribe")), "connect failed")
    expect(await a.subscribe("ix/un", 0), "subscribe not acked")
    await _echo(a, "ix/un", b"before", 0)
    expect(await a.unsubscribe("ix/un"), "unsubscribe failed")
    expect(await a.subscribe("ix/un/end", 0), "subscribe not acked")
    expect(await a.publish("ix/un", b"after", 0), "publish failed")
    expect(await a.publish("ix/un/end", b"end", 0), "publish failed")
    await _exactly(a, [("ix/un", b"before"), ("ix/un/end", b"end")])
    await a.disconnect()


async def retained(a, host, port, peer):
    expect(await a.connect(host, port, cid("retained")), "connect failed")
    expect(await a.publish("ix/ret", b"kept", 1, True), "retained publish failed")
    late = await peer()
    expect(await late.subscribe("ix/ret", 0), "peer subscribe not acked")
    await _exactly(late, [("ix/ret", b"kept")])
    # An empty retained message removes the one the broker holds.
    expect(await a.publish("ix/ret", b"", 1, True), "clearing publish failed")
    later = await peer()
    expect(await later.subscribe("ix/ret/#", 0), "peer subscribe not acked")
    expect(await a.publish("ix/ret/end", b"end", 0), "publish failed")
    await _exactly(later, [("ix/ret/end", b"end")])
    await a.disconnect()


async def will(a, host, port, peer):
    watcher = await peer()
    expect(await watcher.subscribe("ix/will/#", 1), "peer subscribe not acked")
    # A clean DISCONNECT discards the will.
    expect(await a.connect(host, port, cid("will"), will=WILL), "connect failed")
    await a.disconnect()
    expect(await watcher.publish("ix/will/end", b"end", 0), "peer publish failed")
    await _exactly(watcher, [("ix/will/end", b"end")])
    # Losing the connection without one publishes it.
    expect(await a.connect(host, port, cid("will"), will=WILL), "connect failed")
    t0 = a.perf.start()
    await a.drop()
    n = await watcher.wait_messages(2, 5)
    a.perf.stop("will_delivery", t0)
    expect(n == 2, "the will was not published")
    expect(watcher.messages[1] == (WILL["topic"], WILL["message"]), "will differs")


async def _forget_session(a, host, port, name):
    expect(await a.connect(host, port, cid(name)), "connect failed")
    await a.disconnect()


async def _subscribe_and_leave(a, host, port, name, topic):
    await _forget_session(a, host, port, name)
    ok = await a.connect(host, port, cid(name), clean_session=False)
    expect(ok, "connect failed")
    expect(await a.subscribe(topic, 1), "subscribe not acked")
    await a.disconnect()


async def offline_queue(a, host, port, peer):
    name = "offline_queue"
    await _subscribe_and_leave(a, host, port, name, "ix/off")
    sender = await peer()
    for topic, payload in OFFLINE:
        expect(await sender.publish(topic, payload, 1), "peer publish not acked")
    # Same session again: the broker owes the messages, with no new SUBSCRIBE.
    t0 = a.perf.start()
    ok = await a.connect(host, port, cid(name), clean_session=False)
    expect(ok, "connect failed")
    n = await a.wait_messages(len(OFFLINE), 5)
    a.perf.stop("offline_delivery", t0)
    expect(n == len(OFFLINE), "received %d of %d queued" % (n, len(OFFLINE)))
    expect(a.messages == OFFLINE, "queued messages changed or out of order")
    await a.disconnect()
    await _forget_session(a, host, port, name)


async def clean_session_discards(a, host, port, peer):
    name = "clean_session_discards"
    await _subscribe_and_leave(a, host, port, name, "ix/cs")
    sender = await peer()
    expect(await sender.publish("ix/cs", b"stale", 1), "peer publish not acked")
    expect(await a.connect(host, port, cid(name)), "connect failed")
    expect(await a.subscribe("ix/cs/end", 0), "subscribe not acked")
    expect(await a.publish("ix/cs/end", b"end", 0), "publish failed")
    await _exactly(a, [("ix/cs/end", b"end")])
    await a.disconnect()


async def keepalive_idle(a, host, port, peer):
    ok = await a.connect(host, port, cid("keepalive_idle"), keepalive=KEEPALIVE_S)
    expect(ok, "connect failed")
    expect(await a.subscribe("ix/ka", 0), "subscribe not acked")
    await asyncio.sleep(IDLE_S)
    expect(a.is_connected(), "connection lost while idle for %ds" % IDLE_S)
    await _echo(a, "ix/ka", b"still here", 0)
    await a.disconnect()


async def takeover(a, host, port, peer):
    expect(await a.connect(host, port, cid("takeover")), "connect failed")
    t0 = a.perf.start()
    await peer(cid("takeover"))  # same ClientId: the broker closes the first
    gone = await wait_disconnected(a, 5)
    a.perf.stop("detect_takeover", t0)
    expect(gone, "still reports connected after another client took its ClientId")


async def perf_roundtrip(a, host, port, peer):
    expect(await a.connect(host, port, cid("perf_roundtrip")), "connect failed")
    expect(await a.subscribe("ix/perf/#", 1), "subscribe not acked")
    for _ in range(PERF_QOS0):
        await _echo(a, "ix/perf/q0", PERF_PAYLOAD, 0)
    for _ in range(PERF_QOS1):
        await _echo(a, "ix/perf/q1", PERF_PAYLOAD, 1)
    # Everything out first, then everything back: throughput, not latency.
    n = len(a.messages)
    t0 = a.perf.start()
    for _ in range(PERF_FLOOD):
        expect(await a.publish("ix/perf/flood", PERF_PAYLOAD, 0), "publish failed")
    got = await a.wait_messages(n + PERF_FLOOD, 30)
    a.perf.stop("flood_qos0_total", t0)
    expect(got == n + PERF_FLOOD, "flood: %d of %d came back" % (got - n, PERF_FLOOD))
    await a.disconnect()


SCENARIOS = [
    (fn.__name__, _scenario(fn))
    for fn in (
        roundtrip_qos0,
        roundtrip_qos1,
        non_ascii_topic,
        wildcards,
        unsubscribe,
        retained,
        will,
        offline_queue,
        clean_session_discards,
        keepalive_idle,
        takeover,
        perf_roundtrip,
    )
]


async def run(make_adapter, host, port, names=None, echo=None):
    _make[0] = make_adapter
    return await run_dut(make_adapter, host, port, names, False, echo, SCENARIOS)


def print_results(results, title=""):
    print("\ninterop " + title)
    for r in results:
        print(
            "  %s %s" % ("ok  " if r["ok"] else "FAIL", r["scenario"]), r["error"] or ""
        )
    print(
        "\n  %-26s %-22s %5s %9s %9s %9s"
        % ("scenario", "operation", "n", "avg ms", "min ms", "max ms")
    )
    for r in results:
        for op in sorted(r["ops"]):
            s = r["ops"][op]
            print(
                "  %-26s %-22s %5d %9.3f %9.3f %9.3f"
                % (
                    r["scenario"],
                    op,
                    s["n"],
                    s["avg_us"] / 1000,
                    s["min_us"] / 1000,
                    s["max_us"] / 1000,
                )
            )
    if results and results[0]["mem_start"] is not None:
        print(
            "\n  heap in use: %d bytes before the first scenario, %d after the last"
            % (results[0]["mem_start"], results[-1]["mem_end"])
        )
    failed = len([r for r in results if not r["ok"]])
    print("\n  %d of %d scenarios passed" % (len(results) - failed, len(results)))
    return failed == 0
