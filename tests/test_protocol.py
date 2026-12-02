"""Tests for MQTTProtocol packet construction — the wire-format logic that can
be exercised without a real socket or broker."""

import asyncio
import struct

import aiomqttc
from aiomqttc import MQTTProtocol
from tests._framework import assert_equal, assert_is_none, assert_true


class _FakeClient:
    """MQTTProtocol only reads ``client.verbose`` during construction."""

    verbose = 0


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
    async def read_fails():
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
    async def read_times_out():
        raise asyncio.TimeoutError

    p = _proto()
    p.stream = _OpenStream()
    p._read_packet = read_times_out
    with _QuietLog():
        ok = await p.handle_packet()
    assert_equal(ok, False)
