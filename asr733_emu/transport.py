"""Connection / Transport API for the TI Silent 700 Model 733 ASR Emulator.

Supports:
- Named PTY: creates a real Linux pseudo-terminal (pty.openpty) and optionally
  binds a symlink at a user-chosen path (e.g. /tmp/asr733) so external software
  can attach to it like a hardware serial port.
- Real TTY / existing PTY: opens /dev/ttyUSB0, /dev/ttyS0, /dev/pts/N, etc.
  via pyserial (or raw termios fallback).
- Telnet Client: connects to a remote host:port over TCP with optional RFC 854
  Telnet IAC negotiation (binary/SGA) or raw TCP mode.
- Telnet Server: listens on host:port and accepts a Telnet/TCP client.
"""

from __future__ import annotations

from dataclasses import dataclass
import errno
import os
import pty
import select
import socket
import termios
import threading
import tty
from typing import Callable, Optional

try:
    import serial  # type: ignore
except ImportError:  # pragma: no cover
    serial = None


# RFC 854 Telnet constants
IAC = 255
DONT = 254
DO = 253
WONT = 252
WILL = 251
SB = 250
GA = 249
EL = 248
EC = 247
AYT = 246
AO = 245
IP = 244
BRK = 243
DM = 242
NOP = 241
SE = 240

OPT_BINARY = 0
OPT_ECHO = 1
OPT_SGA = 3


class TelnetCodec:
    """Minimal RFC 854 Telnet stream parser/encoder supporting binary 8-bit data."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._state = "DATA"
        self._cmd = 0

    def encode_outgoing(self, data: bytes) -> bytes:
        if not self.enabled:
            return data
        if bytes([IAC]) not in data:
            return data
        return data.replace(bytes([IAC]), bytes([IAC, IAC]))

    def decode_incoming(self, raw: bytes) -> tuple[bytes, bytes]:
        """Parse incoming TCP bytes.

        Returns (payload_bytes, reply_negotiation_bytes).
        """
        if not self.enabled:
            return raw, b""

        payload = bytearray()
        replies = bytearray()

        for b in raw:
            if self._state == "DATA":
                if b == IAC:
                    self._state = "IAC"
                else:
                    payload.append(b)
            elif self._state == "IAC":
                if b == IAC:
                    payload.append(IAC)
                    self._state = "DATA"
                elif b in (DO, DONT, WILL, WONT):
                    self._cmd = b
                    self._state = "OPT"
                elif b == SB:
                    self._state = "SB"
                else:
                    # Single-byte command (NOP, BRK, GA, etc.)
                    self._state = "DATA"
            elif self._state == "OPT":
                opt = b
                if self._cmd == DO:
                    if opt in (OPT_BINARY, OPT_SGA):
                        replies.extend((IAC, WILL, opt))
                    else:
                        replies.extend((IAC, WONT, opt))
                elif self._cmd == WILL:
                    if opt in (OPT_BINARY, OPT_SGA, OPT_ECHO):
                        replies.extend((IAC, DO, opt))
                    else:
                        replies.extend((IAC, DONT, opt))
                # DONT / WONT require no mandatory refusal loop
                self._state = "DATA"
            elif self._state == "SB":
                if b == IAC:
                    self._state = "SB_IAC"
            elif self._state == "SB_IAC":
                if b == SE:
                    self._state = "DATA"
                elif b == IAC:
                    self._state = "SB"
                else:
                    self._state = "SB"

        return bytes(payload), bytes(replies)


@dataclass
class TransportConfig:
    """Configuration for connecting the ASR 733 line interface."""

    kind: str = "pty"  # "pty", "tty", "telnet", "telnet_server"
    # PTY / TTY settings
    path: str = "/tmp/asr733"
    baudrate: int = 1200
    bytesize: int = 8
    parity: str = "N"  # N, E, O
    stopbits: float = 1.0
    # Telnet / TCP settings
    host: str = "127.0.0.1"
    port: int = 2323
    telnet_iac: bool = True


DataCallback = Callable[[bytes], None]
StatusCallback = Callable[[str, bool], None]


class BaseTransport:
    """Abstract bidirectional byte transport for the ASR 733 line port."""

    def __init__(
        self,
        on_data: Optional[DataCallback] = None,
        on_status: Optional[StatusCallback] = None,
    ) -> None:
        self.on_data = on_data
        self.on_status = on_status
        self._connected = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._write_lock = threading.Lock()
        self.endpoint_info: str = "Disconnected"

    @property
    def connected(self) -> bool:
        return self._connected

    def _emit_status(self, message: str, connected: bool) -> None:
        self._connected = connected
        self.endpoint_info = message
        if self.on_status:
            try:
                self.on_status(message, connected)
            except Exception:
                pass

    def _emit_data(self, data: bytes) -> None:
        if data and self.on_data:
            try:
                self.on_data(data)
            except Exception:
                pass

    def open(self) -> str:
        raise NotImplementedError

    def write(self, data: bytes) -> int:
        raise NotImplementedError

    def send_break(self, duration: float = 0.25) -> None:
        """Send serial BREAK or Telnet IAC BRK when supported."""
        return None

    def set_dtr(self, state: bool) -> None:
        """Reflect ON-LINE/OFF switch to DTR line when supported."""
        return None

    def close(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.5)
        self._thread = None
        self._emit_status("Disconnected", False)


class NamedPTYTransport(BaseTransport):
    """Creates a Linux PTY and exposes a named symlink (e.g. /tmp/asr733)."""

    def __init__(
        self,
        link_path: str = "/tmp/asr733",
        on_data: Optional[DataCallback] = None,
        on_status: Optional[StatusCallback] = None,
    ) -> None:
        super().__init__(on_data=on_data, on_status=on_status)
        self.link_path = os.path.expanduser(link_path.strip()) if link_path else ""
        self.master_fd: Optional[int] = None
        self.slave_fd: Optional[int] = None
        self.slave_name: str = ""
        self._created_symlink: Optional[str] = None

    def open(self) -> str:
        self._stop_event.clear()
        master_fd, slave_fd = pty.openpty()
        tty.setraw(slave_fd)
        # Keep slave fd open so EOF isn't raised when external client disconnects
        self.master_fd = master_fd
        self.slave_fd = slave_fd
        self.slave_name = os.ttyname(slave_fd)

        if self.link_path:
            parent = os.path.dirname(os.path.abspath(self.link_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            if os.path.islink(self.link_path):
                os.unlink(self.link_path)
            elif os.path.exists(self.link_path):
                self._cleanup_fds()
                raise FileExistsError(
                    f"Refusing to overwrite existing non-symlink file: {self.link_path}"
                )
            os.symlink(self.slave_name, self.link_path)
            self._created_symlink = self.link_path
            info = f"PTY {self.link_path} -> {self.slave_name}"
        else:
            info = f"PTY {self.slave_name}"

        self._emit_status(info, True)
        self._thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._thread.start()
        return info

    def _reader_loop(self) -> None:
        while not self._stop_event.is_set() and self.master_fd is not None:
            try:
                rlist, _, _ = select.select([self.master_fd], [], [], 0.1)
                if not rlist:
                    continue
                chunk = os.read(self.master_fd, 4096)
                if chunk:
                    self._emit_data(chunk)
            except OSError as exc:
                if exc.errno in (errno.EIO, errno.EBADF):
                    if self._stop_event.is_set():
                        break
                    continue
                self._emit_status(f"PTY error: {exc}", False)
                break

    def write(self, data: bytes) -> int:
        if not data or self.master_fd is None:
            return 0
        with self._write_lock:
            return os.write(self.master_fd, data)

    def _cleanup_fds(self) -> None:
        for attr in ("master_fd", "slave_fd"):
            fd = getattr(self, attr)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, attr, None)
        if self._created_symlink:
            try:
                if os.path.islink(self._created_symlink):
                    os.unlink(self._created_symlink)
            except OSError:
                pass
            self._created_symlink = None

    def close(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
        self._thread = None
        self._cleanup_fds()
        self._emit_status("Disconnected", False)


class SerialTTYTransport(BaseTransport):
    """Connects to an existing real serial port or PTY slave (/dev/tty*, /dev/pts/*)."""

    def __init__(
        self,
        device_path: str,
        baudrate: int = 1200,
        bytesize: int = 8,
        parity: str = "N",
        stopbits: float = 1.0,
        on_data: Optional[DataCallback] = None,
        on_status: Optional[StatusCallback] = None,
    ) -> None:
        super().__init__(on_data=on_data, on_status=on_status)
        self.device_path = os.path.expanduser(device_path.strip())
        self.baudrate = int(baudrate)
        self.bytesize = int(bytesize)
        self.parity = parity.upper()
        self.stopbits = float(stopbits)
        self._ser = None
        self._raw_fd: Optional[int] = None

    def open(self) -> str:
        self._stop_event.clear()
        if not self.device_path:
            raise ValueError("TTY device path cannot be empty.")

        if serial is not None:
            parity_map = {
                "N": serial.PARITY_NONE,
                "E": serial.PARITY_EVEN,
                "O": serial.PARITY_ODD,
            }
            stop_map = {
                1.0: serial.STOPBITS_ONE,
                1.5: serial.STOPBITS_ONE_POINT_FIVE,
                2.0: serial.STOPBITS_TWO,
            }
            size_map = {
                7: serial.SEVENBITS,
                8: serial.EIGHTBITS,
            }
            self._ser = serial.Serial(
                port=self.device_path,
                baudrate=self.baudrate,
                bytesize=size_map.get(self.bytesize, serial.EIGHTBITS),
                parity=parity_map.get(self.parity, serial.PARITY_NONE),
                stopbits=stop_map.get(self.stopbits, serial.STOPBITS_ONE),
                timeout=0.1,
                write_timeout=2.0,
            )
        else:
            fd = os.open(self.device_path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            try:
                tty.setraw(fd)
            except termios.error:
                pass
            self._raw_fd = fd

        info = (
            f"TTY {self.device_path} "
            f"({self.baudrate} {self.bytesize}{self.parity}{int(self.stopbits)})"
        )
        self._emit_status(info, True)
        self._thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._thread.start()
        return info

    def _reader_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                if self._ser is not None:
                    waiting = self._ser.in_waiting
                    chunk = self._ser.read(waiting if waiting > 0 else 1)
                    if chunk:
                        self._emit_data(chunk)
                elif self._raw_fd is not None:
                    rlist, _, _ = select.select([self._raw_fd], [], [], 0.1)
                    if rlist:
                        chunk = os.read(self._raw_fd, 4096)
                        if chunk:
                            self._emit_data(chunk)
                else:
                    break
            except Exception as exc:
                if not self._stop_event.is_set():
                    self._emit_status(f"TTY error: {exc}", False)
                break

    def write(self, data: bytes) -> int:
        if not data:
            return 0
        with self._write_lock:
            if self._ser is not None and self._ser.is_open:
                return int(self._ser.write(data))
            if self._raw_fd is not None:
                return os.write(self._raw_fd, data)
        return 0

    def send_break(self, duration: float = 0.25) -> None:
        if self._ser is not None and self._ser.is_open:
            try:
                self._ser.send_break(duration=duration)
            except Exception:
                pass

    def set_dtr(self, state: bool) -> None:
        if self._ser is not None and self._ser.is_open:
            try:
                self._ser.dtr = bool(state)
            except Exception:
                pass

    def close(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
        self._thread = None
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None
        if self._raw_fd is not None:
            try:
                os.close(self._raw_fd)
            except OSError:
                pass
            self._raw_fd = None
        self._emit_status("Disconnected", False)


class TelnetClientTransport(BaseTransport):
    """TCP / RFC 854 Telnet client connection."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 2323,
        telnet_iac: bool = True,
        timeout: float = 5.0,
        on_data: Optional[DataCallback] = None,
        on_status: Optional[StatusCallback] = None,
    ) -> None:
        super().__init__(on_data=on_data, on_status=on_status)
        self.host = host.strip()
        self.port = int(port)
        self.timeout = timeout
        self.codec = TelnetCodec(enabled=telnet_iac)
        self._sock: Optional[socket.socket] = None

    def open(self) -> str:
        self._stop_event.clear()
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        sock.settimeout(0.2)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        self._sock = sock
        mode_str = "Telnet" if self.codec.enabled else "Raw TCP"
        info = f"{mode_str} {self.host}:{self.port}"
        self._emit_status(info, True)
        self._thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._thread.start()
        return info

    def _reader_loop(self) -> None:
        while not self._stop_event.is_set() and self._sock is not None:
            try:
                raw = self._sock.recv(4096)
                if not raw:
                    self._emit_status("Remote closed connection", False)
                    break
                payload, replies = self.codec.decode_incoming(raw)
                if replies:
                    self._send_raw(replies)
                if payload:
                    self._emit_data(payload)
            except socket.timeout:
                continue
            except OSError as exc:
                if not self._stop_event.is_set():
                    self._emit_status(f"Telnet error: {exc}", False)
                break

    def _send_raw(self, raw: bytes) -> int:
        if not raw or self._sock is None:
            return 0
        with self._write_lock:
            self._sock.sendall(raw)
            return len(raw)

    def write(self, data: bytes) -> int:
        if not data or self._sock is None:
            return 0
        encoded = self.codec.encode_outgoing(data)
        self._send_raw(encoded)
        return len(data)

    def send_break(self, duration: float = 0.25) -> None:
        if self._sock is not None and self.codec.enabled:
            try:
                self._send_raw(bytes([IAC, BRK]))
            except OSError:
                pass

    def close(self) -> None:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
        self._thread = None
        self._emit_status("Disconnected", False)


class TelnetServerTransport(BaseTransport):
    """TCP / RFC 854 Telnet listening server (accepts one active peer at a time)."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 7330,
        telnet_iac: bool = True,
        on_data: Optional[DataCallback] = None,
        on_status: Optional[StatusCallback] = None,
    ) -> None:
        super().__init__(on_data=on_data, on_status=on_status)
        self.host = host.strip() or "127.0.0.1"
        self.port = int(port)
        self.codec = TelnetCodec(enabled=telnet_iac)
        self._server_sock: Optional[socket.socket] = None
        self._client_sock: Optional[socket.socket] = None
        self.bound_port: int = self.port

    def open(self) -> str:
        self._stop_event.clear()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.host, self.port))
        srv.listen(1)
        srv.settimeout(0.2)
        self._server_sock = srv
        self.bound_port = srv.getsockname()[1]
        mode_str = "Telnet Server" if self.codec.enabled else "TCP Server"
        info = f"{mode_str} listening on {self.host}:{self.bound_port}"
        self._emit_status(info, True)
        self._thread = threading.Thread(target=self._accept_and_read_loop, daemon=True)
        self._thread.start()
        return info

    def _accept_and_read_loop(self) -> None:
        while not self._stop_event.is_set() and self._server_sock is not None:
            try:
                client, addr = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            client.settimeout(0.2)
            try:
                client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            self._client_sock = client
            self.codec = TelnetCodec(enabled=self.codec.enabled)
            self._emit_status(
                f"Telnet peer {addr[0]}:{addr[1]} connected (port {self.bound_port})",
                True,
            )

            # Proactively offer Binary + Suppress Go Ahead if IAC enabled
            if self.codec.enabled:
                try:
                    self._send_raw(bytes([IAC, WILL, OPT_SGA, IAC, WILL, OPT_BINARY]))
                except OSError:
                    pass

            while not self._stop_event.is_set():
                try:
                    raw = client.recv(4096)
                    if not raw:
                        break
                    payload, replies = self.codec.decode_incoming(raw)
                    if replies:
                        self._send_raw(replies)
                    if payload:
                        self._emit_data(payload)
                except socket.timeout:
                    continue
                except OSError:
                    break

            try:
                client.close()
            except OSError:
                pass
            self._client_sock = None
            if not self._stop_event.is_set():
                self._emit_status(
                    f"Listening on {self.host}:{self.bound_port} (waiting for peer)",
                    True,
                )

    def _send_raw(self, raw: bytes) -> int:
        if not raw or self._client_sock is None:
            return 0
        with self._write_lock:
            self._client_sock.sendall(raw)
            return len(raw)

    def write(self, data: bytes) -> int:
        if not data or self._client_sock is None:
            return 0
        encoded = self.codec.encode_outgoing(data)
        self._send_raw(encoded)
        return len(data)

    def send_break(self, duration: float = 0.25) -> None:
        if self._client_sock is not None and self.codec.enabled:
            try:
                self._send_raw(bytes([IAC, BRK]))
            except OSError:
                pass

    def close(self) -> None:
        self._stop_event.set()
        for sock_attr in ("_client_sock", "_server_sock"):
            s = getattr(self, sock_attr)
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
                setattr(self, sock_attr, None)
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
        self._thread = None
        self._emit_status("Disconnected", False)


def create_transport(
    config: TransportConfig,
    on_data: Optional[DataCallback] = None,
    on_status: Optional[StatusCallback] = None,
) -> BaseTransport:
    """Factory creating the requested ASR 733 transport instance."""
    kind = config.kind.lower().strip()
    if kind == "pty":
        return NamedPTYTransport(
            link_path=config.path,
            on_data=on_data,
            on_status=on_status,
        )
    if kind == "tty":
        return SerialTTYTransport(
            device_path=config.path,
            baudrate=config.baudrate,
            bytesize=config.bytesize,
            parity=config.parity,
            stopbits=config.stopbits,
            on_data=on_data,
            on_status=on_status,
        )
    if kind == "telnet":
        return TelnetClientTransport(
            host=config.host,
            port=config.port,
            telnet_iac=config.telnet_iac,
            on_data=on_data,
            on_status=on_status,
        )
    if kind in ("telnet_server", "telnet-server", "server"):
        return TelnetServerTransport(
            host=config.host,
            port=config.port,
            telnet_iac=config.telnet_iac,
            on_data=on_data,
            on_status=on_status,
        )
    raise ValueError(f"Unsupported transport kind: {config.kind!r}")
