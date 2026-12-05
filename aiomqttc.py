import asyncio
import binascii
import random
import struct
import sys

try:
    from rich.console import Console
except ImportError:

    class Console:
        def print_exception(self, show_locals: bool = False):
            log("Console not available")


console = Console()

__version__ = "1.2.0"

# MicroPython has no TimeoutError or ConnectionError built in. Without these
# names, ``except TimeoutError:`` raises NameError as soon as any exception
# reaches it, and ``raise ConnectionError(...)`` raises NameError instead.
try:
    TimeoutError
except NameError:
    TimeoutError = asyncio.TimeoutError
try:
    ConnectionError
except NameError:
    ConnectionError = OSError

# Determine if running on MicroPython
_IS_MICROPYTHON = sys.implementation.name == "micropython"
_IS_ESP32 = sys.platform == "esp32" if _IS_MICROPYTHON else False

# Import platform-specific modules conditionally
if _IS_MICROPYTHON:
    try:
        from machine import RTC as hal_rtc
        from micropython import const
    except ImportError:
        # Fallback for platforms that don't support const
        def const(x):
            return x

        def hal_rtc():
            return None

    from time import gmtime, ticks_add, ticks_diff, ticks_ms


else:
    from time import gmtime, monotonic

    def const(x):
        return x

    # Define platform-independent ticks functions
    def ticks_ms():
        return int(monotonic() * 1000)

    def ticks_diff(ticks1, ticks2):
        return ticks1 - ticks2

    def ticks_add(ticks1, ticks2):
        return ticks1 + ticks2

    def hal_rtc():
        return None


class RTC:
    """
    A real-time clock (RTC) interface.

    This class provides a basic abstraction for accessing the system's RTC.
    It is designed to work on both MicroPython and CPython platforms.
    """

    def __init__(self):
        """Initializes the RTC interface."""
        pass

    def init(self, date_parts: tuple):
        """Initializes the RTC with the given date and time.

        This method is primarily for MicroPython devices.

        Args:
            date_parts: A tuple containing the date and time components
                        (year, month, day, weekday, hour, minute, second, microsecond).
        """
        if _IS_MICROPYTHON:
            rtc = hal_rtc()
            rtc.init(date_parts)

    def datetime(self) -> tuple:
        """Gets the current date and time from the RTC.

        Returns:
            A tuple representing the current date and time:
            (year, month, day, weekday, hour, minute, second, microsecond).
            The weekday is 0-6 for Monday-Sunday.
            Microseconds will be 0 on platforms that don't support it.
        """
        if _IS_MICROPYTHON:
            rtc = hal_rtc()
            if rtc is not None:
                return rtc.datetime()
        # No RTC (CPython, or a MicroPython port without one): the system clock.
        # Fields by position: MicroPython's gmtime() gives a plain tuple.
        utc = gmtime()
        return (utc[0], utc[1], utc[2], utc[6], utc[3], utc[4], utc[5], 0)


class Datetime:
    def __init__(
        self,
        year: int = 0,
        month: int = 0,
        day: int = 0,
        hour: int = 0,
        minute: int = 0,
        second: int = 0,
        weekday: int = 0,
        usec: int = 0,
    ):
        self.year: int = year
        self.month: int = month
        self.day: int = day
        self.hour: int = hour
        self.minute: int = minute
        self.second: int = second
        self.weekday: int = weekday
        self.usec: int = usec

    def utc_now(self):
        rtc = RTC()
        (
            self.year,
            self.month,
            self.day,
            self.weekday,
            self.hour,
            self.minute,
            self.second,
            self.usec,
        ) = rtc.datetime()
        return self

    def __str__(self) -> str:
        """Returns a string representation of the Datetime object.

        Format: YYYY-MM-DD HH:MM:SS

        Returns:
            The formatted date and time string.
        """
        return f"{self.year:04d}-{self.month:02d}-{self.day:02d} {self.hour:02d}:{self.minute:02d}:{self.second:02d}"


def log(msg: str = ""):
    dt = Datetime()
    utc = str(dt.utc_now())
    ms = int(ticks_ms() % 1000)
    s = f"{utc}.{ms:03d} {msg}"
    print(s)


def _say(owner, msg, level=0):
    """Hands a line to the owner's logger, if its verbosity asks for it.

    Level 0 is for errors and disconnections and always goes out; 1 is for
    routine events (connected, subscribed, loops starting and stopping) and
    2 for per-message lines. Without a logger the line goes to log().
    """
    if level > owner.verbose:
        return
    (getattr(owner, "logger", None) or log)(msg)


def memory_dump(data, offset=0, length=None, header: str = ""):
    if header:
        log(header)
    if length is None:
        length = len(data) - offset
    for i in range(offset, offset + length, 16):
        line = " ".join(f"{c:02x}" for c in data[i : i + 16])
        log(f"{i:04d}: {line}")


def dump_array(data, header=None, length=16, logger=None):
    if data is None:
        return
    try:
        _dump_array_aux(data, header, length, logger or log)
    except Exception as e:
        len_data = len(data) if data else 0
        (logger or log)(f"ERROR - dump_array - {data} ({len_data} bytes) - {e}")


def _dump_array_aux(data, header, length, logger):
    if not data:
        return
    s = f"{header} ({len(data)} bytes)" if header is not None else ""
    print_table = "".join(
        (len(repr(chr(x))) == 3) and chr(x) or "." for x in range(256)
    )
    lines = []
    digits = 4 if isinstance(data, str) else 2
    for c in range(0, len(data), length):
        chars = data[c : c + length]
        hex_string = " ".join("%0*x" % (digits, x) for x in chars)
        printable = "".join(f"{(x <= 127 and print_table[x]) or '.'}" for x in chars)
        lines.append("%04d  %-*s  %s\n" % (c, length * 3, hex_string, printable))
    logger(f"{s}\n{''.join(lines)}")


def generate_client_id():
    rnd = random.getrandbits(32)
    return f"esp32_{binascii.hexlify(rnd.to_bytes(4, 'big')).decode()}"


def _writable(sock):
    """MicroPython only: waits until the socket can be written to."""
    yield asyncio.core._io_queue.queue_write(sock)


class StreamConnection:
    """
    Manages an asynchronous network stream connection.

    This class provides methods for opening, reading from, writing to,
    and closing a network connection, with support for both MicroPython
    and CPython's asyncio.

    Attributes:
        reader (asyncio.StreamReader): The stream reader.
        writer (asyncio.StreamWriter): The stream writer.
        platform (int): Indicates if running on MicroPython (MP) or CPython.
        _eof (bool): True if the end of the stream has been reached.
        _buffer (bytearray): Internal buffer for reading data.
        _debug (bool): If True, enables debug logging.
        _host (str): The host address for the connection.
        _port (int): The port number for the connection.
        _ssl (bool): True if SSL/TLS should be used.
        _timeout (Optional[float]): Connection and operation timeout in seconds.
        _read_lock (asyncio.Lock): Lock to synchronize read operations.
    """

    MP = 1
    CPYTHON = 2

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        is_micropython: bool,
        debug: bool = False,
    ):
        """
        Initializes the StreamConnection.

        Args:
            reader: The asyncio StreamReader.
            writer: The asyncio StreamWriter.
            is_micropython: True if running on MicroPython, False otherwise.
            debug: If True, enables debug logging.
        """
        self.reader = reader
        self.writer = writer
        self.platform = self.MP if is_micropython else self.CPYTHON
        self._eof = False
        self._buffer = bytearray()
        self._pos = 0  # read index into _buffer: what is before it was consumed
        self._debug = debug
        self._host = None
        self._port = None
        self._ssl = False
        self._timeout = None
        self._resolver = None
        self._local_addr = None
        self._logger = None  # callable(message); log() when None
        self._read_lock = asyncio.Lock()
        # One packet at a time. MicroPython's Stream keeps what the socket did
        # not take in a buffer shared by every writer; two tasks draining it
        # at once send those bytes twice.
        self._write_lock = asyncio.Lock()

    @classmethod
    async def open(
        cls,
        host: str,
        port: int,
        ssl: bool = False,
        timeout: float = None,
        is_micropython: bool = False,
        debug: bool = False,
        resolver=None,
        logger=None,
        local_addr=None,
    ) -> "StreamConnection":
        """
        Opens a new stream connection.

        Args:
            host: The host address to connect to.
            port: The port number to connect to.
            ssl: If True, use SSL/TLS for the connection.
            timeout: Optional timeout in seconds for the connection attempt.
            is_micropython: True if running on MicroPython.
            debug: If True, enables debug logging.
            resolver: Optional coroutine function ``resolver(host, port)`` that
                turns the host name into an address. See ``MQTTClient``.

        Returns:
            An instance of StreamConnection.

        Raises:
            ValueError: If the connection fails.
        """
        self = cls(None, None, is_micropython, debug)
        self._logger = logger
        self._host = host
        self._port = port
        self._ssl = ssl
        self._timeout = timeout
        self._resolver = resolver
        self._local_addr = local_addr
        await self._connect()
        return self

    def _log(self, msg, level=0):
        (self._logger or log)(msg)

    async def _resolve(self):
        """Asks the resolver for the address of the host. Returns a string."""
        found = await self._resolver(self._host, self._port)
        if isinstance(found, str):
            return found
        # The shape of getaddrinfo: [(family, type, proto, canonname, sockaddr)]
        address = found[0][-1][0]
        if not isinstance(address, str):
            raise ValueError("resolver gave an address that is not text")
        return address

    async def _open(self):
        """Resolves the host if a resolver was given, then connects."""
        if self._local_addr:
            return await self._open_from(self._local_addr)
        if self._resolver is None:
            return await asyncio.open_connection(self._host, self._port, ssl=self._ssl)
        address = await self._resolve()
        if self._ssl:
            # The certificate and SNI belong to the name, not to the address.
            return await asyncio.open_connection(
                address, self._port, ssl=self._ssl, server_hostname=self._host
            )
        return await asyncio.open_connection(address, self._port)

    async def _open_from(self, local_addr):
        """Connects from a chosen local address (bind before connect)."""
        address = await self._resolve() if self._resolver else self._host
        name = self._host if self._ssl else None
        if not self.platform == self.MP:
            return await asyncio.open_connection(
                address,
                self._port,
                ssl=self._ssl or None,
                server_hostname=name,
                local_addr=(local_addr, 0),
            )
        # MicroPython's open_connection cannot bind. This is what it does,
        # with the bind added.
        import socket
        from errno import EINPROGRESS

        ai = socket.getaddrinfo(address, self._port, 0, socket.SOCK_STREAM)[0]
        s = socket.socket(ai[0], ai[1], ai[2])
        try:
            s.bind(socket.getaddrinfo(local_addr, 0)[0][-1])
            s.setblocking(False)
            try:
                s.connect(ai[-1])
            except OSError as er:
                if er.errno != EINPROGRESS:
                    raise
            if self._ssl:
                context = self._ssl
                if context is True:
                    import ssl

                    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                s = context.wrap_socket(
                    s, server_hostname=name, do_handshake_on_connect=False
                )
                s.setblocking(False)
            stream = asyncio.StreamReader(s)
            await _writable(s)
        except BaseException:
            s.close()
            raise
        return stream, stream

    async def _connect(self):
        """Establishes the network connection."""
        try:
            if self._timeout:
                reader, writer = await asyncio.wait_for(
                    self._open(), timeout=self._timeout
                )
            else:
                reader, writer = await self._open()
            self.reader = reader
            self.writer = writer
            self._eof = False
        except Exception as e:
            raise ValueError(f"StreamConnection:_connect. Failed to connect: {e}")

    async def reconnect(self, delay: float = 1):
        """
        Closes the current connection and attempts to reconnect.

        Args:
            delay: Time in seconds to wait before attempting to reconnect.
        """
        await self.close()
        if self._debug:
            self._log(f"Reconnecting in {delay}s...")
        await asyncio.sleep(delay)
        await self._connect()

    async def write(self, data: bytes, timeout: float = None, retries: int = 0):
        """
        Writes data to the stream.

        Args:
            data: The bytes to write.
            timeout: Optional timeout in seconds for the write operation.
            retries: Number of times to retry writing if it fails.

        Raises:
            ValueError: If the write operation fails after all retries.
        """
        attempt = 0
        async with self._write_lock:
            while True:
                try:
                    if self._debug:
                        self._log(f"Writing {len(data)} bytes")
                    if self.platform == self.MP:
                        await self.writer.awrite(data)  # type: ignore[attr-defined]
                    else:
                        self.writer.write(data)
                        await asyncio.wait_for(
                            self.writer.drain(), timeout or self._timeout
                        )
                    return
                except Exception as e:
                    if attempt >= retries:
                        raise ValueError(
                            f"Write failed after {attempt + 1} attempts: {e}"
                        )
                    attempt += 1
                    if self._debug:
                        self._log(f"Write failed, retrying ({attempt}/{retries})...")
                    await self.reconnect()

    async def read(self, n: int = -1) -> bytes:
        """
        Reads up to n bytes from the stream.

        If n is -1, reads until EOF.

        Args:
            n: The maximum number of bytes to read.

        Returns:
            The bytes read from the stream. Returns b"" if EOF is reached.
        """
        async with self._read_lock:
            if self._eof:
                return b""
            data = await self.reader.read(n)
            if data == b"":
                self._eof = True
            return data

    async def readline(self):
        if self._eof:
            return b""
        line = await self.reader.readline()
        if line == b"":
            self._eof = True
        return line

    async def read_until(self, delimiter: bytes, max_bytes=1024):
        """Read until delimiter or max_bytes is reached."""
        self._compact()
        while delimiter not in self._buffer and len(self._buffer) < max_bytes:
            chunk = await self.read(64)
            if not chunk:
                break
            self._buffer.extend(chunk)

        idx = self._buffer.find(delimiter)
        if idx >= 0:
            result = self._buffer[: idx + len(delimiter)]
            self._buffer = self._buffer[idx + len(delimiter) :]
            return bytes(result)
        else:
            result = self._buffer[:]
            self._buffer.clear()
            return bytes(result)

    _CHUNK = 512  # bytes asked of the socket at a time, at least
    _MAX_PARTS = 32  # pieces of a large body kept before they are joined

    def at_eof(self) -> bool:
        return self._eof

    def _compact(self):
        """Drops the consumed part of the buffer."""
        if self._pos:
            self._buffer = self._buffer[self._pos :]
            self._pos = 0

    def _take(self, size: int) -> bytes:
        """Returns up to size buffered bytes and moves the read index on.

        One copy, of the bytes returned. The buffer itself is not sliced:
        the fixed header is read a byte at a time, and slicing would copy
        everything else that is waiting on each of those reads.
        """
        end = min(self._pos + size, len(self._buffer))
        out = bytes(memoryview(self._buffer)[self._pos : end])
        if end == len(self._buffer):
            self._buffer = bytearray()
            self._pos = 0
        else:
            self._pos = end
        return out

    async def buffered_read(self, size: int):
        """Reads size bytes; fewer only if the connection ended first."""
        have = len(self._buffer) - self._pos
        if have >= size:
            return self._take(size)
        if size <= self._CHUNK:
            while len(self._buffer) - self._pos < size:
                # Ask for more than is missing: whatever else has arrived
                # comes in the same read and waits in the buffer. Each read is
                # a round through the scheduler, and a packet would otherwise
                # take three.
                missing = size - (len(self._buffer) - self._pos)
                chunk = await self.read(max(missing, self._CHUNK))
                if not chunk:
                    break
                self._compact()
                self._buffer.extend(chunk)
            return self._take(size)
        # A large body does not go through the buffer: that would copy it in
        # and copy it out again. Take what is buffered, read the rest in
        # pieces of exactly what is missing, and join them once.
        parts = [self._take(have)] if have else []
        while have < size:
            chunk = await self.read(size - have)
            if not chunk:
                break
            parts.append(chunk)
            have += len(chunk)
            if len(parts) >= self._MAX_PARTS:
                # A socket that hands out crumbs: do not let the list grow
                # to thousands of tiny objects.
                parts = [b"".join(parts)]
        return parts[0] if len(parts) == 1 else b"".join(parts)

    async def close(self):
        if self._debug:
            self._log("Closing connection")
        if self.writer:
            try:
                if self.platform == self.MP:
                    await self.writer.aclose()  # type: ignore[attr-defined]
                else:
                    self.writer.close()
                    await self.writer.wait_closed()
            except Exception as e:
                # Closing a connection the network already tore down.
                if self._debug:
                    self._log(f"Error closing connection: {e}")

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()


class MqttStats:
    """
    Collects and manages statistics for MQTT client operations.

    Attributes:
        packets_sent (int): Total number of packets sent.
        packets_received (int): Total number of packets received.
        bytes_sent (int): Total number of bytes sent.
        bytes_received (int): Total number of bytes received.
        max_list_size (int): Maximum size for lists storing RTT and package sizes.
        pub_ok_count (int): Number of successful publish operations (QoS > 0).
        pub_fail_count (int): Number of failed publish operations (QoS > 0).
        pub_rtt_ms_list (list[int]): List of round-trip times for publish operations.
        pub_package_size_list (list[int]): List of published package sizes.
        sub_package_size_list (list[int]): List of subscribed (received) package sizes.
        ping_rtt_ms_list (list[int]): List of round-trip times for PINGREQ/PINGRESP.
        connections_sent (int): Number of connection attempts.
        connections_failed (int): Number of failed connection attempts.
        ping_sent_count (int): Number of PINGREQ packets sent.
        ping_received_count (int): Number of PINGRESP packets received.
    """

    def __init__(self):
        """Initializes MqttStats with default values."""
        self.packets_sent = 0
        self.packets_received = 0
        self.bytes_sent = 0
        self.bytes_received = 0
        self.max_list_size = 10
        self.pub_ok_count = 0
        self.pub_fail_count = 0
        self.pub_rtt_ms_list = []
        self.pub_package_size_list = []
        self.sub_package_size_list = []
        self.ping_rtt_ms_list = []
        self.connections_sent = 0
        self.connections_failed = 0
        self.ping_sent_count = 0
        self.ping_received_count = 0
        self.ping_rtt_ms_list = []

    def publish(self, status: bool, rtt_ms: int, packet_size: int):
        """
        Records statistics for a publish operation.

        Args:
            status: True if the publish was successful (e.g., PUBACK received),
                    False otherwise.
            rtt_ms: Round-trip time in milliseconds for the publish operation.
            packet_size: Size of the published packet in bytes.
        """
        self.packets_sent += 1
        if status:
            self.pub_ok_count += 1
        else:
            self.pub_fail_count += 1
        if len(self.pub_rtt_ms_list) >= self.max_list_size:
            self.pub_rtt_ms_list.pop(0)
        self.pub_rtt_ms_list.append(rtt_ms)
        self.bytes_sent += packet_size
        if len(self.pub_package_size_list) >= self.max_list_size:
            self.pub_package_size_list.pop(0)
        self.pub_package_size_list.append(packet_size)

    def receive(self, packet_size: int):
        """
        Records statistics for a received packet.

        Args:
            packet_size: Size of the received packet in bytes.
        """
        self.packets_received += 1
        self.bytes_received += packet_size
        if len(self.sub_package_size_list) >= self.max_list_size:
            self.sub_package_size_list.pop(0)
        self.sub_package_size_list.append(packet_size)

    def connect(self):
        """Increments the count of connection attempts."""
        self.connections_sent += 1

    def connect_fail(self):
        """Increments the count of failed connection attempts."""
        self.connections_failed += 1

    def ping_sent(self):
        """Increments the count of PINGREQ packets sent."""
        self.ping_sent_count += 1

    def ping_received(self, rtt_ms: int):
        """
        Records statistics for a received PINGRESP.

        Args:
            rtt_ms: Round-trip time in milliseconds for the PINGREQ/PINGRESP.
        """
        self.ping_received_count += 1
        if len(self.ping_rtt_ms_list) >= self.max_list_size:
            self.ping_rtt_ms_list.pop(0)
        self.ping_rtt_ms_list.append(rtt_ms)

    def reset(self):
        """Resets all statistics to their initial values."""
        self.packets_sent = 0
        self.packets_received = 0
        self.bytes_sent = 0
        self.bytes_received = 0
        self.pub_ok_count = 0
        self.pub_fail_count = 0
        self.pub_rtt_ms_list.clear()
        self.pub_package_size_list.clear()
        self.sub_package_size_list.clear()
        self.ping_rtt_ms_list.clear()
        self.connections_sent = 0
        self.connections_failed = 0
        self.ping_sent_count = 0
        self.ping_received_count = 0

    def get_stats(self) -> dict:
        """
        Calculates and returns a dictionary of aggregated statistics.

        Returns:
            A dictionary containing various statistics such as average RTT,
            packet counts, and byte counts.
        """
        pub_rtt_ms = (
            sum(self.pub_rtt_ms_list) / len(self.pub_rtt_ms_list)
            if self.pub_rtt_ms_list
            else 0
        )
        pub_package_size = (
            sum(self.pub_package_size_list) / len(self.pub_package_size_list)
            if self.pub_package_size_list
            else 0
        )
        sub_package_size = (
            sum(self.sub_package_size_list) / len(self.sub_package_size_list)
            if self.sub_package_size_list
            else 0
        )
        ping_rtt_ms = (
            sum(self.ping_rtt_ms_list) / len(self.ping_rtt_ms_list)
            if self.ping_rtt_ms_list
            else 0
        )
        return {
            "packets_sent": self.packets_sent,
            "packets_received": self.packets_received,
            "bytes_sent": self.bytes_sent,
            "bytes_received": self.bytes_received,
            "pub_ok_count": self.pub_ok_count,
            "pub_fail_count": self.pub_fail_count,
            "pub_rtt_ms": int(pub_rtt_ms),
            "pub_package_avg_size": int(pub_package_size),
            "sub_package_avg_size": int(sub_package_size),
            "connections_sent": self.connections_sent,
            "connections_failed": self.connections_failed,
            "ping_sent_count": self.ping_sent_count,
            "ping_received_count": self.ping_received_count,
            "ping_rtt_ms": int(ping_rtt_ms),
        }


class ProtocolViolation(Exception):
    """The broker sent something MQTT 3.1.1 does not allow."""


def _valid_utf8_string(raw) -> bool:
    """True if ``raw`` may be an MQTT string: UTF-8 without U+0000 or surrogates.

    [MQTT-1.5.3-1] [MQTT-1.5.3-2]. Not every runtime rejects surrogates when
    decoding, so they are looked for here: they encode as ED A0..BF xx.
    """
    if b"\x00" in raw:
        return False
    i = raw.find(b"\xed")
    while i >= 0:
        if i + 1 < len(raw) and raw[i + 1] >= 0xA0:
            return False
        i = raw.find(b"\xed", i + 1)
    try:
        raw.decode()
    except Exception:  # UnicodeError; the exact class differs between runtimes
        return False
    return True


class MQTTProtocol:
    """
    Handles the MQTT protocol logic, including packet creation and parsing.

    This class is responsible for the low-level details of the MQTT protocol,
    such as constructing MQTT packets (CONNECT, PUBLISH, SUBSCRIBE, etc.)
    and parsing incoming packets from the broker.

    Attributes:
        client (MQTTClient): The MQTTClient instance this protocol handler serves.
        verbose (int): Verbosity level for logging.
        pid (int): Current packet identifier, incremented for each new packet.
        _last_error_code (Optional[int]): The last CONNACK error code received.
        timeout_sec (int): Default timeout for network operations in seconds.
        stream (Optional[StreamConnection]): The network stream connection to the broker.
        _pending_pubacks (dict[int, tuple]): Stores information about QoS 1 publish
                                            messages awaiting PUBACK.
        _ack_timeout_sec (int): Timeout in seconds for waiting for PUBACKs.
    """

    CONNECT = 0x10
    CONNACK = 0x20
    PUBLISH = 0x30
    PUBACK = 0x40
    PUBREC = 0x50
    PUBREL = 0x62
    PUBCOMP = 0x70
    SUBSCRIBE = 0x82
    SUBACK = 0x90
    UNSUBSCRIBE = 0xA2
    UNSUBACK = 0xB0
    PINGREQ = 0xC0
    PINGRESP = 0xD0
    DISCONNECT = 0xE0
    # Everything a broker may send besides PUBLISH, with its fixed flags.
    _FROM_BROKER = (
        CONNACK,
        PUBACK,
        PUBREC,
        PUBREL,
        PUBCOMP,
        SUBACK,
        UNSUBACK,
        PINGRESP,
    )

    CONNACK_CODES = {
        0: "Connection accepted",
        1: "Connection refused: unacceptable protocol version",
        2: "Connection refused: identifier rejected",
        3: "Connection refused: server unavailable",
        4: "Connection refused: bad username or password",
        5: "Connection refused: not authorized",
    }

    RECONNECTABLE_ERRORS = [3]

    def __init__(self, client):
        self.client = client
        self.verbose = client.verbose
        self.pid = 0
        self._last_error_code = None
        self.timeout_sec = 10
        self.stream: StreamConnection = None
        self._pending_pubacks = {}
        self._pending_order = []  # pids of _pending_pubacks, oldest first
        self._puback_events = {}  # pid -> Event set when its PUBACK arrives
        # pid -> [Event, result]: a subscribe() or unsubscribe() waiting for
        # its SUBACK or UNSUBACK. The result is True, False (refused) or None
        # (the connection closed first).
        self._ack_waiters = {}
        # self._retry_task = asyncio.create_task(self._retry_pubacks_loop()) # TODO: Re-evaluate retry task

    def _log(self, msg, level=0):
        _say(self.client, msg, level)

    # How long a QoS 1 publish waits for its PUBACK, in seconds. It lives on
    # the client (``ack_timeout``); this name is kept for code that set it
    # here before it was a parameter.
    @property
    def _ack_timeout_sec(self):
        return self.client.ack_timeout

    @_ack_timeout_sec.setter
    def _ack_timeout_sec(self, seconds):
        self.client.ack_timeout = seconds

    async def connect(
        self,
        server: str,
        port: int,
        client_id: str,
        user: str,
        password: str,
        keepalive: int,
        ssl: bool = False,
        ssl_params: dict = None,
        timeout_sec: int = 10,
        clean_session: bool = True,
        will_topic: str = None,
        will_message: str = None,
        will_qos: int = 0,
        will_retain: bool = False,
        resolver=None,
    ) -> dict:
        """
        Establishes a connection to the MQTT broker.

        Args:
            server: The MQTT broker hostname or IP address.
            port: The MQTT broker port.
            client_id: The client identifier.
            user: The username for authentication (optional).
            password: The password for authentication (optional).
            keepalive: The keep-alive interval in seconds.
            ssl: True to use SSL/TLS, False otherwise.
            ssl_params: SSL parameters (implementation-specific, optional).
            timeout_sec: Connection timeout in seconds.
            clean_session: If True, the broker discards previous session information.
            will_topic: The topic for the "last will and testament" message (optional).
            will_message: The payload for the "last will" message (optional).
            will_qos: The QoS level for the "last will" message.
            will_retain: If True, the "last will" message is retained.
            resolver: Optional coroutine function that resolves the host name.

        Returns:
            A dictionary with 'success': True and 'session_present': bool on success,
            False otherwise.

        Raises:
            Exception: If any error occurs during connection.
        """
        self.timeout_sec = timeout_sec
        try:
            # log(f"MQTTProtocol:connect. Connecting to {server}:{port}")
            self.stream = await StreamConnection.open(
                server,
                port,
                ssl=ssl,
                timeout=timeout_sec,
                is_micropython=_IS_MICROPYTHON,
                debug=self.client.verbose >= 2,
                resolver=resolver,
                logger=self._log,
                local_addr=self.client.local_addr,
            )

            packet = self._build_connect_packet(
                client_id,
                user,
                password,
                keepalive,
                clean_session,
                will_topic,
                will_message,
                will_qos,
                will_retain,
            )
            await self._send_packet(self.CONNECT, packet)

            resp = await asyncio.wait_for(self._read_packet(), timeout=5)
            if not resp or resp[0] != self.CONNACK:
                raise Exception(f"Expected CONNACK but received: {resp}")

            session_present = bool(resp[1][0] & 0x01)
            return_code = resp[1][1] if len(resp[1]) > 1 else 0
            self._last_error_code = return_code if return_code != 0 else None

            if return_code != 0:
                msg = self.CONNACK_CODES.get(
                    return_code, f"Unknown error: {return_code}"
                )
                self._log(f"CONNACK error: {msg} (code {return_code})")
                return False

            self._log(f"Connected (session_present={session_present})", 1)
            return {"success": True, "session_present": session_present}

        except Exception as e:
            # console.print_exception(show_locals=True)
            self._log(f"MQTTProtocol:connect. Connection error: {e}")
            if self.stream:
                await self.stream.close()
            raise

    async def disconnect(self):
        """Sends a DISCONNECT packet and closes the network stream."""
        if self.stream and self.stream.writer:  # Ensure stream is valid before use
            try:
                await self._send_packet(self.DISCONNECT, b"")
            except Exception as e:
                self._log(f"MQTTProtocol:disconnect error sending packet: {e}")
            finally:
                await self.stream.close()
        elif (
            self.stream
        ):  # Stream might exist but writer is None if connection failed early
            await self.stream.close()

    async def publish(
        self,
        topic: str,
        message: bytes,
        qos: int = 0,
        retain: bool = False,
        pid: int = 0,
    ) -> bool:
        """
        Constructs and sends a PUBLISH packet.

        Args:
            topic (str): The MQTT topic to publish to.
            message (bytes): The message payload.
            qos (int): Quality of Service level (0 or 1). Defaults to 0.
            retain (bool): Whether the message should be retained by the broker.
            pid (int, optional): Packet ID to use for the message. If None, a new ID is generated.

        Returns:
            bool: True if the message was acknowledged (for QoS 1) or sent (QoS 0),
                  False if the PUBACK was not received in time (QoS 1 only).
        """
        # Topic and packet identifier; the message goes separately, see
        # _send_packet.
        packet = bytearray(self._encode_string(topic))

        if qos > 0:
            pid = pid or self._get_packet_id()
            packet.extend(struct.pack("!H", pid))
            self._pending_pubacks[pid] = (
                ticks_ms(),
                topic,
                message,
                qos,
                retain,
                False,  # not duplicate on first send
            )
            self._pending_order.append(pid)
        else:
            pid = 0

        flags = qos << 1
        if retain:
            flags |= 1

        if qos != 1:
            await self._send_packet(self.PUBLISH | flags, packet, message)
            return True

        # The receive loop sets the event when the PUBACK arrives, so the
        # caller resumes at once instead of on the next poll.
        acked = asyncio.Event()
        self._puback_events[pid] = acked
        try:
            await self._send_packet(self.PUBLISH | flags, packet, message)
            await asyncio.wait_for(acked.wait(), self._ack_timeout_sec)
            if pid in self._pending_pubacks:
                # Woken by close(): the connection went away, not a PUBACK.
                self._log(f"Connection lost waiting for PUBACK for PID {pid}")
                self._unacknowledged(pid)
                return False
            return True
        except asyncio.TimeoutError:
            self._log(f"Timeout waiting for PUBACK for PID {pid}")
            self._unacknowledged(pid)
            return False
        finally:
            self._puback_events.pop(pid, None)

    def _forget(self, pid):
        """Drops a QoS 1 message from the ones waiting for a PUBACK."""
        if self._pending_pubacks.pop(pid, None) is not None:
            self._pending_order.remove(pid)

    def _unacknowledged(self, pid):
        """A QoS 1 publish gave up waiting for its PUBACK.

        With a persistent session (clean_session=False) the message stays, to
        be sent again when the client reconnects [MQTT-4.4.0-1]. Only the
        newest ``client.max_pending`` are kept, so a broker that never answers
        cannot exhaust the memory of a small device. With a clean session
        there is nothing to resume, and the message is dropped.
        """
        if self.client.clean_session:
            self._forget(pid)
            return
        while len(self._pending_order) > self.client.max_pending:
            oldest = self._pending_order[0]
            self._log(f"Too many unacknowledged messages, dropping PID {oldest}")
            self._forget(oldest)

    async def resume_session(self):
        """Called after each successful CONNECT, before anything else is sent.

        A clean session starts empty [MQTT-3.1.2-6]. A persistent one sends
        again, with DUP set and their original packet identifiers, the QoS 1
        messages that were never acknowledged, in the order they were first
        sent [MQTT-4.4.0-1] [MQTT-4.6.0-1].
        """
        if self.client.clean_session:
            self._pending_pubacks.clear()
            self._pending_order[:] = []
            return
        for pid in list(self._pending_order):
            ts, topic, message, qos, retain, _dup = self._pending_pubacks[pid]
            self._log(f"Sending again QoS 1 message PID {pid}", 1)
            await self._resend_qos1(pid, topic, message, qos, retain, dup=True)
            self._pending_pubacks[pid] = (ts, topic, message, qos, retain, True)

    async def subscribe(
        self, topic: str, qos: int = 0, timeout_sec: int = 5
    ) -> int | None:
        """
        Constructs and sends a SUBSCRIBE packet, then waits for SUBACK.

        Args:
            topic: The topic filter to subscribe to.
            qos: The requested Quality of Service level for the subscription.
            timeout_sec: Time in seconds to wait for the SUBACK packet.

        Returns:
            The packet identifier (PID) of the SUBSCRIBE message if successful
            and acknowledged by the broker with a matching QoS, otherwise None.
            Returns None on timeout or if subscription is rejected or QoS mismatch.
        """
        packet = bytearray()
        pid = self._get_packet_id()
        packet.extend(struct.pack("!H", pid))
        packet.extend(self._encode_string(topic))
        packet.append(qos)

        await self._send_packet(self.SUBSCRIBE | 0x02, packet)

        try:
            resp = await asyncio.wait_for(self._read_packet(), timeout=timeout_sec)
        except asyncio.TimeoutError:  # Use asyncio.TimeoutError for CPython
            self._log("SUBACK timeout")
            return None
        except TimeoutError:  # MicroPython specific timeout
            self._log("SUBACK timeout (micropython)")
            return None

        if not resp:
            self._log("No response received after SUBSCRIBE")
            return None

        packet_type, payload = resp

        if packet_type != self.SUBACK:
            self._log(f"Expected SUBACK (0x90) but received {hex(packet_type)}")
            return None

        if len(payload) < 3:  # PID (2 bytes) + QoS (1 byte)
            self._log(f"Invalid SUBACK packet length: {len(payload)}")
            return None

        received_pid = (payload[0] << 8) | payload[1]
        granted_qos = payload[2]

        if received_pid != pid:
            self._log(f"SUBACK PID mismatch: expected {pid}, got {received_pid}")
            return None

        # 0x80 indicates failure, see MQTT v3.1.1 spec 3.9.3
        if granted_qos & 0x80 or granted_qos != qos:
            self._log(
                f"Subscription failed or QoS mismatch: requested {qos}, granted {granted_qos}"
            )
            return None

        self._log(f"Subscribed to {topic} with QoS {granted_qos}", 1)
        return pid

    async def unsubscribe(self, topic: str, timeout_sec: int = 5) -> int | None:
        """
        Constructs and sends an UNSUBSCRIBE packet, then waits for UNSUBACK.

        Args:
            topic: The topic filter to unsubscribe from.
            timeout_sec: Time in seconds to wait for the UNSUBACK packet.

        Returns:
            The packet identifier (PID) of the UNSUBSCRIBE message if acknowledged,
            otherwise None (e.g., on timeout or unexpected response).
        """
        pid = self._get_packet_id()
        packet = struct.pack("!H", pid) + self._encode_string(topic)
        await self._send_packet(self.UNSUBSCRIBE | 0x02, packet)

        try:
            resp = await asyncio.wait_for(self._read_packet(), timeout=timeout_sec)
        except asyncio.TimeoutError:
            self._log(f"UNSUBACK timeout for topic {topic}")
            return None
        except TimeoutError:  # MicroPython specific timeout
            self._log(f"UNSUBACK timeout for topic {topic} (micropython)")
            return None

        if resp and resp[0] == self.UNSUBACK:
            # Check PID match
            received_pid = (
                struct.unpack("!H", resp[1][:2])[0] if len(resp[1]) >= 2 else None
            )
            if received_pid == pid:
                self._log(f"Unsubscribed from {topic}", 1)
                return pid
            else:
                self._log(f"UNSUBACK PID mismatch: expected {pid}, got {received_pid}")
                return None
        else:
            self._log(f"Unexpected response to UNSUBSCRIBE: {resp}")
            return None

    async def ping(self):
        """Sends a PINGREQ packet to the broker."""
        await self._send_packet(self.PINGREQ, b"")

    async def handle_packet(self) -> bool:
        """
        Reads and processes the next incoming MQTT packet from the stream.

        This method handles different packet types like PINGRESP, PUBLISH,
        PUBACK, SUBACK, and UNSUBACK. It invokes callbacks on the client
        as appropriate.

        Returns:
            True if a packet was handled successfully or no packet was immediately
            available (non-blocking), False if a connection-breaking error occurred
            or a timeout happened that suggests a dead connection.

        Raises:
            TimeoutError: If reading from the stream times out (can be caught by caller).
            Exception: For other unhandled errors during packet processing.
        """
        try:
            if not self.stream or self.stream.at_eof():
                if self.client.connected:
                    self._log("handle_packet: Stream is closed or at EOF.")
                return False  # Indicate connection issue

            # This can raise TimeoutError
            resp = await self._read_packet(True)
            if not resp:
                if self.stream.at_eof():
                    # Reads wait for data, so nothing read means the broker
                    # closed the connection: say so now, not a pause later.
                    # After disconnect() it is this side that closed it.
                    if self.client.connected:
                        self._log("handle_packet: connection closed by the broker.")
                    return False
                await asyncio.sleep(0.05)
                return True

            packet_type, payload = resp[0], resp[1]
            # A PUBLISH read in two parts brings its message separately.
            message = resp[2] if len(resp) > 2 else None
            self.client.last_rx = ticks_ms()

            # A packet a broker cannot send, or with reserved flags changed, is
            # a protocol violation: the connection must be closed
            # [MQTT-2.2.2-2] [MQTT-4.8.0-1]. PUBLISH has no reserved flags.
            if (
                packet_type & 0xF0 != self.PUBLISH
                and packet_type not in self._FROM_BROKER
            ):
                raise ProtocolViolation("unexpected packet " + hex(packet_type))

            if packet_type == self.PINGRESP:
                if self.client.on_ping:
                    elapsed = ticks_ms() - self.client.last_ping
                    self.client.stats.ping_received(elapsed)
                    await self.client.on_ping(self, False, elapsed)

            elif packet_type & 0xF0 == self.PUBLISH:
                qos = (packet_type & 0x06) >> 1
                retain = packet_type & 0x01
                if qos == 3:  # [MQTT-3.3.1-4]
                    raise ProtocolViolation("PUBLISH with both QoS bits set")
                topic_len = struct.unpack("!H", payload[:2])[0]
                raw_topic = payload[2 : 2 + topic_len]
                if not _valid_utf8_string(raw_topic):
                    raise ProtocolViolation("PUBLISH topic is not a valid string")
                topic = raw_topic.decode()
                offset = 2 + topic_len

                if qos > 0:
                    pid = struct.unpack("!H", payload[offset : offset + 2])[0]
                    offset += 2
                    if qos == 1:
                        await self._send_packet(self.PUBACK, struct.pack("!H", pid))

                msg_payload = payload[offset:] if message is None else message

                if topic in self.client.subscriptions:
                    cb = self.client.subscriptions[topic]
                    if isinstance(cb, dict):
                        cb = cb.get("callback")
                    if cb:
                        cb(topic, msg_payload, retain)

                if self.client.on_message:
                    self.client.stats.receive(len(msg_payload))
                    await self.client.on_message(
                        self.client, topic, msg_payload, retain
                    )

            elif packet_type == self.PUBACK:
                if len(payload) >= 2:
                    pid = struct.unpack("!H", payload[:2])[0]
                    if self.client.verbose >= 2:
                        self._log(f"PUBACK received for PID {pid}", 2)
                    self._forget(pid)
                    acked = self._puback_events.get(pid)
                    if acked:
                        acked.set()

            elif packet_type == self.SUBACK:
                if len(payload) >= 3:
                    pid = struct.unpack("!H", payload[:2])[0]
                    granted_qos = payload[2]
                    if self.client.verbose >= 2:
                        self._log(
                            f"SUBACK received for PID {pid} with QoS {granted_qos}", 2
                        )

                    for topic, sub in self.client.subscriptions.items():
                        if isinstance(sub, dict) and sub.get("pid") == pid:
                            if granted_qos & 0x80:
                                # 0x80 is the broker refusing the subscription.
                                sub["refused"] = True
                                self._log(f"Subscription to {topic} refused")
                            else:
                                sub["confirmed"] = True
                                sub["granted_qos"] = granted_qos
                                self._log(f"Subscription to {topic} confirmed", 1)
                            break
                    self._answer(pid, not granted_qos & 0x80)

            elif packet_type == self.UNSUBACK:
                if len(payload) >= 2:
                    pid = struct.unpack("!H", payload[:2])[0]
                    if self.client.verbose >= 2:
                        self._log(f"UNSUBACK received for PID {pid}", 2)
                    self._answer(pid, True)

        except TimeoutError:
            self._log("Packet read timeout")
            return False

        except ProtocolViolation as e:
            self._log(f"Protocol violation by the broker, closing: {e}")
            return False

        except Exception as e:
            if not self.client.connected:
                # disconnect() closed the stream under the read: not an error.
                return False
            console.print_exception()
            self._log(f"Unhandled exception in handle_packet: {e}")
            return False
        return True

    async def _read_packet(self, split: bool = False):
        """Reads one packet. Returns (packet_type, payload), or None.

        With ``split``, a PUBLISH comes back as (packet_type, head, message):
        the topic and packet identifier in ``head`` and the message on its
        own, read straight into the object the application receives instead
        of being sliced out of the whole payload afterwards.
        """
        header = await self.stream.buffered_read(1)
        if not header:
            # log("No data received (header), stream might be closed by peer.")
            # This indicates a potential connection issue if it happens unexpectedly.
            # The caller (handle_packet) should decide how to react.
            return None  # Propagate that no header was read

        packet_type = header[0]
        remaining_length = 0
        multiplier = 1

        while True:
            byte_data = await self.stream.buffered_read(1)
            if not byte_data:
                self._log("No data received (remaining length)")
                return None

            byte = byte_data[0]
            remaining_length += (byte & 0x7F) * multiplier
            if not (byte & 0x80):
                break
            multiplier *= 128
            if multiplier > 128 * 128 * 128:
                raise ProtocolViolation("remaining length longer than 4 bytes")

        # Only worth it for a large message: for a small one the extra reads
        # cost more than the copy they save.
        if (
            split
            and packet_type & 0xF0 == self.PUBLISH
            and remaining_length > StreamConnection._CHUNK
        ):
            return await self._read_publish(packet_type, remaining_length)

        payload = await self._read_exactly(remaining_length)
        if payload is None:
            return None

        if self.client.verbose >= 2:
            dump_array(
                payload,
                header=f"Received packet: {packet_type}",
                logger=self._log,
            )

        return packet_type, payload

    async def _read_exactly(self, size: int):
        """Reads size bytes of a packet; None if the connection ended first."""
        if size <= 0:
            return b""
        data = await self.stream.buffered_read(size)
        if data is None or len(data) < size:
            # The connection ended inside the packet. What did arrive is not
            # a packet, so it must not reach the application.
            self._log("Connection closed in the middle of a packet")
            return None
        return data

    async def _read_publish(self, packet_type: int, remaining_length: int):
        """Reads a PUBLISH in two parts: (packet_type, head, message)."""
        head = await self._read_exactly(2)
        if head is None:
            return None
        head_length = 2 + ((head[0] << 8) | head[1])
        if packet_type & 0x06:
            head_length += 2  # packet identifier
        if head_length > remaining_length:
            raise ProtocolViolation("PUBLISH shorter than its topic")
        rest = await self._read_exactly(head_length - 2)
        if rest is None:
            return None
        message = await self._read_exactly(remaining_length - head_length)
        if message is None:
            return None
        head += rest

        if self.client.verbose >= 2:
            dump_array(
                head,
                header=f"Received packet: {packet_type}",
                logger=self._log,
            )
            dump_array(message, header="Message", logger=self._log)

        return packet_type, head, message

    async def _send_packet(self, packet_type: int, payload: bytes, tail: bytes = b""):
        """
        Constructs the full MQTT packet (header + payload) and sends it.

        The packet is built in one buffer of its exact size and sent in one
        write. ``tail`` is copied after ``payload``: PUBLISH passes the
        message there, so it is copied once, into the packet, and not first
        into a payload and then into the packet.

        Args:
            packet_type: The MQTT packet type (e.g., PUBLISH, SUBSCRIBE).
            payload: The packet-specific payload.
            tail: More payload, placed after ``payload``.

        Raises:
            Exception: If writing to the stream fails.
        """
        if not self.stream or not self.stream.writer:
            raise ConnectionError("Cannot send packet, stream is not available.")

        head_len = len(payload)
        body_len = head_len + len(tail)
        length_bytes = 1
        n = body_len
        while n > 127:
            n >>= 7
            length_bytes += 1

        packet = bytearray(1 + length_bytes + body_len)
        packet[0] = packet_type
        n = body_len
        for i in range(1, length_bytes + 1):
            packet[i] = (n & 0x7F) | (0x80 if n > 127 else 0)
            n >>= 7
        start = 1 + length_bytes
        packet[start : start + head_len] = payload
        if tail:
            packet[start + head_len :] = tail

        if self.client.verbose >= 2:
            dump_array(
                packet,
                header=f"Sending packet type: {packet_type:#02x}, len: {body_len}",
                logger=self._log,
            )

        await self.stream.write(packet, timeout=self.timeout_sec)

    def _build_connect_packet(
        self,
        client_id: str,
        user: str,
        password: str,
        keepalive: int,
        clean_session: bool,
        will_topic: str,
        will_message: str,
        will_qos: int,
        will_retain: bool,
    ) -> bytes:
        """
        Builds the MQTT CONNECT packet.

        Returns:
            The constructed CONNECT packet as bytes.
        """
        packet = bytearray()
        packet.extend(self._encode_string("MQTT"))
        packet.append(4)  # Protocol level 4 (MQTT 3.1.1)
        flags = 0x02 if clean_session else 0x00
        if user:
            flags |= 0x80
            if password:  # Password flag is only set if username is also present
                flags |= 0x40
        if will_topic and will_message is not None:  # will_message can be empty string
            flags |= 0x04  # Will Flag
            flags |= will_qos << 3
            if will_retain:
                flags |= 0x20  # Will Retain Flag (bit 5)

        packet.append(flags)
        packet.extend(struct.pack("!H", keepalive))  # Keep Alive

        # Payload
        packet.extend(self._encode_string(client_id))
        if will_topic and will_message is not None:
            packet.extend(self._encode_string(will_topic))
            # Ensure will_message is bytes
            if isinstance(will_message, str):
                will_message = will_message.encode('utf-8')
            packet.extend(self._encode_string(will_message))  # Length-prefixed
        if user:
            packet.extend(self._encode_string(user))
            if password:  # Only include password if username is present
                packet.extend(self._encode_string(password))
        return packet

    def _encode_string(self, s):
        if isinstance(s, str):
            s = s.encode()
        return struct.pack("!H", len(s)) + s

    def _get_packet_id(self):
        while True:
            self.pid = (self.pid + 1) % 65535
            if self.pid == 0:
                self.pid = 1
            # An id still waiting for its PUBACK is in use [MQTT-2.3.1-2].
            if self.pid not in self._pending_pubacks:
                break
        # log(f"Generated new packet ID: {self.pid}")
        return self.pid

    def get_error_message(self, error_code):
        return (
            self.CONNACK_CODES.get(error_code, f"Unknown error ({error_code})")
            if error_code
            else None
        )

    def _answer(self, pid, result):
        """Hands a SUBACK or UNSUBACK to whoever is waiting for it."""
        waiter = self._ack_waiters.get(pid)
        if waiter:
            waiter[1] = result
            waiter[0].set()

    async def wait_answer(self, pid, send, timeout):
        """Sends a packet and waits for the answer that carries ``pid``.

        ``send`` is the coroutine that sends it. Returns True when the broker
        accepts, and False when it refuses, the connection closes first or
        ``timeout`` seconds pass. The receive loop must be running: it is
        what reads the answer.
        """
        waiter = [asyncio.Event(), None]
        self._ack_waiters[pid] = waiter
        try:
            await send
            await asyncio.wait_for(waiter[0].wait(), timeout)
            return waiter[1] is True
        except asyncio.TimeoutError:
            return False
        finally:
            self._ack_waiters.pop(pid, None)

    async def close(self):
        if self.stream:
            await self.stream.close()
            self.stream = None
        # Nobody will acknowledge on a closed connection: release whoever is
        # waiting for a PUBACK instead of leaving them to time out.
        for acked in self._puback_events.values():
            acked.set()
        for waiter in self._ack_waiters.values():
            waiter[0].set()

    async def _retry_pubacks_loop(self):
        RETRY_INTERVAL = 2_000  # ms
        while True:
            await asyncio.sleep(1)
            now = ticks_ms()
            for pid, (ts, topic, message, qos, retain, dup) in list(
                self._pending_pubacks.items()
            ):
                if ticks_diff(now, ts) > RETRY_INTERVAL:
                    if self.client.verbose >= 2:
                        self._log(f"Retrying QoS 1 message PID {pid} (dup={dup})", 2)
                    try:
                        await self._resend_qos1(
                            pid, topic, message, qos, retain, dup=True
                        )
                        self._pending_pubacks[pid] = (
                            ticks_ms(),
                            topic,
                            message,
                            qos,
                            retain,
                            True,
                        )
                    except Exception as e:
                        self._log(f"Retry failed for PID {pid}: {e}")

    async def _resend_qos1(self, pid, topic, message, qos, retain, dup=False):
        packet = bytearray(self._encode_string(topic))
        packet.extend(struct.pack("!H", pid))

        flags = qos << 1
        if retain:
            flags |= 1
        if dup:
            flags |= 0x08  # DUP flag for resend

        await self._send_packet(self.PUBLISH | flags, packet, message)


class MQTTClient:
    """
    An asynchronous MQTT client.

    This client handles connecting to an MQTT broker, publishing messages,
    subscribing to topics, and managing the MQTT session including keep-alives
    and basic reconnection logic.

    Attributes:
        client_id (str): The client ID for the MQTT connection.
        server (str): The MQTT broker hostname or IP address.
        port (int): The MQTT broker port.
        user (Optional[str]): Username for MQTT authentication.
        password (Optional[str]): Password for MQTT authentication.
        keepalive (int): Keep-alive interval in seconds.
        ssl (bool): True to use SSL/TLS, False otherwise.
        ssl_params (dict): SSL parameters (platform-specific).
        verbose (int): Verbosity level for logging (0: off, 1: info, 2: debug).
        connected (bool): True if the client is currently connected to the broker.
        subscriptions (dict): Stores current subscriptions (topic -> details).
        last_ping (int): Timestamp of the last PINGREQ sent (via `ticks_ms`).
        last_rx (int): Timestamp of the last packet received (via `ticks_ms`).
        _last_error_code (Optional[int]): The last CONNACK error code from the broker.
        reconnect_interval (int): Initial interval in seconds for reconnection attempts.
                                  Set to 0 to disable automatic reconnection.
        max_reconnect_interval (int): Maximum interval in seconds for reconnection.
        reconnect_attempt (int): Current number of reconnection attempts.
        on_connect (Optional[Callable]): Async callback triggered on successful connection.
                                         Signature: `async def on_connect(client, rc)`
        on_disconnect (Optional[Callable]): Async callback triggered on disconnection.
                                            Signature: `async def on_disconnect(client, rc)`
        on_message (Optional[Callable]): Async callback triggered when a message is received.
                                         Signature: `async def on_message(client, topic, payload, retain)`
        on_ping (Optional[Callable]): Async callback triggered when a PINGREQ is sent or PINGRESP is received.
                                      Signature: `async def on_ping(client, is_request, rtt_ms)`
        stats (MqttStats): Object for tracking MQTT statistics.
        protocol (MQTTProtocol): The MQTT protocol handler instance.
        clean_session (bool): MQTT clean session flag.
        will_topic (Optional[str]): Last will and testament topic.
        will_message (Optional[Union[str, bytes]]): Last will and testament message.
        will_qos (int): QoS for the last will message.
        will_retain (bool): Retain flag for the last will message.
    """

    def __init__(
        self,
        client_id=None,
        server=None,
        port=1883,
        user=None,
        password=None,
        keepalive=60,
        ssl=False,
        ssl_params=None,
        verbose: int = 0,
        stats: MqttStats = None,
        clean_session: bool = True,
        will_topic=None,
        will_message=None,
        will_qos: int = 0,
        will_retain: bool = False,
        resolver=None,
        max_pending: int = 16,
        logger=None,
        ack_timeout=5,
        ping_interval=None,
        silence_timeout=None,
        local_addr=None,
    ):
        """
        Initializes the MQTTClient.

        Args:
            client_id: The client ID. If None or too short, one is generated.
            server: The MQTT broker address.
            port: The MQTT broker port.
            user: Username for authentication.
            password: Password for authentication.
            keepalive: Keep-alive interval in seconds.
            ssl: True to use SSL/TLS.
            ssl_params: SSL parameters (platform-specific).
            verbose: Logging verbosity (0: off, 1: info, 2: debug with packet dumps).
            stats: An MqttStats instance for collecting statistics.
            clean_session: MQTT clean session flag.
            will_topic: Last will topic.
            will_message: Last will message.
            will_qos: QoS for the last will message.
            will_retain: Retain flag for the last will message.
            resolver: Optional coroutine function ``resolver(host, port)``
                used to resolve the server name on every connection, instead
                of the blocking lookup of ``asyncio.open_connection``. It
                returns the address as a string, or a list in the shape of
                ``socket.getaddrinfo``. Useful on MicroPython, where the
                built-in lookup stops the event loop while it waits.
            max_pending: With ``clean_session=False``, how many unacknowledged
                QoS 1 messages are kept to be sent again on reconnection. When
                there are more, the oldest are dropped. 0 keeps none.
            logger: Optional callable ``logger(message)`` that receives every
                line the client would print, without a timestamp. By default
                the lines are printed with one. Errors and disconnections
                always go out; routine events need ``verbose >= 1`` and
                per-message lines ``verbose == 2``.
            ack_timeout: Seconds a QoS 1 ``publish()`` waits for its PUBACK
                before it returns ``False``.
            ping_interval: Seconds between PINGREQs. None is ``keepalive / 2``.
                Keep it below ``keepalive``, or the broker closes the
                connection.
            silence_timeout: Seconds without receiving anything after which
                the connection is taken as dead and closed. None is
                ``keepalive * 1.5``.
            local_addr: Local IP address to connect from, for a device with
                more than one network interface up. None lets the system
                choose.
        """
        if not ack_timeout > 0:
            raise ValueError("ack_timeout must be greater than 0")
        for name, value in (
            ("ping_interval", ping_interval),
            ("silence_timeout", silence_timeout),
        ):
            if value is not None and not value > 0:
                raise ValueError(name + " must be greater than 0")
        self.ack_timeout = ack_timeout
        self.ping_interval = ping_interval
        self.silence_timeout = silence_timeout
        self.local_addr = local_addr
        self.logger = logger
        if not isinstance(max_pending, int) or max_pending < 0:
            raise ValueError("max_pending must be an integer, 0 or greater")
        self.max_pending = max_pending
        self.client_id = (
            client_id if client_id and len(client_id) >= 2 else generate_client_id()
        )
        self.server = server
        self.port = port
        self.user = user
        self.password = password
        self.keepalive = keepalive
        self.ssl = ssl
        self.ssl_params = ssl_params or {}
        self.resolver = resolver
        self.verbose = verbose

        self.connected = False
        self.subscriptions = {}  # Stores topic -> {"pid": int, "qos": int, "confirmed": bool, "callback": Callable}
        self.last_ping = 0
        self.last_rx = 0
        self._last_error_code = None  # Stores the CONNACK return code on failure

        # Reconnection parameters
        self.reconnect_interval = 0  # Base interval in seconds, 0 to disable
        self.max_reconnect_interval = 0  # Max interval in seconds
        self.reconnect_attempt = 0

        # Callbacks
        self.on_connect = None
        self.on_disconnect = None
        self.on_message = None
        self.on_ping = None  # Called for PINGREQ sent and PINGRESP received

        self._ping_task = None
        self._receive_task = None
        self._disconnecting = False
        self.stats: MqttStats = stats or MqttStats()
        self.protocol = MQTTProtocol(self)
        self.clean_session = clean_session
        self.will_topic = will_topic
        self.will_message = will_message
        self.will_qos = will_qos
        self.will_retain = will_retain

    def __repr__(self) -> str:
        """Returns a string representation of the MQTTClient."""
        return f"MQTTClient(client_id='{self.client_id}', server='{self.server}', port={self.port})"

    def _log(self, msg, level=0):
        _say(self, msg, level)

    async def connect(self, timeout_sec: int = 10) -> bool:
        """
        Connects to the MQTT broker.

        This method establishes the network connection, sends the MQTT CONNECT packet,
        and waits for a CONNACK. If successful, it starts background tasks for
        handling incoming messages and keep-alives.

        Args:
            timeout_sec: Timeout in seconds for the connection attempt.

        Returns:
            True if the connection was successful, False otherwise.
        """
        if self.connected:
            return True
        if not self.server:
            self._log("MQTTClient:connect error - server address not set.")
            return False

        try:
            self._log(f"MQTTClient:connect. Connecting to {self.server}:{self.port}", 1)
            self.stats.connect()
            connect_result = await asyncio.wait_for(
                self.protocol.connect(
                    self.server,
                    self.port,
                    self.client_id,
                    self.user,
                    self.password,
                    self.keepalive,
                    self.ssl,
                    self.ssl_params,
                    timeout_sec,  # Pass timeout to protocol.connect
                    self.clean_session,
                    self.will_topic,
                    self.will_message,
                    self.will_qos,
                    self.will_retain,
                    self.resolver,
                ),
                timeout=timeout_sec + 1,  # Outer timeout slightly larger
            )

            if not isinstance(connect_result, dict) or not connect_result.get(
                "success"
            ):
                self.stats.connect_fail()
                self._last_error_code = (
                    self.protocol._last_error_code
                )  # Store error from protocol
                self._log(f"MQTTClient:connect failed. Error: {self.get_last_error()}")
                await self.protocol.close()  # Ensure stream is closed
                return False

            self.connected = True
            self.reconnect_attempt = 0  # Reset on successful connection
            self.last_rx = ticks_ms()
            self.last_ping = ticks_ms()  # Initialize last_ping time

            # Start background tasks
            self._receive_task = asyncio.create_task(self._receive_loop())
            if self.keepalive > 0:
                self._ping_task = asyncio.create_task(self._keep_alive())
            await self.protocol.resume_session()

            if self.on_connect:
                await self.on_connect(self, 0)

            return True

        except TimeoutError:
            self._log("Connection timeout")
            await self.handle_disconnect()
        except Exception as e:
            self._log(f"Connection failed: {e}")
            await self.handle_disconnect()
        self.stats.connect_fail()
        return False

    async def disconnect(self):
        if self.connected:
            self.connected = False
            try:
                await self.protocol.disconnect()
            except Exception as e:
                self._log(f"Error disconnecting: {e}")
            finally:
                try:
                    await self.handle_disconnect()
                except Exception as e:
                    self._log(f"Error in handle_disconnect: {e}")

    async def publish(self, topic, message, qos=1, retain=False):
        if not self.connected:
            if not await self.connect():
                self._log("Client not connected, publish skipped")
                return False

        if isinstance(message, str):
            message = message.encode()

        try:
            tt = ticks_ms()
            success = await self.protocol.publish(topic, message, qos, retain)
            elapsed = ticks_diff(ticks_ms(), tt)
            if not success:
                self._log(f"Publish failed for topic {topic}. No PUBACK received.")
                self.stats.publish(False, elapsed, len(message))
            else:
                # log(f"Published message to {topic} with PID {pid} in {elapsed}ms")
                self.stats.publish(True, elapsed, len(message))
            return success
        except Exception as e:
            self._log(f"Publish error: {e}")
            await self.handle_disconnect()
            return None

    async def subscribe(self, topic, qos=0, wait=False, timeout=None):
        """
        Subscribes to a topic.

        Args:
            topic: The topic filter.
            qos: The QoS asked for (0 or 1).
            wait: If True, wait for the broker's answer (SUBACK).
            timeout: Seconds to wait for it; ``ack_timeout`` when None.

        Returns:
            With ``wait``: True if the broker granted the subscription, False
            if it refused it, the connection ended or the timeout passed.
            Without ``wait``: None, as soon as the request is sent; the
            answer shows up later in ``client.subscriptions[topic]``.
        """
        pid = self.protocol._get_packet_id()
        packet = bytearray()
        packet.extend(struct.pack("!H", pid))
        packet.extend(self.protocol._encode_string(topic))
        packet.append(qos)

        self.subscriptions[topic] = {"pid": pid, "qos": qos, "confirmed": False}
        send = self.protocol._send_packet(self.protocol.SUBSCRIBE | 0x02, packet)
        self._log(f"Subscribe request sent for topic {topic} with PID {pid}", 1)
        if not wait:
            await send
            return None
        return await self.protocol.wait_answer(pid, send, timeout or self.ack_timeout)

    async def unsubscribe(self, topic, wait=False, timeout=None):
        """
        Unsubscribes from a topic.

        Args:
            topic: The topic filter.
            wait: If True, wait for the broker's answer (UNSUBACK).
            timeout: Seconds to wait for it; ``ack_timeout`` when None.

        Returns:
            With ``wait``: True if the broker answered, False if the
            connection ended or the timeout passed. Without ``wait``: None.
        """
        if not self.connected:
            if not await self.connect():
                raise Exception("Not connected")

        pid = self.protocol._get_packet_id()
        packet = bytearray()
        packet.extend(struct.pack("!H", pid))
        packet.extend(self.protocol._encode_string(topic))

        send = self.protocol._send_packet(self.protocol.UNSUBSCRIBE | 0x02, packet)
        self.subscriptions.pop(topic, None)
        self._log(f"Unsubscribe request sent for topic {topic} with PID {pid}", 1)
        if not wait:
            await send
            return None
        return await self.protocol.wait_answer(pid, send, timeout or self.ack_timeout)

    def get_last_error(self):
        return self.protocol.get_error_message(self._last_error_code)

    def _ping_after_ms(self):
        if self.ping_interval is None:
            return self.keepalive * 500
        return self.ping_interval * 1000

    def _dead_after_ms(self):
        if self.silence_timeout is None:
            return self.keepalive * 1500
        return self.silence_timeout * 1000

    async def _keep_alive(self):
        self._log("Starting keep-alive loop", 1)
        while self.connected:
            now = ticks_ms()
            elapsed = ticks_diff(now, self.last_ping)
            if elapsed >= self._ping_after_ms():
                try:
                    await self.protocol.ping()
                    self.last_ping = now
                    if self.on_ping:
                        self.stats.ping_sent()
                        await self.on_ping(self, True, 0)
                except Exception as e:
                    self._log(f"Ping error: {e}")
                    await self.handle_disconnect()
                    break

            if ticks_diff(now, self.last_rx) > self._dead_after_ms():
                self._log("Server timeout, closing the connection")
                await self.handle_disconnect()
                break

            await asyncio.sleep(1)
        self._log("Keep-alive loop stopped", 1)

    def mark_disconnected(self):
        self.connected = False

    async def _receive_loop(self):
        self._log("Starting receive loop", 1)
        while self.connected:
            try:
                ok = await self.protocol.handle_packet()
                if not ok:
                    if not self.connected:
                        break
                    self._log("Receive error, closing the connection")
                    await self.handle_disconnect()
                    break
            except TimeoutError:
                if not self.connected:
                    break
                self._log("Receive timeout", 1)
            except Exception as e:
                console.print_exception()
                self._log(f"Receive error: {type(e)}")
                await self.handle_disconnect()
                break
        self._log("Receive loop stopped", 1)

    async def handle_disconnect(self, return_code=None):
        was_connected = self.connected
        self.connected = False

        if return_code is not None:
            self._last_error_code = return_code

        if self._disconnecting:
            # A second caller (say, a publish that failed while the receive
            # loop was already cleaning up) must not cancel that cleanup.
            return
        self._disconnecting = True
        try:
            # Cancel tasks safely. This may be running inside one of them (the
            # loop that noticed the problem): that one ends by itself, and
            # cancelling it here would abort this very cleanup.
            current = asyncio.current_task()
            for task in [self._ping_task, self._receive_task]:
                if task and task is not current:
                    try:
                        task.cancel()
                        await task  # Ensure the task is fully canceled
                    except asyncio.CancelledError:
                        pass
                    except Exception as e:
                        self._log(f"Error canceling task: {e}")

            self._ping_task = None
            self._receive_task = None

            await self.protocol.close()

            if was_connected and self.on_disconnect:
                try:
                    await self.on_disconnect(self, return_code)
                except Exception as e:
                    self._log(f"Error in on_disconnect callback: {e}")

            if return_code:
                self._log(
                    f"Disconnected from broker: {self.protocol.get_error_message(return_code)}"
                )
            else:
                self._log("Disconnected from broker")

            should_reconnect = was_connected or (
                return_code and return_code in self.protocol.RECONNECTABLE_ERRORS
            )
            if should_reconnect:
                asyncio.create_task(self._reconnect())  # noqa: RUF006 - ephemeral, run-and-die
        finally:
            self._disconnecting = False

    async def _reconnect(self):
        if self.reconnect_interval <= 0 or self.max_reconnect_interval <= 0:
            return
        self.reconnect_attempt += 1
        delay = min(
            self.reconnect_interval * (2 ** (self.reconnect_attempt - 1)),
            self.max_reconnect_interval,
        )
        self._log(f"Reconnecting in {delay}s (attempt {self.reconnect_attempt})", 1)
        await asyncio.sleep(delay)
        if not self.connected:
            await self.connect()
