"""Tests for MQTTProtocol packet construction — the wire-format logic that can
be exercised without a real socket or broker."""

import struct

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
