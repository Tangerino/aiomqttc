![Keep a Changelog](https://img.shields.io/badge/changelog-keep-blue?style=flat-square)

[Keep a Changelog]: https://keepachangelog.com/en/1.0.0/

[Semantic Versioning]: https://semver.org/spec/v2.0.0.html

# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog] and this project adheres to [Semantic Versioning].

## [Unreleased]

## [1.2.1] - 2026-12-05

### Fixed

- `disconnect()` logged "Receive error, closing the connection" with
  `verbose=0` (and "connection closed by the broker" on CPython, an `EBADF`
  error on MicroPython). A disconnection the application asked for is no
  longer logged as an error.
- `on_message` received the internal protocol object as its first argument.
  It now receives the client, as documented.

## [1.2.0] - 2026-12-05

### Added

- `MQTTClient(ack_timeout=5)`: how long a QoS 1 `publish()` waits for its
  PUBACK. It was fixed at 5 seconds. ([#22])
- `subscribe(topic, qos, wait=True)` and `unsubscribe(topic, wait=True)` wait
  for the broker's answer and return whether it accepted. `timeout` sets how
  long; the default is `ack_timeout`. Without `wait` nothing changes. ([#23])
- `MQTTClient(local_addr="...")`: the local IP address the connection leaves
  from, for a device with more than one network interface up. On MicroPython
  the library opens the socket itself to bind it, since
  `asyncio.open_connection` cannot. ([#24])
- `MQTTClient(ping_interval=..., silence_timeout=...)`: seconds between
  PINGREQs and seconds of silence after which the connection is closed. The
  defaults stay `keepalive / 2` and `keepalive * 1.5`. ([#25])

[#22]: https://github.com/Tangerino/aiomqttc/issues/22
[#23]: https://github.com/Tangerino/aiomqttc/issues/23
[#24]: https://github.com/Tangerino/aiomqttc/issues/24
[#25]: https://github.com/Tangerino/aiomqttc/issues/25

### Fixed

- API documentation: `subscribe()` listed a `callback` parameter that does
  not exist and a return value it never had.

- "Subscription to ... confirmed" was still logged with `verbose=0`. It is a
  routine line and now needs `verbose=1`, as documented.
- README: the basic usage example used callback signatures the client does
  not call (`on_connect(client, userdata, flags, rc)` and
  `on_message(topic, message, retain)`), so it failed on connection. They are
  `on_connect(client, rc)` and `on_message(client, topic, message, retain)`.
- README: the "Tested on" note named a board and a MicroPython version from
  2025. It now lists what version 1.1.0 was run on.

## [1.1.0] - 2026-12-05

### Upgrading from 1.0.x

Two changes can affect an existing application. Neither changes the API.

- **The log is quiet by default.** With `verbose=0`, which is the default,
  only errors and disconnections are logged. If you relied on seeing
  "Connected", "Subscribed to ..." or the loop messages, pass `verbose=1`.
  The one line per PUBACK is now `verbose=2` only.
- **A malformed PUBLISH closes the connection.** A PUBLISH whose topic length
  is larger than the packet used to be delivered with its topic cut short. A
  correct broker never sends one.

### Added

- `MQTTClient(logger=...)`: a callable that receives every log line instead
  of `print`, so an application can route them to its own log or drop them
  ([#18](https://github.com/Tangerino/aiomqttc/issues/18)).

### Changed

- **Breaking:** `verbose` now controls what is logged. With the default `verbose=0` only
  errors and disconnections are logged. Routine lines (connected, subscribed,
  the loops starting and stopping) need `verbose=1`, and the line for each
  PUBACK, SUBACK and UNSUBACK needs `verbose=2`. They used to be printed
  always. Set `verbose=1` to get the previous output back, without the
  per-message lines.
- A message is copied fewer times on its way out and in
  ([#19](https://github.com/Tangerino/aiomqttc/issues/19)). A PUBLISH is
  built in one buffer of its exact size, still sent in one write. Incoming
  data is read with an index instead of slicing the buffer on every read, and
  a message larger than 512 bytes is read straight into the object the
  application receives. On an ESP32-P4, for an 8 kB message, the memory
  allocated per publish went from 17.1 kB to 9.0 kB, and per message received
  from 46.5 kB to 22.0 kB.
- **Breaking:** a PUBLISH whose topic length is larger than the packet now
  closes the connection. Its topic used to be cut short without an error.

### Fixed

- With `verbose=2` every packet dump failed and logged
  `ERROR - dump_array` instead of the packet.
- On MicroPython, two tasks writing at the same time could put the same bytes
  on the wire twice when the socket took only part of a packet: a publish
  while a PUBACK or a PINGREQ was going out, with a large payload or a slow
  link. The broker saw a malformed packet and closed the connection. Writes
  are now serialized, one packet at a time
  ([#17](https://github.com/Tangerino/aiomqttc/issues/17)).

## [1.0.11] - 2026-12-05

### Added

- `MQTTClient(max_pending=16)`: how many unacknowledged QoS 1 messages a
  persistent session keeps to send again on reconnection. It was fixed at 16.
  `0` keeps none.

## [1.0.10] - 2026-12-05

### Added

- `MQTTClient(resolver=...)`: an optional coroutine function that resolves the
  broker name, so that a DNS lookup does not stop the event loop on
  MicroPython. For example `resolver=aiodns.getaddrinfo`, with
  [aiodns](https://github.com/vshymanskyy/aiodns). Without it nothing changes.

### Fixed

- On a MicroPython port without `machine.RTC`, such as the unix port, every
  log line raised `AttributeError`, so `connect()` failed before it started.
  The time now comes from the system clock there.

## [1.0.9] - 2026-12-05

### Added

- With `clean_session=False`, QoS 1 messages that were never acknowledged are
  sent again when the client reconnects, with the DUP flag and their original
  packet identifiers, as MQTT 3.1.1 requires ([MQTT-4.4.0-1]). The newest 16
  are kept. `publish()` still returns `False` for them; do not publish them
  again from the application, or they are delivered twice. With the default
  `clean_session=True` nothing changes.
- `run_conformance.py` and `tests/conformance/`: a scripted broker that checks
  every packet a client sends against the normative statements of MQTT 3.1.1
  and times it, on CPython, MicroPython and boards.
- `run_conformance.py --interop HOST PORT`: interoperability scenarios against
  a real broker (round trips, wildcards, retained, will, offline queue, Keep
  Alive, session takeover), with the same timing.
- Conformance adapters for `umqtt.simple` and `umqtt.robust` (micropython-lib),
  so the same scenarios run against them: `--client umqtt.simple`.

- A subscription the broker refuses (SUBACK 0x80) is no longer marked as
  confirmed: its entry in `client.subscriptions` gets `"refused": True`. A
  confirmed one also gets `"granted_qos"`, which may be lower than requested.

### Changed

- A packet the broker is not allowed to send now closes the connection, as
  MQTT 3.1.1 requires: an unknown packet type, reserved flags changed, a
  PUBLISH with both QoS bits set, or a topic that is not a valid string (it
  contains U+0000, a surrogate or ill-formed UTF-8). They used to be ignored
  or delivered.
- When the connection is lost, or the broker stops answering PINGREQ, the
  client now closes the socket, calls `on_disconnect` and, if configured,
  reconnects. It used to only mark itself as disconnected and leave the
  socket and a background task behind.
- A QoS 1 `publish()` waiting for its PUBACK returns `False` as soon as the
  connection is lost, instead of after the 5 s timeout.
- A QoS 1 `publish()` now returns as soon as its PUBACK arrives. It used to
  look for the acknowledgement every 100 ms, so each QoS 1 message took at
  least that long, about 10 messages per second at most.
- Incoming data is read from the socket in chunks of up to 512 bytes instead
  of three reads per packet. On an ESP32-P4 over Wi-Fi this took inbound
  QoS 1 from 230 to 710 messages per second.
- A connection closed by the broker is noticed at once; it used to take an
  extra 50 ms.

### Fixed

- A packet cut short by a lost connection was handed to the application as a
  shorter message. It is now discarded.
- On MicroPython, error paths raised `NameError`: the module used the builtins
  `TimeoutError` and `ConnectionError`, which MicroPython does not have. A
  timeout while reading a packet, or sending while disconnected, now behaves as
  on CPython. On MicroPython `ConnectionError` is `OSError`.

## [1.0.8] - 2026-12-02

### Fixed

- `aiomqttc.py` on `main` no longer parsed after the API documentation commit
  (`22ef180`): a duplicated `_read_packet` fragment and repeated constructor
  arguments caused an `IndentationError` on import, on both CPython and
  MicroPython ([#8](https://github.com/Tangerino/aiomqttc/issues/8),
  [#9](https://github.com/Tangerino/aiomqttc/issues/9)).

### Added

- Dependency-free test suite that runs on CPython and MicroPython:
  `python run_tests.py`.
- `package.json`, so a board can install the module with
  `mpremote mip install github:Tangerino/aiomqttc`.

### Changed

- Only `aiomqttc.py` is packaged; the example application files (`main`, `wifi`,
  `config`) are no longer installed as top-level modules.
- `LICENSE` now carries the full Unlicense text.

## [1.0.4] - 2025-05-20

### Added

- Support to `clean_session` parameter in the class constructor.
- Support to last will message in the class constructor.
- Integrated [Ruff](https://docs.astral.sh/ruff/) for linting and formatting.
    - Added optional [dev] dependencies in pyproject.toml for development tools:
    - ruff for linting and formatting
    - pre-commit for enforcing code quality on commits

### Changed

- Reorganized `CHANGELOG.md` with badges, proper Markdown formatting, and clarified descriptions for all past releases.
- Reformatted codebase to comply with Ruff's default style rules.
- Updated pyproject.toml to follow the latest Ruff configuration structure ([tool.ruff.lint] instead of top-level
  extend-select).
- Disabled Ruff rule RUF012 to maintain MicroPython compatibility (no ClassVar).
- The main application now publishes a copy of each stats message to /test/test, creating a feedback loop for
  stress-testing both publish and subscribe paths.

## [1.0.3] - 2025-05-18

### Added

- Device send statistics to track the number of messages sent, received, and acknowledged, etc.
    - We can subscribe to the `micropython/stats` topic to receive the statistics.
    - To display the statistics in a nice way in the terminal, use:
      ```bash
       mosquitto_sub \
      --host <host> \
      --port <port> \
      -u <username> -P <password> \
      -t micropython/stats -q 1 |
      while read -r line; do
        date
        echo "$line" | jq -r '
          to_entries[] |
          .key as $section |
          .value | to_entries | sort_by(.key)[] |
          "\($section) | \(.key) | \(.value)"
        ' | column -t -s '|'
        echo
      done
      ```
        - You will see a nice table with the statistics such as:
          ```bash
            Tue May 20 00:15:08 -03 2025
            client    _id                     esp32_client_8378
            client    bytes_received          1337
            client    bytes_sent              21351635
            client    connections_failed      12
            client    connections_sent        18
            client    packets_received        140
            client    packets_sent            155652
            client    ping_received_count     18710
            client    ping_rtt_ms             70
            client    ping_sent_count         18713
            client    pub_fail_count          5
            client    pub_ok_count            155647
            client    pub_package_avg_size    95
            client    pub_rtt_ms              121
            client    sub_package_avg_size    9
            wifi      ip                      192.168.86.21
            wifi      mac                     c8:c9:a3:d4:85:ec
            wifi      signal                  -79
            wifi      signal_lowest           -98
            uptime    uptime                  1d 18h 6m 19s
            uptime    uptime_sec              151579
            ram       allocated               40736
            ram       free                    4068960
            ram       free_lowest             3932192
            ram       max_allocated           112000

- Refactored `main()` for robustness and clarity; added support for client statistics reporting.
- Tested under very low Wi-Fi signal conditions:
    - The device was placed in a location with very low Wi-Fi signal strength.
    - The device was able to connect to the broker and publish messages, but with high latency and packet drops.
    - The device was able to reconnect to the broker after a network disconnect.
- Notice the very low Wi-Fi signal as of -96 dBm. This is a good test case to see how the library handles low signal
  strength.
- ⚠️ At this signal level, expect:
    - Very high latency and jitter
    - Frequent packet drops, making MQTT with QoS > 0 unreliable
    - Difficulty maintaining TCP connections
    - Possible disconnects during idle periods

### Changed

- QoS 1 `publish()` method now tracks PUBACKs with a simple in-memory dict.
- PUBACKs now clear pending messages, unblocking retries and marking them acknowledged.

### Fixed

- Prevented multiple in-flight QoS 1 messages with conflicting PIDs.
- Enhanced error handling for MQTT connection failures and timeouts.
- Removed invalid raise statement
- Fixed PID generation being called twice.

## [1.0.1] - 2025-05-16

### Changed

- Transform all MQTT callbacks to async functions.
- All callbacks are now passed the client instance as the first argument.

### Added

- Changelog file.
- New callback for `ping` events. Ping callback signature is `async def on_ping(client, request: bool, rtt_ms: int)`.
- Demo prints out ping RTT and RAM usage

```bash
2000-01-01 00:01:33.406 Published message to micropython/test with PID 69
2000-01-01 00:01:35.454 Published message to micropython/test with PID 71
2000-01-01 00:01:35.498 PUBACK received for PID 71
2000-01-01 00:01:35.745     Free RAM...........:   1910 Kb
2000-01-01 00:01:35.747     Allocated RAM......:     86 Kb
2000-01-01 00:01:35.749     Lowest Free RAM....:   1888 Kb
2000-01-01 00:01:35.756     Max Allocated RAM..:    109 Kb
2000-01-01 00:01:36.459 Publishing: Periodic message #71 from MicroPython
2000-01-01 00:01:36.476 Published message to micropython/test with PID 72
2000-01-01 00:01:37.589 PING sent to broker
2000-01-01 00:01:37.626 PING response received from broker in 46 ms
2000-01-01 00:01:38.520 Publishing: Periodic message #73 from MicroPython
2000-01-01 00:01:38.533 Published message to micropython/test with PID 74
2000-01-01 00:01:38.571 PUBACK received for PID 74
```

## [1.0.0] - 2025-05-15

### Added

- Initial public release.

