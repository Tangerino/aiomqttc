"""Scripted MQTT 3.1.1 broker for client conformance tests (CPython only).

Not a real broker: each scenario is a script that says what the client is
expected to send and what the broker answers. Every packet the client sends is
decoded and checked against the normative statements of the specification
([MQTT-x.x.x-y]); results accumulate on the scenario's ``Run``.

Check ids come in three kinds:
    MQTT-x.x.x-y   a numbered normative statement of the specification
    §x.y ...       a rule of the specification that has no number; one the
                   specification words as SHOULD is recorded with ``advise``
                   and shows as a warning, not as a failure
    api:...        a value given to the client API did not reach the wire as is

Every packet is timestamped on arrival, so the same run also yields wire-level
performance numbers that do not depend on the platform the client runs on.
"""

import asyncio
import json
import struct
import time
import traceback

from . import client_side

(
    CONNECT,
    CONNACK,
    PUBLISH,
    PUBACK,
    PUBREC,
    PUBREL,
    PUBCOMP,
    SUBSCRIBE,
    SUBACK,
    UNSUBSCRIBE,
    UNSUBACK,
    PINGREQ,
    PINGRESP,
    DISCONNECT,
) = range(1, 15)

NAMES = {
    CONNECT: "CONNECT",
    CONNACK: "CONNACK",
    PUBLISH: "PUBLISH",
    PUBACK: "PUBACK",
    PUBREC: "PUBREC",
    PUBREL: "PUBREL",
    PUBCOMP: "PUBCOMP",
    SUBSCRIBE: "SUBSCRIBE",
    SUBACK: "SUBACK",
    UNSUBSCRIBE: "UNSUBSCRIBE",
    UNSUBACK: "UNSUBACK",
    PINGREQ: "PINGREQ",
    PINGRESP: "PINGRESP",
    DISCONNECT: "DISCONNECT",
}

# Fixed header flags a client must send, and the statement that says so.
_FLAGS = {
    CONNECT: (0, "MQTT-2.2.2-1"),
    PUBACK: (0, "MQTT-2.2.2-1"),
    PUBREC: (0, "MQTT-2.2.2-1"),
    PUBREL: (2, "MQTT-3.6.1-1"),
    PUBCOMP: (0, "MQTT-2.2.2-1"),
    SUBSCRIBE: (2, "MQTT-3.8.1-1"),
    UNSUBSCRIBE: (2, "MQTT-3.10.1-1"),
    PINGREQ: (0, "MQTT-2.2.2-1"),
    DISCONNECT: (0, "MQTT-2.2.2-1"),
}
_SERVER_ONLY = (CONNACK, SUBACK, UNSUBACK, PINGRESP)

SCRIPT = "script"  # check id for "the client did not follow the scenario"


class ScriptAbort(Exception):
    """The scenario cannot go on; the reason is already recorded as a check."""


class Packet:
    def __init__(self, ptype, flags, body, t_ns):
        self.type = ptype
        self.flags = flags
        self.body = body
        self.t_ns = t_ns
        self.name = NAMES.get(ptype, "type %d" % ptype)


class _Body:
    def __init__(self, data):
        self.data = data
        self.off = 0

    @property
    def left(self):
        return len(self.data) - self.off

    def raw(self, n):
        if self.left < n:
            raise ValueError("truncated")
        out = self.data[self.off : self.off + n]
        self.off += n
        return out

    def u8(self):
        return self.raw(1)[0]

    def u16(self):
        return struct.unpack("!H", self.raw(2))[0]

    def binary(self):
        return self.raw(self.u16())


def encode(ptype, flags, body=b""):
    out = bytearray([(ptype << 4) | flags])
    n = len(body)
    while True:
        byte = n % 128
        n //= 128
        out.append(byte | 0x80 if n else byte)
        if not n:
            break
    return bytes(out) + bytes(body)


def _str(s):
    s = s.encode() if isinstance(s, str) else s
    return struct.pack("!H", len(s)) + s


class Run:
    """Everything one scenario produced on the broker side."""

    def __init__(self, name, timeout):
        self.name = name
        self.timeout = timeout
        self.checks = {}  # id -> {"pass": n, "fail": n, "details": [...]}
        self.metrics = {}  # name -> [microseconds, ...]
        self.values = {}  # name -> number
        self.trace = []
        self.error = None
        self.done = asyncio.Event()
        self.t0_ns = time.perf_counter_ns()
        self.duration_us = None
        self.rx_bytes = 0
        self.tx_bytes = 0
        # Session state: QoS 1 packet ids waiting for an acknowledgement.
        self.inflight_in = set()  # client PUBLISH we have not PUBACKed
        self.inflight_out = {}  # our PUBLISH the client has not PUBACKed: pid -> t_ns
        self._conns = asyncio.Queue()
        self._all_conns = []

    def check(self, req, ok, detail=""):
        return self._record(req, ok, detail, "fail")

    def advise(self, req, ok, detail=""):
        """A check for something the specification only recommends (SHOULD)."""
        return self._record(req, ok, detail, "warn")

    def _record(self, req, ok, detail, miss):
        c = self.checks.setdefault(
            req, {"pass": 0, "fail": 0, "warn": 0, "details": []}
        )
        if ok:
            c["pass"] += 1
        else:
            c[miss] += 1
            if detail and detail not in c["details"]:
                c["details"].append(detail)
        return ok

    def metric(self, name, us):
        self.metrics.setdefault(name, []).append(us)

    def fail(self, detail):
        self.check(SCRIPT, False, detail)
        raise ScriptAbort(detail)

    @property
    def ok(self):
        return self.error is None and not any(c["fail"] for c in self.checks.values())

    @property
    def warnings(self):
        return sum(c["warn"] for c in self.checks.values())

    async def connection(self, timeout=None):
        """Next network connection the client opens for this scenario."""
        try:
            return await asyncio.wait_for(self._conns.get(), timeout or self.timeout)
        except asyncio.TimeoutError:
            self.fail("timeout waiting for a connection")

    def _trace(self, conn, direction, pkt_name, size, t_ns):
        self.trace.append(
            {
                "t_us": (t_ns - self.t0_ns) // 1000,
                "conn": conn.index,
                "dir": direction,
                "packet": pkt_name,
                "bytes": size,
            }
        )


class Conn:
    """One network connection from the client."""

    def __init__(self, reader, writer, t_accept_ns):
        self.reader = reader
        self.writer = writer
        self.t_accept_ns = t_accept_ns
        self.run = None
        self.index = 0
        self._pending = None
        self._seen_connect = False
        self.keepalive = 0  # seconds, from the client's CONNECT
        self._last_rx_ns = None

    # -- receiving ---------------------------------------------------------

    async def read_raw(self, timeout):
        """Reads one packet without judging it. Raises on timeout or EOF."""
        if self._pending is not None:
            pkt, self._pending = self._pending, None
            return pkt
        first = (await asyncio.wait_for(self.reader.readexactly(1), timeout))[0]
        size = 1
        length = 0
        shift = 0
        while True:
            byte = (await asyncio.wait_for(self.reader.readexactly(1), timeout))[0]
            size += 1
            length |= (byte & 0x7F) << shift
            if not byte & 0x80:
                break
            shift += 7
            if shift > 21:
                raise ValueError("remaining length longer than 4 bytes")
        body = b""
        if length:
            body = await asyncio.wait_for(self.reader.readexactly(length), timeout)
        pkt = Packet(first >> 4, first & 0x0F, body, time.perf_counter_ns())
        pkt.size = size + length
        return pkt

    async def recv(self, timeout=None, waiting_for="a packet", optional=False):
        """Next packet from the client, decoded and checked.

        With ``optional`` a timeout is not a failure: it returns None.
        """
        run = self.run
        try:
            pkt = await self.read_raw(timeout or run.timeout)
        except asyncio.TimeoutError:
            if optional:
                return None
            run.fail("timeout waiting for " + waiting_for)
        except asyncio.IncompleteReadError:
            run.fail("connection closed while waiting for " + waiting_for)
        except ValueError as e:
            run.check("§2.2.3 remaining length", False, str(e))
            raise ScriptAbort(str(e)) from e
        run.rx_bytes += pkt.size
        run._trace(self, "rx", pkt.name, pkt.size, pkt.t_ns)
        _decode(run, self, pkt)
        if pkt.type == CONNECT:
            self.keepalive = getattr(pkt, "keepalive", 0)
        elif self.keepalive and self._last_rx_ns:
            # 10% slack: what is timed here is arrival, not transmission.
            gap_s = (pkt.t_ns - self._last_rx_ns) / 1e9
            run.check(
                "MQTT-3.1.2-23",
                gap_s <= self.keepalive * 1.1,
                "%.1fs without a packet, Keep Alive is %ds" % (gap_s, self.keepalive),
            )
        self._last_rx_ns = pkt.t_ns
        return pkt

    async def maybe(self, ptype, timeout):
        """Like ``expect``, but returns None if nothing arrives in time."""
        while True:
            pkt = await self.recv(timeout, NAMES[ptype], optional=True)
            if pkt is None:
                return None
            if pkt.type == PINGREQ and ptype != PINGREQ:
                await self.pingresp()
                continue
            if pkt.type != ptype:
                self.run.fail("expected %s, got %s" % (NAMES[ptype], pkt.name))
            return pkt

    async def wait_close(self, timeout):
        """Waits for the client to close. Returns (closed, packets it sent)."""
        seen = []
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return False, seen
            try:
                pkt = await self.read_raw(left)
            except asyncio.TimeoutError:
                return False, seen
            except (asyncio.IncompleteReadError, OSError):
                return True, seen
            self.run._trace(self, "rx", pkt.name, pkt.size, pkt.t_ns)
            seen.append(pkt.name)

    async def expect(self, ptype, timeout=None):
        """Next packet, which must be of ``ptype``. PINGREQ is answered."""
        while True:
            pkt = await self.recv(timeout, NAMES[ptype])
            if pkt.type == PINGREQ and ptype != PINGREQ:
                await self.pingresp()
                continue
            if pkt.type != ptype:
                self.run.fail("expected %s, got %s" % (NAMES[ptype], pkt.name))
            return pkt

    async def expect_close(self, timeout=2):
        """After DISCONNECT the client must close and send nothing more."""
        run = self.run
        try:
            data = await asyncio.wait_for(self.reader.read(1), timeout)
        except asyncio.TimeoutError:
            run.check(
                "MQTT-3.14.4-1",
                False,
                "connection still open %ss after DISCONNECT" % timeout,
            )
            return
        except OSError:
            data = b""
        run.check("MQTT-3.14.4-2", data == b"", "data sent after DISCONNECT")
        if data == b"":
            run.check("MQTT-3.14.4-1", True)

    # -- sending -----------------------------------------------------------

    async def send(self, ptype, flags=0, body=b""):
        data = encode(ptype, flags, body)
        run = self.run
        t_ns = time.perf_counter_ns()
        try:
            self.writer.write(data)
            await self.writer.drain()
        except OSError:
            return t_ns  # the client already left; the script finds out on recv
        run.tx_bytes += len(data)
        run._trace(self, "tx", NAMES[ptype], len(data), t_ns)
        return t_ns

    async def send_raw(self, data):
        """Sends bytes as they are, e.g. part of a packet."""
        try:
            self.writer.write(data)
            await self.writer.drain()
        except OSError:
            pass

    def drop(self):
        """Cuts the connection the way a failing network does (TCP reset)."""
        self.run._trace(self, "tx", "(drop)", 0, time.perf_counter_ns())
        self.writer.transport.abort()

    async def connack(self, rc=0, session_present=False):
        await self.send(CONNACK, 0, bytes([1 if session_present else 0, rc]))

    async def puback(self, pid):
        self.run.inflight_in.discard(pid)
        await self.send(PUBACK, 0, struct.pack("!H", pid))

    async def suback(self, pid, codes):
        await self.send(SUBACK, 0, struct.pack("!H", pid) + bytes(codes))

    async def unsuback(self, pid):
        await self.send(UNSUBACK, 0, struct.pack("!H", pid))

    async def pingresp(self):
        await self.send(PINGRESP)

    async def publish(self, topic, payload, qos=0, pid=None, retain=False, dup=False):
        flags = (8 if dup else 0) | (qos << 1) | (1 if retain else 0)
        body = _str(topic)
        if qos:
            body += struct.pack("!H", pid)
        t_ns = await self.send(PUBLISH, flags, body + payload)
        if qos:
            self.run.inflight_out[pid] = t_ns

    async def close(self):
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except OSError:
            pass


# -- decoding and checking what the client sent ------------------------------


def _string(run, body, what, req=None):
    raw = body.binary()
    try:
        s = raw.decode("utf-8")  # strict: rejects ill-formed data and surrogates
    except UnicodeDecodeError as e:
        run.check("MQTT-1.5.3-1", False, "%s: %s" % (what, e))
        if req:
            run.check(req, False, "%s is not UTF-8" % what)
        return raw.decode("utf-8", "replace")
    run.check("MQTT-1.5.3-1", True)
    run.check("MQTT-1.5.3-2", "\x00" not in s, "%s contains U+0000" % what)
    if req:
        run.check(req, True)
    return s


def _decode(run, conn, p):
    if p.type in _SERVER_ONLY or p.type not in NAMES:
        run.fail("client sent %s, which only a server sends" % p.name)
    if p.type in _FLAGS:
        want, req = _FLAGS[p.type]
        run.check(
            req,
            p.flags == want,
            "%s flags are %#x, must be %#x" % (p.name, p.flags, want),
        )
    if p.type == CONNECT:
        run.check("§3.1 CONNECT sent once per connection", not conn._seen_connect)
        conn._seen_connect = True
    try:
        _DECODERS.get(p.type, _decode_empty)(run, p)
    except ValueError:
        run.check("§2 packet well-formed", False, "%s is truncated" % p.name)
        raise ScriptAbort("%s is truncated" % p.name) from None


def _decode_empty(run, p):
    run.check(
        "§2 packet well-formed",
        not p.body,
        "%s carries %d bytes" % (p.name, len(p.body)),
    )


def _decode_connect(run, p):
    b = _Body(p.body)
    name = b.binary()
    level = b.u8()
    flags = b.u8()
    p.keepalive = b.u16()
    run.check("§3.1.2.1 protocol name", name == b"MQTT", repr(name))
    run.check("§3.1.2.2 protocol level", level == 4, "level %d" % level)
    run.check("MQTT-3.1.2-3", flags & 0x01 == 0, "reserved connect flag is set")
    p.connect_flags = flags
    p.clean_session = bool(flags & 0x02)
    if p.clean_session:
        # A clean session starts with nothing waiting for acknowledgement.
        run.inflight_in.clear()
        run.inflight_out.clear()
    has_will = bool(flags & 0x04)
    p.will_qos = (flags >> 3) & 0x03
    p.will_retain = bool(flags & 0x20)
    has_password = bool(flags & 0x40)
    has_user = bool(flags & 0x80)
    if has_will:
        run.check("MQTT-3.1.2-14", p.will_qos != 3, "Will QoS is 3")
    else:
        run.check(
            "MQTT-3.1.2-13",
            p.will_qos == 0,
            "Will QoS %d without Will Flag" % p.will_qos,
        )
        run.check("MQTT-3.1.2-15", not p.will_retain, "Will Retain without Will Flag")
    if not has_user:
        run.check(
            "MQTT-3.1.2-22", not has_password, "Password Flag without User Name Flag"
        )

    p.client_id = p.will_topic = p.will_message = p.username = p.password = None
    try:
        p.client_id = _string(run, b, "ClientId", "MQTT-3.1.3-4")
    except ValueError:
        pass
    run.check("MQTT-3.1.3-3", p.client_id is not None, "ClientId missing")
    if p.client_id is None:
        return
    if p.client_id == "":
        run.check("MQTT-3.1.3-7", p.clean_session, "empty ClientId with CleanSession 0")
    try:
        if has_will:
            p.will_topic = _string(run, b, "Will Topic", "MQTT-3.1.3-10")
            p.will_message = b.binary()
        if has_user:
            p.username = _string(run, b, "User Name", "MQTT-3.1.3-11")
        if has_password:
            p.password = b.binary()
    except ValueError:
        pass
    if has_will:
        run.check(
            "MQTT-3.1.2-9", p.will_message is not None, "Will Topic/Message missing"
        )
    if has_user:
        run.check("MQTT-3.1.2-19", p.username is not None, "User Name missing")
    if has_password:
        run.check("MQTT-3.1.2-21", p.password is not None, "Password missing")
    # Anything left after the fields the flags announce is a field the flags
    # did not announce, or fields out of order.
    extra = "%d bytes after the announced fields" % b.left
    run.check("MQTT-3.1.3-1", b.left == 0, extra)
    if not has_will:
        run.check(
            "MQTT-3.1.2-11",
            p.will_qos == 0 and not p.will_retain and b.left == 0,
            extra,
        )
    if not has_user:
        run.check("MQTT-3.1.2-18", b.left == 0, extra)
    if not has_password:
        run.check("MQTT-3.1.2-20", b.left == 0, extra)


def _decode_publish(run, p):
    p.dup = bool(p.flags & 0x08)
    p.qos = (p.flags >> 1) & 0x03
    p.retain = bool(p.flags & 0x01)
    p.topic = p.pid = None
    p.payload = b""
    if not run.check("MQTT-3.3.1-4", p.qos != 3, "both QoS bits set"):
        return
    if p.qos == 0:
        run.check("MQTT-3.3.1-2", not p.dup, "DUP set on a QoS 0 PUBLISH")
        run.check("MQTT-4.3.1-1", not p.dup, "DUP set on a QoS 0 PUBLISH")
    b = _Body(p.body)
    try:
        p.topic = _string(run, b, "Topic Name", "MQTT-3.3.2-1")
    except ValueError:
        run.check("MQTT-3.3.2-1", False, "Topic Name missing")
        raise
    run.check(
        "MQTT-3.3.2-2",
        "#" not in p.topic and "+" not in p.topic,
        "wildcard in " + p.topic,
    )
    wild = "#" in p.topic or "+" in p.topic
    run.check("MQTT-4.7.1-1", not wild, "wildcard in Topic Name " + p.topic)
    run.check("MQTT-4.7.3-1", len(p.topic) >= 1, "empty Topic Name")
    run.check("MQTT-4.7.3-2", "\x00" not in p.topic, "U+0000 in Topic Name")
    if p.qos:
        p.pid = b.u16()
        run.check("MQTT-2.3.1-1", p.pid != 0, "Packet Identifier is 0")
        if p.pid in run.inflight_in:
            run.check(
                "MQTT-3.3.1-1",
                p.dup,
                "PUBLISH %d sent again without DUP (or its Packet Identifier was "
                "reused while still in use, MQTT-2.3.1-2)" % p.pid,
            )
            if p.dup:
                run.check("MQTT-2.3.1-3", True)
        else:
            run.check("MQTT-2.3.1-2", True)
            run.check("MQTT-4.3.2-1", not p.dup, "DUP set on the first transmission")
            run.inflight_in.add(p.pid)
    p.payload = b.raw(b.left)


def _decode_puback(run, p):
    b = _Body(p.body)
    p.pid = b.u16()
    run.check("§2 packet well-formed", b.left == 0, "PUBACK carries extra bytes")
    known = p.pid in run.inflight_out
    detail = "PUBACK for %d, which is not an unacknowledged PUBLISH" % p.pid
    run.check("MQTT-2.3.1-6", known, detail)
    run.check("MQTT-3.3.4-1", known, detail)
    run.check("MQTT-4.3.2-2", known, detail)
    run.check("MQTT-4.5.0-2", known, detail)
    if known:
        oldest = next(iter(run.inflight_out))
        run.check(
            "MQTT-4.6.0-2", p.pid == oldest, "PUBACK %d before %d" % (p.pid, oldest)
        )
        run.metric(
            "inbound_qos1_ack_us", (p.t_ns - run.inflight_out.pop(p.pid)) // 1000
        )


def _check_filter(run, f):
    levels = f.split("/")
    multi = all(
        "#" not in lv or (lv == "#" and i == len(levels) - 1)
        for i, lv in enumerate(levels)
    )
    single = all("+" not in lv or lv == "+" for lv in levels)
    run.check("MQTT-4.7.1-2", multi, "misplaced # in " + f)
    run.check("MQTT-4.7.1-3", single, "+ does not fill a level in " + f)
    run.check("MQTT-4.7.3-1", len(f) >= 1, "empty Topic Filter")
    run.check("MQTT-4.7.3-2", "\x00" not in f, "U+0000 in Topic Filter")


def _decode_subscribe(run, p):
    b = _Body(p.body)
    p.pid = b.u16()
    run.check("MQTT-2.3.1-1", p.pid != 0, "Packet Identifier is 0")
    p.topics = []
    while b.left:
        f = _string(run, b, "Topic Filter", "MQTT-3.8.3-1")
        opt = b.u8()
        run.check("MQTT-3.8.3-4", opt <= 2, "requested QoS byte is %#x" % opt)
        _check_filter(run, f)
        p.topics.append((f, opt))
    run.check("MQTT-3.8.3-3", len(p.topics) >= 1, "SUBSCRIBE without Topic Filter")


def _decode_unsubscribe(run, p):
    b = _Body(p.body)
    p.pid = b.u16()
    run.check("MQTT-2.3.1-1", p.pid != 0, "Packet Identifier is 0")
    p.topics = []
    while b.left:
        f = _string(run, b, "Topic Filter", "MQTT-3.10.3-1")
        _check_filter(run, f)
        p.topics.append(f)
    run.check("MQTT-3.10.3-2", len(p.topics) >= 1, "UNSUBSCRIBE without Topic Filter")


_DECODERS = {
    CONNECT: _decode_connect,
    PUBLISH: _decode_publish,
    PUBACK: _decode_puback,
    SUBSCRIBE: _decode_subscribe,
    UNSUBSCRIBE: _decode_unsubscribe,
}


def _peek_client_id(body):
    """ClientId of a CONNECT body, leniently; None if it cannot be found."""
    try:
        b = _Body(body)
        b.binary()
        b.raw(4)
        return b.binary().decode("utf-8", "replace")
    except ValueError:
        return None


# -- the server --------------------------------------------------------------


class Broker:
    def __init__(self, scripts, host="127.0.0.1", port=0, timeout=5.0):
        self.scripts = dict(scripts)
        self.scripts[client_side.REPORT] = lambda run: _report_script(run, self)
        self.host = host
        self.port = port
        self.timeout = timeout
        self.runs = {}
        self.orphans = []  # connections that could not be tied to a scenario
        self.report = []  # what a remote DUT published about itself
        self.report_done = asyncio.Event()
        self._server = None
        self._tasks = []

    async def start(self):
        self._server = await asyncio.start_server(self._handle, self.host, self.port)
        self.port = self._server.sockets[0].getsockname()[1]
        return self.port

    async def stop(self):
        self._server.close()
        await self._server.wait_closed()
        for t in self._tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def wait(self, names, timeout):
        """Waits until the broker half of each started scenario is over."""
        runs = [self.runs[n] for n in names if n in self.runs]
        if runs:
            waits = [asyncio.ensure_future(r.done.wait()) for r in runs]
            _, pending = await asyncio.wait(waits, timeout=timeout)
            for w in pending:
                w.cancel()

    async def _handle(self, reader, writer):
        conn = Conn(reader, writer, time.perf_counter_ns())
        try:
            pkt = await conn.read_raw(self.timeout)
        except (
            asyncio.TimeoutError,
            asyncio.IncompleteReadError,
            ValueError,
            OSError,
        ) as e:
            self.orphans.append("connection without a first packet: %r" % e)
            await conn.close()
            return
        cid = _peek_client_id(pkt.body) if pkt.type == CONNECT else None
        name = (
            cid[len(client_side.CID_PREFIX) :]
            if cid and cid.startswith(client_side.CID_PREFIX)
            else None
        )
        if name not in self.scripts:
            what = (
                "first packet was %s (MQTT-3.1.0-1)" % pkt.name
                if cid is None
                else "unknown ClientId %r" % cid
            )
            self.orphans.append(what)
            await conn.close()
            return
        run = self.runs.get(name)
        if run is None:
            run = self.runs[name] = Run(name, self.timeout)
            run.t0_ns = conn.t_accept_ns
            self._tasks.append(asyncio.ensure_future(self._play(run)))
        if run.done.is_set():
            # e.g. a client that keeps reconnecting after its scenario is over
            run.values["late_connections"] = run.values.get("late_connections", 0) + 1
            await conn.close()
            return
        conn.run = run
        conn.index = len(run._all_conns)
        conn._pending = pkt
        run._all_conns.append(conn)
        run.check("MQTT-3.1.0-1", True)
        run.metric("accept_to_connect_us", (pkt.t_ns - conn.t_accept_ns) // 1000)
        await run._conns.put(conn)

    async def _play(self, run):
        try:
            await self.scripts[run.name](run)
        except ScriptAbort:
            pass
        except asyncio.CancelledError:
            run.error = "broker script did not finish"
            raise
        except Exception:
            run.error = "broker script crashed:\n" + traceback.format_exc()
        finally:
            run.duration_us = (time.perf_counter_ns() - run.t0_ns) // 1000
            for conn in run._all_conns:
                await conn.close()
            run.done.set()


async def _report_script(run, broker):
    """Collects the results a DUT publishes about itself after its scenarios."""
    c = await run.connection()
    await c.expect(CONNECT)
    await c.connack()
    try:
        while True:
            p = await c.recv(waiting_for="report")
            if p.type == DISCONNECT:
                break
            if p.type == PUBLISH:
                broker.report.append(json.loads(p.payload))
                if p.qos == 1:
                    await c.puback(p.pid)
    finally:
        broker.report_done.set()
