"""Client adapters: the only client-specific code in the conformance suite.

An adapter exposes one small API over the client under test, so every scenario
runs unchanged against any client. Must stay MicroPython compatible.

Adapter API (all coroutines):
    connect(host, port, client_id, keepalive, clean_session, user, password, will) -> bool
    publish(topic, payload, qos, retain) -> bool
    subscribe(topic, qos) -> bool        True once the SUBACK arrived
    unsubscribe(topic) -> bool
    wait_messages(count, timeout_s) -> int   messages received so far
    drop()                               closes the socket, with no DISCONNECT
    is_connected() -> bool               not a coroutine
    reconnect() -> bool                  same session again after a lost link
    disconnect()
Received messages are appended to ``adapter.messages`` as (topic, payload).
Every call is timed into ``adapter.perf``.
"""

import asyncio

from .perf import ticks_diff, ticks_us

_POLL_S = 0.001


class AiomqttcAdapter:
    name = "aiomqttc"

    def __init__(self, perf, verbose=False):
        import aiomqttc

        self.perf = perf
        self.messages = []
        self.client = None
        self._arrived = asyncio.Event()
        self._mod = aiomqttc
        if not verbose:
            # The client logs every step with print(); that would dominate the
            # timings, mostly on a board's serial console.
            aiomqttc.log = _quiet
        self.version = getattr(aiomqttc, "__version__", "?")

    async def _on_message(self, _client, topic, payload, _retain):
        self.messages.append((topic, bytes(payload)))
        self._arrived.set()

    async def connect(
        self,
        host,
        port,
        client_id,
        keepalive=60,
        clean_session=True,
        user=None,
        password=None,
        will=None,
    ):
        will = will or {}
        self.client = self._mod.MQTTClient(
            client_id=client_id,
            server=host,
            port=port,
            user=user,
            password=password,
            keepalive=keepalive,
            clean_session=clean_session,
            will_topic=will.get("topic"),
            will_message=will.get("message"),
            will_qos=will.get("qos", 0),
            will_retain=will.get("retain", False),
        )
        self.client.on_message = self._on_message
        t0 = self.perf.start()
        ok = await self.client.connect()
        self.perf.stop("connect", t0)
        return bool(ok)

    async def publish(self, topic, payload, qos=0, retain=False):
        t0 = self.perf.start()
        ok = await self.client.publish(topic, payload, qos=qos, retain=retain)
        self.perf.stop("publish_qos%d" % qos, t0)
        return bool(ok)

    async def subscribe(self, topic, qos=0, timeout_s=5):
        t0 = self.perf.start()
        await self.client.subscribe(topic, qos)
        ok = False
        while ticks_diff(ticks_us(), t0) < timeout_s * 1000000:
            sub = self.client.subscriptions.get(topic)
            if isinstance(sub, dict) and sub.get("confirmed"):
                ok = True
                break
            if isinstance(sub, dict) and sub.get("refused"):
                break
            await asyncio.sleep(_POLL_S)
        self.perf.stop("subscribe", t0)
        return ok

    async def unsubscribe(self, topic):
        t0 = self.perf.start()
        await self.client.unsubscribe(topic)
        self.perf.stop("unsubscribe", t0)
        return True

    def is_connected(self):
        return bool(self.client and self.client.connected)

    async def reconnect(self):
        # Same client object: whatever session state the client keeps is there.
        t0 = self.perf.start()
        ok = await self.client.connect()
        self.perf.stop("reconnect", t0)
        return bool(ok)

    async def wait_messages(self, count, timeout_s=5):
        return await _wait_messages(self, count, timeout_s)

    async def drop(self):
        # The client's own path for a lost link: closes without a DISCONNECT.
        client, self.client = self.client, None
        await client.handle_disconnect()

    async def disconnect(self):
        if self.client is None:
            return
        client, self.client = self.client, None
        t0 = self.perf.start()
        await client.disconnect()
        self.perf.stop("disconnect", t0)


def _quiet(*_args, **_kwargs):
    pass


async def _wait_messages(adapter, count, timeout_s):
    """Waits on the adapter's ``_arrived`` event: polling would put a floor
    of one poll period under every round trip measured."""
    t0 = ticks_us()
    while len(adapter.messages) < count:
        left = timeout_s - ticks_diff(ticks_us(), t0) / 1000000
        if left <= 0:
            break
        adapter._arrived.clear()
        try:
            await asyncio.wait_for(adapter._arrived.wait(), left)
        except asyncio.TimeoutError:
            break
    return len(adapter.messages)


class PahoAdapter:
    """Eclipse Paho, the reference client (CPython only, ``pip install paho-mqtt``).

    Running it through the same scenarios checks the scripted broker itself and
    gives a baseline for the performance numbers. Paho does its I/O in its own
    thread; the adapter waits for its callbacks by polling.
    """

    name = "paho-mqtt"

    def __init__(self, perf, verbose=False):
        import paho.mqtt.client as paho
        from paho.mqtt import __version__ as paho_version

        self.perf = perf
        self.messages = []
        self.client = None
        self._paho = paho
        self.version = paho_version
        self._connected = False
        self._connack = None  # None until the broker answers the CONNECT
        self._acked = set()
        self._refused = set()
        self._arrived = asyncio.Event()
        self._loop = None

    async def _until(self, done, timeout_s):
        t0 = ticks_us()
        while not done():
            if ticks_diff(ticks_us(), t0) > timeout_s * 1000000:
                return False
            await asyncio.sleep(_POLL_S)
        return True

    def _on_connect(self, _client, _userdata, _flags, reason_code, _properties):
        self._connected = not reason_code.is_failure
        self._connack = self._connected

    def _on_disconnect(self, _client, _userdata, _flags, _reason_code, _properties):
        self._connected = False

    def _on_message(self, _client, _userdata, msg):
        self.messages.append((msg.topic, bytes(msg.payload)))
        self._loop.call_soon_threadsafe(self._arrived.set)  # Paho's thread

    def _on_ack(self, _client, _userdata, mid, _reason_codes, _properties):
        self._acked.add(mid)

    def _on_subscribe(self, _client, _userdata, mid, reason_codes, _properties):
        if any(rc.is_failure for rc in reason_codes):
            self._refused.add(mid)
        self._acked.add(mid)

    async def connect(
        self,
        host,
        port,
        client_id,
        keepalive=60,
        clean_session=True,
        user=None,
        password=None,
        will=None,
    ):
        paho = self._paho
        self._loop = asyncio.get_running_loop()
        self._connack = None
        self._connected = False
        c = paho.Client(
            paho.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            clean_session=clean_session,
            protocol=paho.MQTTv311,
        )
        if user:
            c.username_pw_set(user, password)
        if will:
            c.will_set(
                will["topic"],
                will["message"],
                will.get("qos", 0),
                will.get("retain", False),
            )
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        c.on_subscribe = self._on_subscribe
        c.on_unsubscribe = self._on_ack
        self.client = c
        t0 = self.perf.start()
        c.connect(host, port, keepalive)
        c.loop_start()
        await self._until(lambda: self._connack is not None, 10)
        self.perf.stop("connect", t0)
        if not self._connected:
            # Paho would keep retrying on its own; a refusal ends it here.
            self.client = None
            c.disconnect()
            c.loop_stop()
        return self._connected

    def is_connected(self):
        return self._connected

    async def reconnect(self):
        # Paho reconnects by itself, keeping the session; wait for it.
        t0 = self.perf.start()
        ok = await self._until(lambda: self._connected, 15)
        self.perf.stop("reconnect", t0)
        return ok

    async def publish(self, topic, payload, qos=0, retain=False):
        t0 = self.perf.start()
        info = self.client.publish(topic, payload, qos, retain)
        ok = info.rc == 0
        if ok and qos:
            # Block on Paho's own event in a worker thread: polling here would
            # put a floor of one poll period under every measurement.
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, info.wait_for_publish, 5)
            ok = info.is_published()
        self.perf.stop("publish_qos%d" % qos, t0)
        return ok

    async def subscribe(self, topic, qos=0, timeout_s=5):
        t0 = self.perf.start()
        _rc, mid = self.client.subscribe(topic, qos)
        ok = await self._until(lambda: mid in self._acked, timeout_s)
        self.perf.stop("subscribe", t0)
        return ok and mid not in self._refused

    async def unsubscribe(self, topic):
        t0 = self.perf.start()
        _rc, mid = self.client.unsubscribe(topic)
        ok = await self._until(lambda: mid in self._acked, 5)
        self.perf.stop("unsubscribe", t0)
        return ok

    async def wait_messages(self, count, timeout_s=5):
        return await _wait_messages(self, count, timeout_s)

    async def drop(self):
        client, self.client = self.client, None
        client.loop_stop()
        client.socket().close()
        self._connected = False

    async def disconnect(self):
        if self.client is None:
            return
        client, self.client = self.client, None
        t0 = self.perf.start()
        client.disconnect()
        client.loop_stop()
        self.perf.stop("disconnect", t0)


def _b(s):
    return s.encode() if isinstance(s, str) else s


class UmqttSimpleAdapter:
    """``umqtt.simple`` from micropython-lib (MicroPython only).

    The client is synchronous: every call blocks until it is done, a QoS 1
    publish until its PUBACK. It leaves to the application what the adapter
    therefore does, and nothing more:
      - polling for incoming packets (``check_msg()``), from a task;
      - sending PINGREQ, here every half Keep Alive;
      - noticing a lost link, which shows as an OSError out of some call;
      - reconnecting, by calling ``connect()`` again.
    Strings are handed over as UTF-8 bytes: the client writes ``len(s)`` as
    the length of a string, which is wrong for a non-ASCII ``str``.
    """

    name = "umqtt.simple"
    version = "?"  # micropython-lib packages carry no version at run time
    _PUMP_S = 0.002

    def __init__(self, perf, verbose=False):
        self.perf = perf
        self.messages = []
        self.client = None
        self._connected = False
        self._dropped = False  # a lost link the scenario has not seen yet
        self._clean = True
        self._keepalive = 0
        self._task = None

    def _new_client(self, *args):
        from umqtt.simple import MQTTClient

        return MQTTClient(*args)

    def _on_message(self, topic, msg):
        try:
            topic = topic.decode()
        except Exception:
            pass  # not UTF-8: kept as bytes, it was delivered all the same
        self.messages.append((topic, bytes(msg)))

    def _lost(self):
        self._connected = False
        self._dropped = True

    def _call(self, fn, *args):
        """Runs a client call; False when it raised (OSError: link lost)."""
        try:
            fn(*args)
            return True
        except OSError:
            self._lost()
        except Exception:
            # MQTTException (refused) or an assert on what the broker sent.
            pass
        return False

    def _poll(self):
        if not self._connected:
            return
        try:
            while self.client.check_msg() is not None:
                pass
        except Exception:
            self._lost()

    async def _pump(self):
        last_ping = ticks_us()
        while True:
            await asyncio.sleep(self._PUMP_S)
            self._poll()
            if self._keepalive and self._connected:
                if ticks_diff(ticks_us(), last_ping) >= self._keepalive * 500000:
                    last_ping = ticks_us()
                    self._call(self.client.ping)

    def _stop_pump(self):
        if self._task:
            self._task.cancel()
            self._task = None

    async def connect(
        self,
        host,
        port,
        client_id,
        keepalive=60,
        clean_session=True,
        user=None,
        password=None,
        will=None,
    ):
        self._stop_pump()
        c = self._new_client(
            _b(client_id),
            host,
            port,
            _b(user) if user else None,
            _b(password or "") if user else None,
            keepalive,
        )
        c.set_callback(self._on_message)
        if will:
            c.set_last_will(
                _b(will["topic"]),
                will["message"],
                will.get("retain", False),
                will.get("qos", 0),
            )
        self.client = c
        self._clean = clean_session
        self._keepalive = keepalive
        self._dropped = False
        t0 = self.perf.start()
        self._connected = self._call(c.connect, clean_session)
        self.perf.stop("connect", t0)
        self._dropped = False
        if self._connected:
            self._task = asyncio.create_task(self._pump())
        return self._connected

    def is_connected(self):
        return self._connected and not self._dropped

    async def reconnect(self):
        t0 = self.perf.start()
        self._connected = self._call(self.client.connect, self._clean)
        self._dropped = not self._connected
        self.perf.stop("reconnect", t0)
        return self._connected

    async def publish(self, topic, payload, qos=0, retain=False):
        t0 = self.perf.start()
        ok = self._call(self.client.publish, _b(topic), _b(payload), retain, qos)
        self.perf.stop("publish_qos%d" % qos, t0)
        return ok

    async def subscribe(self, topic, qos=0, timeout_s=5):
        t0 = self.perf.start()
        ok = self._call(self.client.subscribe, _b(topic), qos)
        self.perf.stop("subscribe", t0)
        return ok

    async def unsubscribe(self, topic):
        t0 = self.perf.start()
        ok = self._call(self.client.unsubscribe, _b(topic))
        self.perf.stop("unsubscribe", t0)
        return ok

    async def wait_messages(self, count, timeout_s=5):
        # Polls without pause, as an application blocked in wait_msg() would
        # be served: the pump's period must not show in the round trips.
        t0 = ticks_us()
        while len(self.messages) < count:
            if ticks_diff(ticks_us(), t0) > timeout_s * 1000000:
                break
            self._poll()
            await asyncio.sleep(0)
        return len(self.messages)

    async def drop(self):
        self._stop_pump()
        client, self.client = self.client, None
        self._connected = False
        client.sock.close()

    async def disconnect(self):
        self._stop_pump()
        if self.client is None:
            return
        client, self.client = self.client, None
        was, self._connected = self._connected, False
        t0 = self.perf.start()
        try:
            if was:
                client.disconnect()
            elif client.sock:
                client.sock.close()
        except Exception:
            pass
        self.perf.stop("disconnect", t0)


class UmqttRobustAdapter(UmqttSimpleAdapter):
    """``umqtt.robust``: ``umqtt.simple`` that reconnects by itself, with
    CleanSession 0, inside whichever call met the error, and then repeats
    the call. The adapter only watches that happen."""

    name = "umqtt.robust"

    def _new_client(self, *args):
        from umqtt.robust import MQTTClient

        adapter = self

        class Watched(MQTTClient):
            def log(self, in_reconnect, e):
                adapter._lost()

            def connect(self, clean_session=True, timeout=None):
                r = super().connect(clean_session, timeout)
                adapter._connected = True
                return r

        return Watched(*args)

    async def reconnect(self):
        # Already done by the client, unless nothing has touched the socket
        # since the link went: any call makes it notice and reconnect.
        t0 = self.perf.start()
        if not self._connected:
            self._connected = self._call(self.client.reconnect)
        self._dropped = not self._connected
        self.perf.stop("reconnect", t0)
        return self._connected


ADAPTERS = {
    "aiomqttc": AiomqttcAdapter,
    "paho": PahoAdapter,
    "umqtt.simple": UmqttSimpleAdapter,
    "umqtt.robust": UmqttRobustAdapter,
}
