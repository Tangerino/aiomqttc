"""Tests for MqttStats — pure counter/aggregation logic, no broker needed."""

from aiomqttc import MqttStats
from tests._framework import assert_equal


def test_publish_success_counts():
    s = MqttStats()
    s.publish(True, 12, 100)
    assert_equal(s.pub_ok_count, 1)
    assert_equal(s.pub_fail_count, 0)
    assert_equal(s.packets_sent, 1)
    assert_equal(s.bytes_sent, 100)


def test_publish_failure_counts():
    s = MqttStats()
    s.publish(False, 0, 50)
    assert_equal(s.pub_fail_count, 1)
    assert_equal(s.pub_ok_count, 0)
    assert_equal(s.bytes_sent, 50)


def test_rtt_list_capped_at_max_and_drops_oldest():
    s = MqttStats()
    for i in range(s.max_list_size + 5):
        s.publish(True, i, 10)
    assert_equal(len(s.pub_rtt_ms_list), s.max_list_size)
    # The first five samples (0..4) were dropped, so the head is now 5.
    assert_equal(s.pub_rtt_ms_list[0], 5)


def test_receive_tracks_bytes_and_count():
    s = MqttStats()
    s.receive(30)
    s.receive(70)
    assert_equal(s.packets_received, 2)
    assert_equal(s.bytes_received, 100)


def test_get_stats_averages():
    s = MqttStats()
    s.publish(True, 10, 100)
    s.publish(True, 20, 200)
    d = s.get_stats()
    assert_equal(d["pub_rtt_ms"], 15)
    assert_equal(d["pub_package_avg_size"], 150)
    assert_equal(d["pub_ok_count"], 2)


def test_get_stats_empty_is_zero():
    d = MqttStats().get_stats()
    assert_equal(d["pub_rtt_ms"], 0)
    assert_equal(d["pub_package_avg_size"], 0)
    assert_equal(d["packets_sent"], 0)


def test_reset_clears_counters():
    s = MqttStats()
    s.publish(True, 10, 100)
    s.receive(50)
    s.connect()
    s.reset()
    assert_equal(s.packets_sent, 0)
    assert_equal(s.bytes_received, 0)
    assert_equal(s.connections_sent, 0)
    assert_equal(len(s.pub_rtt_ms_list), 0)


def test_ping_stats():
    s = MqttStats()
    s.ping_sent()
    s.ping_received(42)
    d = s.get_stats()
    assert_equal(d["ping_sent_count"], 1)
    assert_equal(d["ping_received_count"], 1)
    assert_equal(d["ping_rtt_ms"], 42)


def test_connection_counters():
    s = MqttStats()
    s.connect()
    s.connect()
    s.connect_fail()
    d = s.get_stats()
    assert_equal(d["connections_sent"], 2)
    assert_equal(d["connections_failed"], 1)
