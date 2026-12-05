"""Broker half of every conformance scenario (CPython only).

Each script takes the scenario's ``Run`` and plays the broker: it states what
the client must send next and answers. Packet-level rules are checked by the
decoder in ``broker.py``; a script only adds what depends on the scenario.
The client half with the same name lives in ``client_side.py``.
"""

import asyncio
import time

from . import client_side as cs
from .broker import (
    CONNECT,
    DISCONNECT,
    PINGREQ,
    PUBACK,
    PUBLISH,
    SUBSCRIBE,
    UNSUBSCRIBE,
    _str,
    encode,
)


async def _open(b, name, timeout=None):
    c = await b.connection(timeout)
    p = await c.expect(CONNECT)
    b.check("api:client id", p.client_id == cs.cid(name), repr(p.client_id))
    return c, p


async def _bye(c):
    await c.expect(DISCONNECT)
    await c.expect_close()


async def connect_minimal(b):
    c, p = await _open(b, "connect_minimal")
    b.check("api:keepalive", p.keepalive == 30, str(p.keepalive))
    b.check("api:clean session", p.clean_session is True)
    b.check("api:no will", p.will_topic is None)
    b.check("api:no credentials", p.username is None and p.password is None)
    await c.connack()
    await _bye(c)


async def connect_full(b):
    c, p = await _open(b, "connect_full")
    will = cs.FULL_WILL
    b.check("api:keepalive", p.keepalive == cs.FULL_KEEPALIVE, str(p.keepalive))
    b.check("api:clean session", p.clean_session is False)
    b.check("api:user", p.username == cs.FULL_USER, repr(p.username))
    b.check("api:password", p.password == cs.FULL_PASSWORD.encode(), repr(p.password))
    b.check("api:will topic", p.will_topic == will["topic"], repr(p.will_topic))
    b.check("api:will message", p.will_message == will["message"], repr(p.will_message))
    b.check("api:will qos", p.will_qos == will["qos"], str(p.will_qos))
    b.check("api:will retain", p.will_retain == will["retain"])
    await c.connack()
    await _bye(c)


def _same_message(b, p, topic, payload, retain, qos):
    b.check("api:publish qos", p.qos == qos, "%s: qos %d" % (topic, p.qos))
    b.check("api:publish topic", p.topic == topic, repr(p.topic))
    b.check("api:publish retain", p.retain == retain, topic)
    same = p.payload == payload
    b.check(
        "api:publish payload",
        same,
        "%s: %d bytes, expected %d" % (topic, len(p.payload), len(payload)),
    )
    if qos == 0:
        # A QoS 0 PUBLISH has no Packet Identifier, so a client that wrote one
        # shows up as two extra bytes at the start of the payload.
        with_id = len(p.payload) == len(payload) + 2 and p.payload[2:] == payload
        b.check("MQTT-2.3.1-5", not with_id, "Packet Identifier written in " + topic)


async def publish_qos0(b):
    c, _ = await _open(b, "publish_qos0")
    await c.connack()
    for topic, payload, retain in cs.PUB_QOS0:
        _same_message(b, await c.expect(PUBLISH), topic, payload, retain, 0)
    await _bye(c)


async def publish_qos1(b):
    c, _ = await _open(b, "publish_qos1")
    await c.connack()
    prev = None
    for topic, payload, retain in cs.PUB_QOS1:
        p = await c.expect(PUBLISH)
        _same_message(b, p, topic, payload, retain, 1)
        if prev:
            b.metric("qos1_publish_interval_us", (p.t_ns - prev) // 1000)
        prev = p.t_ns
        await c.puback(p.pid)
    await _bye(c)


async def subscribe_receive(b):
    c, _ = await _open(b, "subscribe_receive")
    await c.connack()
    for topic, qos in cs.SUBS:
        s = await c.expect(SUBSCRIBE)
        b.check("api:subscribe", s.topics == [(topic, qos)], repr(s.topics))
        await c.suback(s.pid, [qos])
    pid = 0x1234
    for topic, payload, qos in cs.INBOUND:
        await c.publish(topic, payload, qos=qos, pid=pid)
        if qos == 1:
            a = await c.expect(PUBACK)
            b.check("api:puback id", a.pid == pid, "%#x" % a.pid)
    u = await c.expect(UNSUBSCRIBE)
    b.check("api:unsubscribe", u.topics == [cs.UNSUB], repr(u.topics))
    await c.unsuback(u.pid)
    await _bye(c)


def _rate(b, name, count, t_first_ns, t_last_ns):
    if count > 0 and t_last_ns > t_first_ns:
        b.values[name] = round(count * 1e9 / (t_last_ns - t_first_ns), 1)


async def perf_burst(b):
    c, _ = await _open(b, "perf_burst")
    await c.connack()
    s = await c.expect(SUBSCRIBE)
    await c.suback(s.pid, [1])

    first = last = None
    for _ in range(cs.BURST_QOS0):
        p = await c.expect(PUBLISH)
        first = first or p.t_ns
        last = p.t_ns
    _rate(b, "qos0_publish_msgs_per_s", cs.BURST_QOS0 - 1, first, last)

    prev = None
    for _ in range(cs.BURST_QOS1):
        p = await c.expect(PUBLISH)
        if prev:
            b.metric("qos1_publish_interval_us", (p.t_ns - prev) // 1000)
        prev = p.t_ns
        await c.puback(p.pid)

    first = None
    for i in range(cs.BURST_IN):
        await c.publish(cs.BURST_IN_TOPIC, cs.BURST_PAYLOAD, qos=1, pid=i + 1)
        first = first or b.inflight_out[i + 1]
    for _ in range(cs.BURST_IN):
        last = (await c.expect(PUBACK)).t_ns
    _rate(b, "inbound_qos1_msgs_per_s", cs.BURST_IN, first, last)
    await _bye(c)


async def qos1_puback_delayed(b):
    c, _ = await _open(b, "qos1_puback_delayed")
    await c.connack()
    p = await c.expect(PUBLISH)
    # Anything sent again while waiting is checked by the decoder (DUP, id).
    again = 0
    while await c.maybe(PUBLISH, cs.SLOW_PUBACK_S) is not None:
        again += 1
    b.values["resent_while_waiting"] = again
    await c.puback(p.pid)
    await _bye(c)


async def _puback_lost(b, name):
    c, _ = await _open(b, name)
    await c.connack()
    first = await c.expect(PUBLISH)
    t_drop = first.t_ns
    c.drop()
    # A client may take its whole PUBACK timeout to give up on the publish.
    c, p = await _open(b, name, 30)
    b.metric("link_cut_to_reconnect_us", (p.t_ns - t_drop) // 1000)
    return c, p, first


async def qos1_resend_after_reconnect(b):
    c, p, first = await _puback_lost(b, "qos1_resend_after_reconnect")
    b.check("api:clean session", p.clean_session is False)
    # Reaching this script at all means the same ClientId came back.
    b.check("MQTT-3.1.3-2", p.client_id == cs.cid("qos1_resend_after_reconnect"))
    await c.connack(session_present=True)
    again = await c.maybe(PUBLISH, cs.RESEND_WAIT_S * 0.75)
    if again is None:
        b.check("MQTT-4.4.0-1", False, "unacknowledged QoS 1 PUBLISH not sent again")
    else:
        same = again.pid == first.pid and again.payload == first.payload
        detail = "sent again as Packet Identifier %d, DUP=%d; the original was %d" % (
            again.pid,
            again.dup,
            first.pid,
        )
        b.check("MQTT-4.4.0-1", same, detail)
        b.check("MQTT-4.1.0-1", same, "session state lost across the reconnection")
        await c.puback(again.pid)
    await _bye(c)


async def qos1_clean_session_no_resend(b):
    c, p, first = await _puback_lost(b, "qos1_clean_session_no_resend")
    b.check("api:clean session", p.clean_session is True)
    await c.connack()
    # Publishing the message again as a new one is the application's choice;
    # a re-delivery (DUP) would be state of the session that was discarded.
    again = await c.maybe(PUBLISH, cs.RESEND_WAIT_S * 0.75)
    if again is not None:
        b.check(
            "MQTT-3.1.2-6", not again.dup, "PUBLISH of the old session re-delivered"
        )
        await c.puback(again.pid)
    else:
        b.check("MQTT-3.1.2-6", True)
    await _bye(c)


async def keepalive_ping(b):
    c, p = await _open(b, "keepalive_ping")
    b.check("api:keepalive", p.keepalive == cs.KEEPALIVE_S, str(p.keepalive))
    await c.connack()
    last = p.t_ns
    for _ in range(2):
        ping = await c.maybe(PINGREQ, cs.KEEPALIVE_S * 1.5)
        if ping is None:
            b.check("MQTT-3.1.2-23", False, "no PINGREQ within 1.5 x Keep Alive")
            break
        b.metric("idle_before_pingreq_us", (ping.t_ns - last) // 1000)
        last = ping.t_ns
        await c.pingresp()
    await _bye(c)


async def keepalive_no_pingresp(b):
    c, p = await _open(b, "keepalive_no_pingresp")
    await c.connack()
    ping = await c.maybe(PINGREQ, cs.KEEPALIVE_S * 1.5)
    if ping is None:
        b.check("MQTT-3.1.2-23", False, "no PINGREQ within 1.5 x Keep Alive")
        return
    # The client half stays up for SILENT_HOLD_S after connecting; watch for
    # less than that, so a close seen here is the client's own doing.
    wait = cs.SILENT_HOLD_S - cs.KEEPALIVE_S * 1.5
    closed, _ = await c.wait_close(wait)
    b.advise(
        "§3.1.2.10 closes the connection when no PINGRESP comes (SHOULD)",
        closed,
        "connection still open %ds after an unanswered PINGREQ" % wait,
    )
    if closed:
        gone_ns = time.perf_counter_ns() - ping.t_ns
        b.metric("unanswered_pingreq_to_close_us", gone_ns // 1000)


async def connack_refused(b):
    c = await b.connection()
    await c.expect(CONNECT)
    await c.connack(rc=5)  # not authorized
    # A server closes after refusing; give the client a moment to misbehave.
    _, sent = await c.wait_close(1)
    b.check("§3.2.2.3 nothing sent after a refused CONNACK", not sent, ", ".join(sent))


async def drop_mid_packet(b):
    c, _ = await _open(b, "drop_mid_packet")
    await c.connack()
    s = await c.expect(SUBSCRIBE)
    await c.suback(s.pid, [0])
    whole = encode(PUBLISH, 0, _str("cf/in/a") + b"x" * 100)
    await c.send_raw(whole[:20])
    await asyncio.sleep(0.05)
    t_drop = time.perf_counter_ns()
    c.drop()
    c, p = await _open(b, "drop_mid_packet", 30)
    b.metric("link_cut_to_reconnect_us", (p.t_ns - t_drop) // 1000)
    await c.connack()
    p = await c.expect(PUBLISH)
    b.check("api:publish topic", p.topic == cs.AFTER_DROP[0], repr(p.topic))
    b.check("api:publish payload", p.payload == cs.AFTER_DROP[1], repr(p.payload))
    await _bye(c)


async def qos1_resend_order(b):
    name = "qos1_resend_order"
    c, _ = await _open(b, name)
    await c.connack()
    first = [await c.expect(PUBLISH) for _ in cs.ORDERED]
    c.drop()
    c, _ = await _open(b, name, 30)
    await c.connack(session_present=True)
    again = []
    for _ in cs.ORDERED:
        p = await c.maybe(PUBLISH, cs.RESEND_WAIT_S * 0.75)
        if p is None:
            break
        again.append(p)
    want = [p.pid for p in first]
    got = [p.pid for p in again]
    b.check(
        "MQTT-4.4.0-1", sorted(got) == sorted(want), "sent again %s of %s" % (got, want)
    )
    b.check(
        "MQTT-4.6.0-1", got == want, "sent again as %s, first sent as %s" % (got, want)
    )
    for p in again:
        await c.puback(p.pid)
    await _bye(c)


async def _subscribed(b, name):
    c, _ = await _open(b, name)
    await c.connack()
    s = await c.expect(SUBSCRIBE)
    await c.suback(s.pid, [0])
    return c


async def receive_edge_cases(b):
    c = await _subscribed(b, "receive_edge_cases")
    for topic, payload, _ in cs.EDGE_INBOUND:
        await c.publish(topic, payload)
    await _bye(c)


async def receive_framing(b):
    c = await _subscribed(b, "receive_framing")
    joined = b"".join(encode(PUBLISH, 0, _str(t) + p) for t, p in cs.FRAMED_JOINED)
    await c.send_raw(joined)  # three packets in one write
    split = encode(PUBLISH, 0, _str(cs.FRAMED_SPLIT[0]) + cs.FRAMED_SPLIT[1])
    for i in range(0, len(split), 7):  # one packet in many small writes
        await c.send_raw(split[i : i + 7])
        await asyncio.sleep(0.003)
    await _bye(c)


async def suback_codes(b):
    c, _ = await _open(b, "suback_codes")
    await c.connack()
    s = await c.expect(SUBSCRIBE)
    await c.suback(s.pid, [0])  # asked for QoS 1, granted 0
    s = await c.expect(SUBSCRIBE)
    await c.suback(s.pid, [0x80])  # refused
    await _bye(c)


# What a broker must never send, and the statement that makes a client close
# the connection when it does.
_VIOLATIONS = {
    "bad_reserved_flags": (
        "MQTT-2.2.2-2",
        "a PINGRESP with flags 1111",
        bytes([0xDF, 0x00]),
    ),
    "bad_qos3": (
        "MQTT-3.3.1-4",
        "a PUBLISH with both QoS bits set",
        encode(PUBLISH, 0x06, _str("cf/in/a") + b"\x00\x01qos3"),
    ),
    "bad_null_in_topic": (
        "MQTT-1.5.3-2",
        "a PUBLISH with U+0000 in its topic",
        encode(PUBLISH, 0, _str("cf/in/\x00a") + b"null"),
    ),
    "bad_utf8_in_topic": (
        "MQTT-1.5.3-1",
        "a PUBLISH with a surrogate in its topic",
        encode(PUBLISH, 0, _str(b"cf/in/\xed\xa0\x80") + b"surrogate"),
    ),
    "bad_packet_type": (
        "MQTT-4.8.0-1",
        "a packet of the reserved type 15",
        bytes([0xF0, 0x00]),
    ),
    "bad_remaining_length": (
        "MQTT-4.8.0-1",
        "a remaining length of five bytes",
        bytes([0x30, 0xFF, 0xFF, 0xFF, 0xFF, 0x01]),
    ),
}


def _violation(name):
    req, what, data = _VIOLATIONS[name]

    async def script(b):
        c = await _subscribed(b, name)
        await c.send_raw(data)
        closed, _ = await c.wait_close(cs.VIOLATION_WAIT_S)
        b.check(
            req,
            closed,
            "connection still open %ds after %s" % (cs.VIOLATION_WAIT_S, what),
        )

    return script


SCRIPTS = {
    "connect_minimal": connect_minimal,
    "connect_full": connect_full,
    "publish_qos0": publish_qos0,
    "publish_qos1": publish_qos1,
    "subscribe_receive": subscribe_receive,
    "qos1_puback_delayed": qos1_puback_delayed,
    "qos1_resend_after_reconnect": qos1_resend_after_reconnect,
    "qos1_clean_session_no_resend": qos1_clean_session_no_resend,
    "keepalive_ping": keepalive_ping,
    "keepalive_no_pingresp": keepalive_no_pingresp,
    "connack_refused": connack_refused,
    "drop_mid_packet": drop_mid_packet,
    "qos1_resend_order": qos1_resend_order,
    "receive_edge_cases": receive_edge_cases,
    "receive_framing": receive_framing,
    "suback_codes": suback_codes,
    "perf_burst": perf_burst,
}
SCRIPTS.update({name: _violation(name) for name in _VIOLATIONS})
