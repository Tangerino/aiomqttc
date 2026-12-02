"""Tests for the Config helper — defaults and representation.

We deliberately avoid Config.load()/save(), which touch config.json in the
current working directory, to keep the suite hermetic and side-effect free.
"""

from config import Config
from tests._framework import assert_equal, assert_false, assert_in


def test_defaults():
    c = Config()
    assert_equal(c.mqtt_port, 0)
    assert_false(c.mqtt_tls)
    assert_equal(c.wifi_ssid, "")
    assert_equal(c.mqtt_broker, "")


def test_repr_contains_broker_and_port():
    c = Config()
    c.mqtt_broker = "broker.local"
    c.mqtt_port = 1883
    r = repr(c)
    assert_in("broker.local", r)
    assert_in("1883", r)
