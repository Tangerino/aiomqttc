"""Tests for small standalone helpers in aiomqttc."""

import aiomqttc
from aiomqttc import generate_client_id
from tests._framework import assert_equal, assert_not_equal, assert_true


def test_generate_client_id_format():
    cid = generate_client_id()
    assert_true(cid.startswith("esp32_"), "prefix")
    # 4 random bytes -> 8 hex chars after the prefix
    assert_equal(len(cid), len("esp32_") + 8)


def test_generate_client_id_is_hex_suffix():
    suffix = generate_client_id()[len("esp32_") :]
    int(suffix, 16)  # raises ValueError if not hex -> test ERROR


def test_generate_client_id_varies():
    # Extremely unlikely to collide across 32 random bits.
    assert_not_equal(generate_client_id(), generate_client_id())


def test_log_works_without_a_hardware_clock():
    # The unix port of MicroPython has no machine.RTC; log() used to raise there.
    now = aiomqttc.RTC().datetime()
    assert_equal(len(now), 8)
    assert_true(1 <= now[1] <= 12)
    assert_equal(len(str(aiomqttc.Datetime().utc_now())), 19)
