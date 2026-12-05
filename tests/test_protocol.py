"""Tests for MQTTProtocol packet construction — the wire-format logic that can
be exercised without a real socket or broker."""

import asyncio
import struct

import aiomqttc
from aiomqttc import MQTTProtocol
from tests._framework import assert_equal, assert_is_none, assert_true


class _FakeClient:
    """What MQTTProtocol reads from its client."""

    verbose = 0
    clean_session = True
    max_pending = 16
    ack_timeout = 5
    local_addr = None
    connected = True
    on_message = None
    on_ping = None
    last_rx = 0

    def __init__(self):
        self.subscriptions = {}
        self.stats = aiomqttc.MqttStats()


def _proto():
    return MQTTProtocol(_FakeClient())


def test_encode_string_length_prefixed():
    assert_equal(_proto()._encode_string("MQTT"), b"\x00\x04MQTT")


def test_encode_string_accepts_bytes():
    assert_equal(_proto()._encode_string(b"ab"), b"\x00\x02ab")


def test_encode_string_empty():
    assert_equal(_proto()._encode_string(""), b"\x00\x00")


def test_packet_id_increments():
    p = _proto()
    assert_equal(p._get_packet_id(), 1)
    assert_equal(p._get_packet_id(), 2)


def test_packet_id_wraps_and_skips_zero():
    p = _proto()
    p.pid = 65534
    # (65534 + 1) % 65535 == 0 -> bumped to 1
    assert_equal(p._get_packet_id(), 1)


def test_connect_packet_protocol_name_and_level():
    pkt = _proto()._build_connect_packet(
        "cid", None, None, 60, True, None, None, 0, False
    )
    assert_equal(bytes(pkt[0:6]), b"\x00\x04MQTT")
    assert_equal(pkt[6], 4)  # protocol level 4 = MQTT 3.1.1


def test_connect_flags_clean_session():
    pkt = _proto()._build_connect_packet(
        "cid", None, None, 60, True, None, None, 0, False
    )
    assert_equal(pkt[7] & 0x02, 0x02)


def test_connect_flags_username_and_password():
    pkt = _proto()._build_connect_packet(
        "cid", "user", "pass", 60, True, None, None, 0, False
    )
    flags = pkt[7]
    assert_true(flags & 0x80, "username flag")
    assert_true(flags & 0x40, "password flag")


def test_connect_keepalive_encoded_big_endian():
    pkt = _proto()._build_connect_packet(
        "cid", None, None, 60, True, None, None, 0, False
    )
    assert_equal(struct.unpack("!H", bytes(pkt[8:10]))[0], 60)


def test_connect_will_flags():
    pkt = _proto()._build_connect_packet(
        "cid", None, None, 60, True, "will/topic", "bye", 1, True
    )
    flags = pkt[7]
    assert_true(flags & 0x04, "will flag")
    assert_equal(flags & 0x18, 1 << 3, "will qos 1")
    assert_true(flags & 0x20, "will retain")


def test_get_error_message_known_and_none():
    p = _proto()
    assert_equal(p.get_error_message(4), "Connection refused: bad username or password")
    assert_is_none(p.get_error_message(0))


def test_packet_type_constants():
    assert_equal(MQTTProtocol.CONNECT, 0x10)
    assert_equal(MQTTProtocol.PUBLISH, 0x30)
    assert_equal(MQTTProtocol.SUBSCRIBE, 0x82)
    assert_equal(MQTTProtocol.PINGREQ, 0xC0)


# --- error paths -----------------------------------------------------------
# MicroPython has no ConnectionError or TimeoutError built in. These paths
# name them, and only run when something fails.


class _OpenStream:
    """A stream that looks connected; the tests replace what reads from it."""

    writer = True

    def at_eof(self):
        return False


class _QuietLog:
    """Silences aiomqttc.log(): it needs a clock that not every port has."""

    def __enter__(self):
        self._log = aiomqttc.log
        aiomqttc.log = lambda *args: None

    def __exit__(self, *args):
        aiomqttc.log = self._log


async def _noop(*args, **kwargs):
    return None


# What a send without a connection raises: the builtin on CPython, and OSError
# on MicroPython, where the module defines ConnectionError as that.
try:
    _ConnectionError = ConnectionError
except NameError:
    _ConnectionError = OSError


async def test_send_without_stream_raises_connection_error():
    p = _proto()
    p.stream = None
    try:
        await p._send_packet(MQTTProtocol.PINGREQ, b"")
    except _ConnectionError:
        return
    raise AssertionError("expected ConnectionError")


async def test_subscribe_keeps_the_error_of_a_failed_read():
    async def read_fails(*args):
        raise OSError(104)

    p = _proto()
    p.stream = _OpenStream()
    p._send_packet = _noop
    p._read_packet = read_fails
    try:
        with _QuietLog():
            await p.subscribe("a/b", 0, 1)
    except OSError as e:
        assert_equal(e.args[0], 104)
        return
    raise AssertionError("expected OSError(104)")


async def test_handle_packet_returns_false_on_timeout():
    async def read_times_out(*args):
        raise asyncio.TimeoutError

    p = _proto()
    p.stream = _OpenStream()
    p._read_packet = read_times_out
    with _QuietLog():
        ok = await p.handle_packet()
    assert_equal(ok, False)


# --- QoS 1 acknowledgement --------------------------------------------------


async def test_publish_qos1_returns_when_the_puback_arrives():
    async def read_puback(*args):
        return MQTTProtocol.PUBACK, bytes([0, 1])

    p = _proto()
    p.stream = _OpenStream()
    p._send_packet = _noop
    p._read_packet = read_puback
    with _QuietLog():
        task = asyncio.create_task(p.publish("a/b", b"x", 1))
        await asyncio.sleep(0)  # let publish() send and start waiting
        await p.handle_packet()
        ok = await asyncio.wait_for(task, 1)
    assert_equal(ok, True)
    assert_equal(p._pending_pubacks, {})
    assert_equal(p._puback_events, {})


async def test_publish_qos1_times_out_without_puback():
    p = _proto()
    p.stream = _OpenStream()
    p._send_packet = _noop
    p._ack_timeout_sec = 0.05
    with _QuietLog():
        ok = await p.publish("a/b", b"x", 1)
    assert_equal(ok, False)
    assert_equal(p._pending_pubacks, {})
    assert_equal(p._puback_events, {})


# --- packets cut short by a lost connection --------------------------------


class _ChunkStream(_OpenStream):
    """Hands out fixed answers to buffered_read(), then nothing (EOF)."""

    def __init__(self, chunks):
        self.chunks = list(chunks)

    async def buffered_read(self, size):
        return self.chunks.pop(0) if self.chunks else b""


async def test_read_packet_returns_a_whole_packet():
    p = _proto()
    p.stream = _ChunkStream([bytes([0x30]), bytes([5]), b"\x00\x01tpp"])
    assert_equal(await p._read_packet(), (0x30, b"\x00\x01tpp"))


async def test_read_packet_drops_a_packet_cut_short():
    # The header announces 100 bytes; the connection ends after 5 of them.
    p = _proto()
    p.stream = _ChunkStream([bytes([0x30]), bytes([100]), b"\x00\x01tpp"])
    with _QuietLog():
        assert_is_none(await p._read_packet())


# --- QoS 1 messages of a persistent session --------------------------------


class _Sent:
    """Stands in for _send_packet and keeps what was sent."""

    def __init__(self):
        self.packets = []

    async def __call__(self, packet_type, payload, tail=b""):
        self.packets.append((packet_type, bytes(payload) + bytes(tail)))


async def _publish_unacknowledged(p, topic, message):
    p._ack_timeout_sec = 0.02
    with _QuietLog():
        assert_equal(await p.publish(topic, message, 1), False)


async def test_persistent_session_sends_unacknowledged_again_with_dup():
    p = _proto()
    p.client.clean_session = False
    p.stream = _OpenStream()
    p._send_packet = sent = _Sent()
    await _publish_unacknowledged(p, "a", b"1")
    await _publish_unacknowledged(p, "b", b"2")
    first = list(sent.packets)
    del sent.packets[:]
    with _QuietLog():
        await p.resume_session()
    # Same packets, in the same order, now with the DUP flag (0x08).
    assert_equal(sent.packets, [(t | 0x08, body) for t, body in first])
    assert_equal(p._pending_order, [1, 2])


async def test_persistent_session_stops_resending_after_the_puback():
    async def read_puback(*args):
        return MQTTProtocol.PUBACK, bytes([0, 1])

    p = _proto()
    p.client.clean_session = False
    p.stream = _OpenStream()
    p._send_packet = sent = _Sent()
    await _publish_unacknowledged(p, "a", b"1")
    p._read_packet = read_puback
    del sent.packets[:]
    with _QuietLog():
        await p.handle_packet()
        await p.resume_session()
    assert_equal(sent.packets, [])
    assert_equal(p._pending_pubacks, {})


async def test_clean_session_keeps_nothing_to_send_again():
    p = _proto()
    p.stream = _OpenStream()
    p._send_packet = sent = _Sent()
    await _publish_unacknowledged(p, "a", b"1")
    del sent.packets[:]
    with _QuietLog():
        await p.resume_session()
    assert_equal(sent.packets, [])
    assert_equal(p._pending_order, [])


async def test_persistent_session_keeps_only_the_newest_unacknowledged():
    p = _proto()
    p.client.clean_session = False
    p.stream = _OpenStream()
    p._send_packet = _noop
    p.client.max_pending = 2
    for i in range(4):
        await _publish_unacknowledged(p, "a", bytes([i]))
    assert_equal(p._pending_order, [3, 4])


async def test_persistent_session_keeps_sixteen_unless_told_otherwise():
    p = _proto()
    p.client.clean_session = False
    p.stream = _OpenStream()
    p._send_packet = _noop
    for i in range(20):
        await _publish_unacknowledged(p, "a", bytes([i]))
    assert_equal(p._pending_order, list(range(5, 21)))


async def test_max_pending_zero_keeps_nothing_to_send_again():
    p = _proto()
    p.client.clean_session = False
    p.client.max_pending = 0
    p.stream = _OpenStream()
    p._send_packet = sent = _Sent()
    await _publish_unacknowledged(p, "a", b"1")
    del sent.packets[:]
    with _QuietLog():
        await p.resume_session()
    assert_equal(sent.packets, [])


def test_client_takes_max_pending_and_refuses_a_bad_one():
    assert_equal(aiomqttc.MQTTClient(client_id="cid").max_pending, 16)
    client = aiomqttc.MQTTClient(client_id="cid", max_pending=3)
    assert_equal(client.max_pending, 3)
    for bad in (-1, 2.5, "4", None):
        refused = False
        try:
            aiomqttc.MQTTClient(client_id="cid", max_pending=bad)
        except ValueError:
            refused = True
        assert_true(refused)


async def test_client_max_pending_reaches_the_resend_queue():
    client = aiomqttc.MQTTClient(client_id="cid", clean_session=False, max_pending=1)
    p = client.protocol
    p.stream = _OpenStream()
    p._send_packet = _noop
    for i in range(3):
        await _publish_unacknowledged(p, "a", bytes([i]))
    assert_equal(p._pending_order, [3])


def test_packet_id_skips_ids_waiting_for_a_puback():
    p = _proto()
    p._pending_pubacks[1] = None
    p._pending_pubacks[2] = None
    assert_equal(p._get_packet_id(), 3)


# --- what a broker must not send -------------------------------------------


def _publish_packet(topic, flags=0):
    return MQTTProtocol.PUBLISH | flags, struct.pack("!H", len(topic)) + topic + b"x"


async def _handle(packet):
    """Feeds one packet to handle_packet; returns (its result, messages)."""
    messages = []

    async def read(*args):
        return packet

    async def on_message(_protocol, topic, payload, _retain):
        messages.append((topic, payload))

    p = _proto()
    p.stream = _OpenStream()
    p._read_packet = read
    p.client.on_message = on_message
    with _QuietLog():
        ok = await p.handle_packet()
    return ok, messages


async def test_a_valid_publish_is_delivered():
    assert_equal(await _handle(_publish_packet(b"a/b")), (True, [("a/b", b"x")]))


async def test_reserved_flags_close_the_connection():
    assert_equal(await _handle((MQTTProtocol.PINGRESP | 0x0F, b"")), (False, []))


async def test_unknown_packet_type_closes_the_connection():
    assert_equal(await _handle((0xF0, b"")), (False, []))


async def test_publish_with_qos_3_closes_the_connection():
    assert_equal(await _handle(_publish_packet(b"a/b", 0x06)), (False, []))


async def test_publish_with_null_in_topic_closes_the_connection():
    assert_equal(await _handle(_publish_packet(b"a/\x00b")), (False, []))


async def test_publish_with_surrogate_in_topic_closes_the_connection():
    assert_equal(await _handle(_publish_packet(b"a/\xed\xa0\x80")), (False, []))


async def test_publish_keeps_a_byte_order_mark_in_the_topic():
    ok, messages = await _handle(_publish_packet(b"\xef\xbb\xbfa"))
    assert_equal(ok, True)
    assert_equal(messages[0][0], "\ufeffa")


async def _suback(code):
    async def read(*args):
        return MQTTProtocol.SUBACK, bytes([0, 7, code])

    p = _proto()
    p.stream = _OpenStream()
    p._read_packet = read
    p.client.subscriptions["a/b"] = {"pid": 7, "qos": 1, "confirmed": False}
    with _QuietLog():
        await p.handle_packet()
    return p.client.subscriptions["a/b"]


async def test_suback_with_a_lower_qos_confirms_the_subscription():
    sub = await _suback(0)
    assert_equal(sub["confirmed"], True)
    assert_equal(sub["granted_qos"], 0)


async def test_suback_0x80_marks_the_subscription_refused():
    sub = await _suback(0x80)
    assert_equal(sub["confirmed"], False)
    assert_equal(sub.get("refused"), True)


# --- reading from the socket ------------------------------------------------


class _FakeReader:
    """Gives out what 'arrived', at most as much as asked; then EOF."""

    def __init__(self, data):
        self.data = data
        self.reads = 0

    async def read(self, n):
        self.reads += 1
        out, self.data = self.data[:n], self.data[n:]
        return out


async def test_buffered_read_takes_what_arrived_in_one_read():
    # Two packets that came together cost one read of the socket, not six.
    reader = _FakeReader(b"\x30\x05\x00\x01tpp" + b"\xd0\x00")
    p = _proto()
    p.stream = aiomqttc.StreamConnection(reader, None, False)
    assert_equal(await p._read_packet(), (0x30, b"\x00\x01tpp"))
    assert_equal(await p._read_packet(), (0xD0, b""))
    assert_equal(reader.reads, 1)


async def test_buffered_read_still_reads_a_packet_larger_than_a_chunk():
    body = b"\x00\x01t" + b"x" * 3000
    reader = _FakeReader(b"\x30\xbb\x17" + body)  # remaining length 3003
    p = _proto()
    p.stream = aiomqttc.StreamConnection(reader, None, False)
    assert_equal(await p._read_packet(), (0x30, body))


async def test_handle_packet_reports_a_closed_connection_at_once():
    p = _proto()
    p.stream = aiomqttc.StreamConnection(_FakeReader(b""), None, False)
    t0 = aiomqttc.ticks_ms()
    with _QuietLog():
        ok = await p.handle_packet()
    assert_equal(ok, False)
    assert_true(aiomqttc.ticks_diff(aiomqttc.ticks_ms(), t0) < 40)


# --- resolving the server name ----------------------------------------------


class _FakeOpen:
    """Stands in for asyncio.open_connection and records how it was called."""

    def __init__(self):
        self.calls = []
        self._real = asyncio.open_connection

    def __enter__(self):
        asyncio.open_connection = self._open
        return self

    def __exit__(self, *exc):
        asyncio.open_connection = self._real

    async def _open(self, host, port, **kwargs):
        self.calls.append((host, port, kwargs))
        return _FakeReader(b""), None


def _resolver(answer, seen):
    async def resolve(host, port):
        seen.append((host, port))
        return answer

    return resolve


async def test_without_a_resolver_the_name_goes_to_open_connection():
    with _FakeOpen() as opened:
        await aiomqttc.StreamConnection.open("broker.test", 1883)
    assert_equal(opened.calls, [("broker.test", 1883, {"ssl": False})])


async def test_resolver_gives_the_address_to_connect_to():
    seen = []
    with _FakeOpen() as opened:
        await aiomqttc.StreamConnection.open(
            "broker.test", 1883, resolver=_resolver("10.0.0.7", seen)
        )
    assert_equal(seen, [("broker.test", 1883)])
    assert_equal(opened.calls, [("10.0.0.7", 1883, {})])


async def test_resolver_may_answer_in_the_shape_of_getaddrinfo():
    answer = [(2, 1, 6, "", ("10.0.0.8", 1883)), (2, 1, 6, "", ("10.0.0.9", 1883))]
    with _FakeOpen() as opened:
        await aiomqttc.StreamConnection.open(
            "broker.test", 1883, resolver=_resolver(answer, [])
        )
    assert_equal(opened.calls[0][0], "10.0.0.8")


async def test_resolver_with_tls_keeps_the_name_for_the_certificate():
    with _FakeOpen() as opened:
        await aiomqttc.StreamConnection.open(
            "broker.test", 8883, ssl=True, resolver=_resolver("10.0.0.7", [])
        )
    assert_equal(
        opened.calls,
        [("10.0.0.7", 8883, {"ssl": True, "server_hostname": "broker.test"})],
    )


async def test_resolver_is_asked_again_on_every_connection():
    seen = []
    with _FakeOpen():
        stream = await aiomqttc.StreamConnection.open(
            "broker.test", 1883, resolver=_resolver("10.0.0.7", seen)
        )
        await stream._connect()
    assert_equal(len(seen), 2)


async def test_resolver_that_fails_fails_the_connection():
    async def broken(host, port):
        raise OSError("no answer")

    failed = False
    with _FakeOpen() as opened:
        try:
            await aiomqttc.StreamConnection.open("broker.test", 1883, resolver=broken)
        except ValueError:
            failed = True
    assert_true(failed)
    assert_equal(opened.calls, [])


async def test_resolver_answer_that_is_not_text_fails_the_connection():
    # The unix port of MicroPython packs the address into a bytearray.
    answer = [(2, 1, 6, None, bytearray(b"\x10\x02\x07\x5b\x7f\x00\x00\x01"))]
    failed = False
    with _FakeOpen():
        try:
            await aiomqttc.StreamConnection.open(
                "broker.test", 1883, resolver=_resolver(answer, [])
            )
        except ValueError:
            failed = True
    assert_true(failed)


async def test_client_hands_its_resolver_to_the_connection():
    seen = []
    client = aiomqttc.MQTTClient(
        client_id="cid", server="broker.test", resolver=_resolver("10.0.0.7", seen)
    )
    with _FakeOpen() as opened, _QuietLog():
        await client.connect(timeout_sec=1)  # the fake stream is at EOF: no CONNACK
    assert_equal(seen[0], ("broker.test", 1883))
    assert_equal(opened.calls[0][0], "10.0.0.7")


# --- writing to the socket --------------------------------------------------


class _PartialWriter:
    """Writes as MicroPython's asyncio Stream does: write(), then drain().

    The socket takes at most ``take`` bytes at a time; what is left waits in
    ``out_buf`` and drain() sends it, yielding to the scheduler in between.
    """

    def __init__(self, take):
        self.take = take
        self.wire = bytearray()
        self.out_buf = b""

    def _socket_write(self, buf):
        n = min(len(buf), self.take)
        self.wire.extend(bytes(buf[:n]))
        return n

    async def awrite(self, buf):
        if not self.out_buf:
            ret = self._socket_write(buf)
            if ret == len(buf):
                await asyncio.sleep(0)
                return
            buf = buf[ret:]
        self.out_buf += buf
        view = memoryview(self.out_buf)
        off = 0
        while off < len(view):
            await asyncio.sleep(0)
            off += self._socket_write(view[off:])
        self.out_buf = b""


async def test_two_tasks_writing_at_once_keep_their_packets_whole():
    # Without a lock, the rest of the first packet went out twice [issue 17].
    writer = _PartialWriter(take=4)
    stream = aiomqttc.StreamConnection(None, writer, True)
    first, second = b"A" * 10, b"B" * 10
    await asyncio.gather(stream.write(first), stream.write(second))
    assert_true(bytes(writer.wire) in (first + second, second + first))


async def test_three_tasks_writing_at_once_keep_their_packets_whole():
    writer = _PartialWriter(take=3)
    stream = aiomqttc.StreamConnection(None, writer, True)
    packets = [b"A" * 8, b"B" * 20, b"C" * 5]
    await asyncio.gather(*[stream.write(p) for p in packets])
    wire = bytes(writer.wire)
    assert_equal(len(wire), 33)
    for p in packets:
        assert_true(p in wire)


# --- what gets logged, and where --------------------------------------------


def _logging_proto(verbose, data):
    lines = []
    p = _proto()
    p.client.verbose = verbose
    p.client.logger = lines.append
    p.stream = aiomqttc.StreamConnection(_FakeReader(data), None, False)
    return p, lines


_PUBACK_1 = b"\x40\x02\x00\x01"


async def test_per_message_lines_need_verbose_2():
    for verbose, expected in ((0, []), (1, []), (2, ["PUBACK received for PID 1"])):
        p, lines = _logging_proto(verbose, _PUBACK_1)
        assert_equal(await p.handle_packet(), True)
        assert_equal([x for x in lines if "PUBACK" in x], expected)


async def test_errors_are_logged_even_with_verbose_0():
    p, lines = _logging_proto(0, b"")
    assert_equal(await p.handle_packet(), False)
    assert_equal(lines, ["handle_packet: connection closed by the broker."])


async def test_logger_gets_the_message_without_a_timestamp():
    p, lines = _logging_proto(2, _PUBACK_1)
    await p.handle_packet()
    assert_true("PUBACK received for PID 1" in lines)


async def test_verbose_2_dumps_the_packet_to_the_logger():
    # dump_array() used to fail on every call and log an error instead.
    p, lines = _logging_proto(2, _PUBACK_1)
    await p.handle_packet()
    text = "\n".join(lines)
    assert_true("Received packet" in text)
    assert_true("ERROR" not in text)


async def test_without_a_logger_lines_go_to_log():
    printed = []
    p = _proto()
    p.stream = aiomqttc.StreamConnection(_FakeReader(b""), None, False)
    keep, aiomqttc.log = aiomqttc.log, printed.append
    try:
        await p.handle_packet()
    finally:
        aiomqttc.log = keep
    assert_equal(printed, ["handle_packet: connection closed by the broker."])


async def _client_lines(verbose):
    lines = []
    client = aiomqttc.MQTTClient(
        client_id="cid", server="broker.test", verbose=verbose, logger=lines.append
    )
    with _FakeOpen():
        await client.connect(timeout_sec=1)  # the fake stream is at EOF: no CONNACK
    return lines


async def test_routine_lines_need_verbose_1():
    quiet = await _client_lines(0)
    assert_true(len(quiet) > 0)  # the failure itself is reported
    assert_equal([x for x in quiet if "Connecting to" in x], [])
    chatty = await _client_lines(1)
    assert_equal(len([x for x in chatty if "Connecting to" in x]), 1)


# --- copies of the payload [issue 19] ---------------------------------------


class _PieceReader:
    """Gives out the data in pieces of at most ``piece`` bytes; then EOF."""

    def __init__(self, data, piece):
        self.data, self.piece = data, piece

    async def read(self, n):
        n = min(n, self.piece)
        out, self.data = self.data[:n], self.data[n:]
        return out


def _remaining_length(n):
    out = bytearray()
    while True:
        b, n = n % 128, n // 128
        out.append(b | 0x80 if n else b)
        if not n:
            return bytes(out)


def _publish_wire(topic, message, qos=0, pid=7):
    body = struct.pack("!H", len(topic)) + topic
    if qos:
        body += struct.pack("!H", pid)
    body += message
    return bytes([0x30 | qos << 1]) + _remaining_length(len(body)) + body


async def _deliver(wire, piece):
    got = []

    async def on_message(client, topic, payload, retain):
        got.append((topic, payload))

    p = _proto()
    p.client.on_message = on_message
    p._send_packet = _noop
    p.stream = aiomqttc.StreamConnection(_PieceReader(wire, piece), None, False)
    while p.stream.at_eof() is False and (p.stream._buffer or p.stream.reader.data):
        with _QuietLog():
            if not await p.handle_packet():
                break
    return got


async def test_messages_of_every_size_arrive_whole_however_the_bytes_come():
    sizes = (0, 1, 100, 509, 510, 511, 512, 513, 1460, 3000, 20000)
    for piece in (1, 7, 512, 1460, 100000):
        wire = b""
        expected = []
        for i, size in enumerate(sizes):
            message = (b"%d-abcdefghijklmnopqrstuvwxyz" % i * (size // 20 + 1))[:size]
            wire += _publish_wire(b"t/%d" % i, message, qos=i % 2)
            expected.append(("t/%d" % i, message))
        assert_equal(await _deliver(wire, piece), expected)


async def test_a_large_message_reaches_the_application_as_bytes():
    got = await _deliver(_publish_wire(b"t", b"x" * 5000), 1460)
    assert_true(isinstance(got[0][1], bytes))


async def test_a_large_message_cut_short_is_not_delivered():
    wire = _publish_wire(b"t", b"x" * 5000)[:3000]
    assert_equal(await _deliver(wire, 1460), [])


async def test_a_large_publish_shorter_than_its_topic_closes_the_connection():
    # Remaining length 600, but the topic claims 60000 bytes.
    wire = b"\x30" + _remaining_length(600) + b"\xea\x60" + b"x" * 598
    p = _proto()
    p.stream = aiomqttc.StreamConnection(_PieceReader(wire, 1460), None, False)
    with _QuietLog():
        assert_equal(await p.handle_packet(), False)


class _Wire:
    writer = True

    def __init__(self):
        self.sent = []

    async def write(self, data, timeout=None):
        self.sent.append(bytes(data))


async def test_publish_goes_out_as_one_write_with_the_right_bytes():
    for size in (0, 1, 120, 121, 16376, 16377, 70000):
        p = _proto()
        p.stream = wire = _Wire()
        message = (b"0123456789" * (size // 10 + 1))[:size]
        await p.publish("t/a", message, 0)
        assert_equal(len(wire.sent), 1)
        assert_equal(wire.sent[0], _publish_wire(b"t/a", message))


async def test_publish_qos1_puts_the_packet_identifier_before_the_message():
    p = _proto()
    p.stream = wire = _Wire()
    p._ack_timeout_sec = 0.02
    with _QuietLog():
        await p.publish("t", b"hello", 1)
    assert_equal(wire.sent[0], _publish_wire(b"t", b"hello", qos=1, pid=1))


async def test_a_confirmed_subscription_is_a_routine_line():
    # SUBACK for packet identifier 1, QoS 0 granted.
    for verbose, expected in ((0, []), (1, ["Subscription to a/b confirmed"])):
        p, lines = _logging_proto(verbose, b"\x90\x03\x00\x01\x00")
        p.client.subscriptions["a/b"] = {"pid": 1, "qos": 0, "confirmed": False}
        assert_equal(await p.handle_packet(), True)
        assert_equal(lines, expected)


# --- how long a QoS 1 publish waits [issue 22] -----------------------------


def test_client_takes_ack_timeout_and_refuses_a_bad_one():
    assert_equal(aiomqttc.MQTTClient(client_id="cid").ack_timeout, 5)
    assert_equal(aiomqttc.MQTTClient(client_id="cid", ack_timeout=15).ack_timeout, 15)
    for bad in (0, -1):
        refused = False
        try:
            aiomqttc.MQTTClient(client_id="cid", ack_timeout=bad)
        except ValueError:
            refused = True
        assert_true(refused)


async def test_ack_timeout_is_how_long_publish_waits_for_the_puback():
    client = aiomqttc.MQTTClient(client_id="cid", ack_timeout=0.05)
    p = client.protocol
    p.stream = _OpenStream()
    p._send_packet = _noop
    t0 = aiomqttc.ticks_ms()
    with _QuietLog():
        assert_equal(await p.publish("a", b"1", 1), False)
    waited = aiomqttc.ticks_diff(aiomqttc.ticks_ms(), t0)
    assert_true(40 <= waited < 1000)


def test_the_old_private_name_still_reaches_the_timeout():
    client = aiomqttc.MQTTClient(client_id="cid")
    client.protocol._ack_timeout_sec = 15
    assert_equal(client.ack_timeout, 15)
    assert_equal(client.protocol._ack_timeout_sec, 15)


# --- subscribe() that waits for the answer [issue 23] ----------------------


def _waiting_client(answer=b""):
    """A client whose next packet from the broker is ``answer``."""
    client = aiomqttc.MQTTClient(client_id="cid", ack_timeout=0.05)
    client.connected = True
    p = client.protocol
    p._send_packet = _noop
    p.stream = aiomqttc.StreamConnection(_FakeReader(answer), None, False)
    return client


async def _answer_soon(client):
    await asyncio.sleep(0.01)
    with _QuietLog():
        await client.protocol.handle_packet()


async def _with_answer(client, request):
    result, _ = await asyncio.gather(request, _answer_soon(client))
    return result


async def test_subscribe_returns_at_once_unless_asked_to_wait():
    client = _waiting_client()
    assert_is_none(await client.subscribe("a/b", 1))
    assert_equal(client.subscriptions["a/b"]["confirmed"], False)


async def test_subscribe_wait_is_true_when_the_broker_grants():
    client = _waiting_client(b"\x90\x03\x00\x01\x01")
    ok = await _with_answer(client, client.subscribe("a/b", 1, wait=True, timeout=1))
    assert_equal(ok, True)
    assert_equal(client.subscriptions["a/b"]["confirmed"], True)


async def test_subscribe_wait_is_false_when_the_broker_refuses():
    client = _waiting_client(b"\x90\x03\x00\x01\x80")
    ok = await _with_answer(client, client.subscribe("a/b", 1, wait=True, timeout=1))
    assert_equal(ok, False)
    assert_equal(client.subscriptions["a/b"].get("refused"), True)


async def test_subscribe_wait_is_false_after_the_timeout():
    client = _waiting_client()
    t0 = aiomqttc.ticks_ms()
    assert_equal(await client.subscribe("a/b", 1, wait=True), False)
    waited = aiomqttc.ticks_diff(aiomqttc.ticks_ms(), t0)
    assert_true(40 <= waited < 1000)  # ack_timeout, 0.05 s here


async def test_subscribe_wait_is_false_at_once_when_the_connection_closes():
    client = _waiting_client()

    async def close_soon():
        await asyncio.sleep(0.01)
        await client.protocol.close()

    t0 = aiomqttc.ticks_ms()
    ok, _ = await asyncio.gather(
        client.subscribe("a/b", 1, wait=True, timeout=5), close_soon()
    )
    assert_equal(ok, False)
    assert_true(aiomqttc.ticks_diff(aiomqttc.ticks_ms(), t0) < 1000)


async def test_an_answer_to_another_request_does_not_end_the_wait():
    client = _waiting_client(b"\x90\x03\x00\x63\x00")  # SUBACK for pid 99
    ok = await _with_answer(client, client.subscribe("a/b", 1, wait=True))
    assert_equal(ok, False)


async def test_unsubscribe_wait_is_true_when_the_broker_answers():
    client = _waiting_client(b"\xb0\x02\x00\x01")
    client.subscriptions["a/b"] = {"pid": 9, "qos": 0, "confirmed": True}
    ok = await _with_answer(client, client.unsubscribe("a/b", wait=True, timeout=1))
    assert_equal(ok, True)
    assert_true("a/b" not in client.subscriptions)


# --- keep-alive timing [issue 25] ------------------------------------------


def test_keep_alive_times_default_to_fractions_of_keepalive():
    client = aiomqttc.MQTTClient(client_id="cid", keepalive=240)
    assert_equal(client._ping_after_ms(), 120_000)
    assert_equal(client._dead_after_ms(), 360_000)


def test_keep_alive_times_can_be_chosen():
    client = aiomqttc.MQTTClient(
        client_id="cid", keepalive=240, ping_interval=60, silence_timeout=240
    )
    assert_equal(client._ping_after_ms(), 60_000)
    assert_equal(client._dead_after_ms(), 240_000)
    for bad in ({"ping_interval": 0}, {"silence_timeout": -1}):
        refused = False
        try:
            aiomqttc.MQTTClient(client_id="cid", **bad)
        except ValueError:
            refused = True
        assert_true(refused)


async def _keep_alive_once(client, silent_ms):
    """Runs the keep-alive loop once, ``silent_ms`` after the last packet."""
    seen = []

    async def ping():
        seen.append("ping")

    async def handle_disconnect(return_code=None):
        seen.append("closed")
        client.connected = False

    client.protocol.ping = ping
    client.handle_disconnect = handle_disconnect
    client.connected = True
    now = aiomqttc.ticks_ms()
    client.last_rx = client.last_ping = aiomqttc.ticks_add(now, -silent_ms)

    async def stop_soon():
        await asyncio.sleep(0.05)
        client.connected = False

    with _QuietLog():
        await asyncio.gather(client._keep_alive(), stop_soon())
    return seen


async def test_ping_interval_and_silence_timeout_drive_the_keep_alive():
    def client(**times):
        return aiomqttc.MQTTClient(client_id="cid", keepalive=240, **times)

    # 70 s of silence: nothing by default, a ping with ping_interval=60.
    assert_equal(await _keep_alive_once(client(), 70_000), [])
    assert_equal(await _keep_alive_once(client(ping_interval=60), 70_000), ["ping"])
    # 250 s: a ping by default, the connection closed with silence_timeout=240.
    assert_equal(await _keep_alive_once(client(), 250_000), ["ping"])
    assert_equal(
        await _keep_alive_once(client(silence_timeout=240), 250_000),
        ["ping", "closed"],
    )


# --- a requested disconnect is not an error --------------------------------


async def test_a_closed_stream_after_disconnect_is_not_logged():
    # Same input as a broker closing the connection, but the client asked.
    p, lines = _logging_proto(0, b"")
    p.client.connected = False
    assert_equal(await p.handle_packet(), False)
    assert_equal(lines, [])


async def test_on_message_receives_the_client():
    seen = []

    async def on_message(client, topic, payload, retain):
        seen.append(client)

    # PUBLISH, QoS 0, topic "a", payload "x".
    p, _ = _logging_proto(0, b"\x30\x04\x00\x01ax")
    p.client.on_message = on_message
    assert_equal(await p.handle_packet(), True)
    assert_true(seen[0] is p.client)
