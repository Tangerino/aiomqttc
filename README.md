# aiomqttc - Asynchronous MQTT Client

An asynchronous MQTT client implementation compatible with both standard Python and MicroPython environments,
particularly optimized for ESP32 platforms.

Tested with version 1.2.0:

| Runtime | Unit tests | MQTT conformance and interoperability |
|---|---|---|
| CPython 3.13 | yes | yes |
| MicroPython 1.29.0, unix port | yes | yes |
| MicroPython 1.29.0, ESP32-P4 over Wi-Fi | yes | yes |

Earlier versions were also run on an ESP32-P4 with MicroPython 1.27.0 and on
the unix port of MicroPython 1.26.0. See [CONFORMANCE.md](CONFORMANCE.md) for
the conformance matrix.

## Features

- Fully asynchronous operation using Python's `asyncio`
- Support for both CPython and MicroPython runtimes
- Automatic reconnection with configurable backoff strategy
- QoS 0 and QoS 1 message support
- SSL/TLS connection support
- Topic subscription and message callback handling
- Keep-alive and ping management
- Clean connection termination

## Development Setup

This project uses [`pre-commit`](https://pre-commit.com/) to enforce code quality using [Ruff](https://docs.astral.sh/ruff/).

Install it once:

```bash
pip install pre-commit
pre-commit install
```

Then, every time you commit, it will run the configured hooks.


## Installation

### For Python environments:

## Install UV if you don't have it yet

```bash
curl -sSf https://install.ultraviolet.rs | sh
```

## Clone the repository
```bash
git clone https://github.com/Tangerino/aiomqttc.git
cd aiomqttc
```

## Install the package
```bash
uv venv && uv pip install -e .
```

## Run the example
```bash
uv run main.py
2025-05-18 08:53:34.922 Stating aiomqttc example
Error reading config file: [Errno 2] No such file or directory: 'config.json'
Config file created with default values.
2025-05-18 08:53:34.923 Running... (Press Ctrl+C to exit)
2025-05-18 08:53:34.923 Connecting to broker...
2025-05-18 08:53:34.923 MQTTClient:connect. Connecting to :0
```

- ⚠️ Remember to configure the `config.json` file with your MQTT broker details.

## For MicroPython environments:

The library is a single, self-contained file with no dependency on the example
application code. Install it with
[`mip`](https://docs.micropython.org/en/latest/reference/packages.html):

```bash
mpremote mip install github:Tangerino/aiomqttc
```

or, from the REPL of a board that is already online:

```python
import mip
mip.install("github:Tangerino/aiomqttc")
```

Or simply copy `aiomqttc.py` to your device. Either way, import it directly:

```python
from aiomqttc import MQTTClient
```

Bringing up the network interface (Wi-Fi, Ethernet, PPP, ...) is the
application's responsibility; the client only needs an interface that is already
up and a broker `host`/`port`. The same `aiomqttc.py` runs unchanged on CPython.

## Tests

A dependency-free test suite (no pytest required) runs on both CPython and
MicroPython:

```bash
python run_tests.py
```

## Configuration

The client can be configured via a JSON file. Here's an example config.json:

```json
{
  "wifi": {
    "ssid": "your_wifi_name",
    "password": "your_wifi_password"
  },
  "mqtt": {
    "broker": "broker.example.com",
    "port": 8883,
    "username": "your_username",
    "password": "your_password",
    "tls": true
  }
} 
```

## Basic usage

```python
import asyncio
from aiomqttc import MQTTClient


async def on_connect_callback(client, rc):
    print(f"Connected with result code {rc}")
    # Subscribe to a topic
    await client.subscribe("home/+/status", qos=1)


async def message_callback(client, topic, message, retain):
    print(f"Received message on {topic}: {message}")


async def main():
    # Create an MQTT client
    client = MQTTClient(
        client_id="my_client",
        server="mqtt.example.com",
        port=1883,
        user="username",
        password="password",
        keepalive=60
    )

    # Set up callback for incoming messages
    client.on_connect = on_connect_callback
    client.on_message = message_callback

    # Connect to broker
    await client.connect()

    # Keep the connection alive
    try:
        while True:
            # Publish a message
            await client.publish("home/kitchen/status", "online", qos=1, retain=True)
            await asyncio.sleep(1)
    except KeyboardInterrupt:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
```

## Cross-Environment Development Benefits

One of the key advantages of aiomqttc is its ability to run identical code in both standard Python and MicroPython
environments, which offers several benefits:

### Streamlined Development Workflow
- Test on desktop, deploy to microcontrollers: Debug complex MQTT interactions on your PC before deploying to
resource-constrained devices
- Faster iteration cycles: Develop and test on CPython where debugging tools are more advanced, then deploy tested code to
MicroPython
- Consistent behavior: The same code behaves predictably across platforms, reducing environment-specific bugs

### Simplified Debugging
- Use Python's rich debugging tools in your development environment before deploying
- Test network recovery and edge cases on your development machine
- Validate MQTT communication patterns without flashing hardware repeatedly

### Advanced Use Cases
- Run the same code on ESP32 edge devices and Python-based gateways
- Create IoT systems with identical protocol handling across the entire device ecosystem
- Maintain a single codebase for all MQTT-connected components in your project

- ### Performance Optimizations
The library automatically adjusts its behavior based on the runtime environment:

- Optimizes memory usage on MicroPython platforms
- Takes advantage of more advanced asyncio features when running in CPython
- Maintains consistent API despite different underlying implementations

## API Reference
MQTTClient Class
```python
MQTTClient(client_id=None, server=None, port=1883, user=None,
           password=None, keepalive=60, ssl=False, ssl_params=None,
           verbose=0, resolver=None, max_pending=16, logger=None,
           ack_timeout=5, ping_interval=None, silence_timeout=None,
           local_addr=None)
```
### Parameters
- client_id: Unique client identifier (auto-generated if not provided)
- server: MQTT broker hostname or IP address
- port: MQTT broker port (default: 1883)
- user: Username for authentication
- password: Password for authentication
- keepalive: Keepalive interval in seconds (default: 60)
- ssl: Enable SSL/TLS connection (default: False)
- ssl_params: SSL parameters as dictionary
- verbose: Logging verbosity. 0: errors and disconnections only; 1: also
  routine events (connected, subscribed, loops starting and stopping); 2: also
  one line per message and packet dumps
- logger: Optional callable `logger(message)` that receives the log lines
  instead of `print` (default: None, lines are printed with a timestamp)
- resolver: Optional coroutine function that resolves the broker name (see below)
- max_pending: With `clean_session=False`, how many unacknowledged QoS 1
  messages are kept to be sent again on reconnection (default: 16; 0 keeps none)
- ack_timeout: Seconds a QoS 1 `publish()` waits for its PUBACK (default: 5)
- ping_interval: Seconds between PINGREQs (default: None, `keepalive / 2`)
- silence_timeout: Seconds without receiving anything after which the
  connection is closed as dead (default: None, `keepalive * 1.5`)
- local_addr: Local IP address to connect from, for a device with more than
  one network interface up (default: None, the system chooses)

### Logging

By default the client logs only errors and disconnections. `verbose` adds more:

| `verbose` | What is logged |
|---|---|
| 0 (default) | errors and disconnections |
| 1 | also routine events: connected, subscribed, the loops starting and stopping |
| 2 | also one line per PUBACK, SUBACK and UNSUBACK, and a dump of every packet |

The lines are printed with a timestamp. To send them somewhere else, or to
drop them, pass a `logger`. It receives each line without the timestamp:

```python
def to_my_log(message):
    my_app_log.info("mqtt: " + message)

client = MQTTClient(server="broker.example.com", verbose=1, logger=to_my_log)
```

Versions before 1.1.0 printed the routine and per-message lines whatever
`verbose` was. Pass `verbose=1` to see the routine lines again.

### Non-blocking DNS (optional)

On MicroPython, `asyncio.open_connection` looks the broker name up with a
blocking `socket.getaddrinfo`: every task stops until the answer comes, or
until the lookup times out. To avoid that, pass a `resolver`, a coroutine
function `resolver(host, port)` that returns the address as a string or a
list in the shape of `socket.getaddrinfo`. It is called on every connection
and reconnection.

aiomqttc does not ship a resolver. One that fits is
[aiodns](https://github.com/vshymanskyy/aiodns) by Volodymyr Shymanskyy:

```python
import aiodns
from aiomqttc import MQTTClient

client = MQTTClient(server="broker.example.com", resolver=aiodns.getaddrinfo)
```

With `ssl=True` the certificate and SNI are still checked against the name.
Without `resolver` nothing changes. On CPython it is not needed: asyncio
already resolves names without blocking the loop.

### Methods
- async connect(timeout_sec=10): Connect to the MQTT broker
- async disconnect(): Disconnect from the broker
- async publish(topic, message, qos=1, retain=False): Publish message
- async subscribe(topic, qos=0, wait=False, timeout=None): Subscribe to topic.
  With `wait=True` it returns True if the broker granted the subscription and
  False if it refused, the connection ended or the timeout passed
- async unsubscribe(topic, wait=False, timeout=None): Unsubscribe from topic
- reconnect_delay_set(min_delay=1, max_delay=10): Configure reconnection parameters
- get_last_error(): Get last error message

### Callbacks
- on_connect: Callback for successful connection
- on_disconnect: Callback for disconnection
- on_message: Callback for incoming messages

### License
This software is released into the public domain.
