"""Gateway room client (contract sections 12.2 and 12.11.2): WebSocket JSON-RPC calls to the Hermes gateway.

    Session(home, timeout=30.0, ticket=None)    # .call(method, params) -> dict, .close(); a context manager
    call(home, method, params, timeout=30.0) -> dict      # one Session, one call

Importable module, no command line, standard library only. A session takes one ticket from
`hermes gateway tickets --serve` (executable from $ISSUE_FLOW_HERMES_BIN, environment
HERMES_HOME=<home>) or from its caller, and holds one connection to `<api_origin>/api/ws` that carries
any number of calls. The ticket is a credential: it is never printed, logged, written or put in an
error message. Every failure is a RoomError.
"""
import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import subprocess
import time
import urllib.parse
from pathlib import Path

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
PROTOCOL = "hermes-gateway-v1"
MAX_MESSAGE = 16 * 1024 * 1024
MAX_HEADERS = 64 * 1024
TICKET_REQUEST = '{"id":1,"purpose":"interactive"}\n'


class RoomError(Exception):
    """`code`: the JSON-RPC error code or None. `reason`: data.reason of the error or None."""

    def __init__(self, message, code=None, reason=None):
        super().__init__(message)
        self.code = code
        self.reason = reason


class ConnectionLost(RoomError):
    """The open connection failed (closed, or an OS error on a send or a read): a Session dials again once."""


def hermes_bin():
    return os.environ.get("ISSUE_FLOW_HERMES_BIN") or "hermes"


def _profile_words(home):
    """`-p default` for the default home, nothing for the home of a profile (contract 12.182)."""
    path = Path(str(home))
    if ".." in path.parts:
        path = path.resolve()
    return [] if path.parent.name == "profiles" else ["-p", "default"]


# ---- step 1: the ticket ---------------------------------------------------------------------

def _json_lines(text):
    lines = []
    for raw in (text or "").splitlines():
        try:
            value = json.loads(raw)
        except ValueError:
            continue
        if isinstance(value, dict):
            lines.append(value)
    return lines


def _error_code(value):
    error = value.get("error") if isinstance(value, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return str(code)[:80] if code is not None else None


def get_ticket(home, timeout):
    """(api_origin, ticket). The ticket is returned to the caller and goes nowhere else."""
    env = dict(os.environ, HERMES_HOME=str(home))
    try:
        done = subprocess.run([hermes_bin(), *_profile_words(home), "gateway", "tickets", "--serve"], input=TICKET_REQUEST,
                              capture_output=True, text=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RoomError("no gateway ticket: timeout")
    except OSError as error:
        raise RoomError(f"no gateway ticket: cannot run hermes ({error.strerror or 'error'})")
    lines = _json_lines(done.stdout)
    for line in lines:
        if line.get("type") == "error":
            raise RoomError(f"no gateway ticket: {_error_code(line) or 'error'}")
    answer = next((line for line in lines if line.get("id") == 1), None)
    if answer is not None and answer.get("ok") is not True:
        raise RoomError(f"no gateway ticket: {_error_code(answer) or 'refused'}")
    hello = next((line for line in lines if line.get("type") == "hello"), None)
    endpoint = hello.get("endpoint") if hello else None
    origin = endpoint.get("api_origin") if isinstance(endpoint, dict) else None
    ticket = answer.get("ticket") if answer else None
    if done.returncode != 0:
        raise RoomError(f"no gateway ticket: exit {done.returncode}")
    if not isinstance(origin, str) or not origin:
        raise RoomError("no gateway ticket: no hello line")
    if not isinstance(ticket, str) or not ticket:
        raise RoomError("no gateway ticket: no reply")
    return origin, ticket


# ---- step 2: the connection -----------------------------------------------------------------

class Connection:
    """A client WebSocket on a socket; every read and write is bounded by the deadline."""

    def __init__(self, sock, deadline):
        self.sock = sock
        self.deadline = deadline
        self.buffer = b""

    def _arm(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise RoomError("gateway call timed out")
        self.sock.settimeout(remaining)

    def _more(self):
        self._arm()
        try:
            chunk = self.sock.recv(65536)
        except (socket.timeout, TimeoutError):
            raise RoomError("gateway call timed out")
        except OSError as error:
            raise ConnectionLost(f"gateway connection failed: {error.strerror or type(error).__name__}")
        if not chunk:
            raise ConnectionLost("gateway closed the connection")
        self.buffer += chunk

    def read(self, count):
        while len(self.buffer) < count:
            self._more()
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def read_head(self):
        while b"\r\n\r\n" not in self.buffer:
            if len(self.buffer) > MAX_HEADERS:
                raise RoomError("gateway answered the upgrade with too long a header")
            self._more()
        head, self.buffer = self.buffer.split(b"\r\n\r\n", 1)
        return head.decode("latin-1")

    def send_all(self, data):
        self._arm()
        try:
            self.sock.sendall(data)
        except (socket.timeout, TimeoutError):
            raise RoomError("gateway call timed out")
        except OSError as error:
            raise ConnectionLost(f"gateway connection failed: {error.strerror or type(error).__name__}")

    def send_frame(self, opcode, payload=b""):
        """One final frame, masked (a client must mask)."""
        mask = os.urandom(4)
        size = len(payload)
        head = bytes([0x80 | opcode])
        if size < 126:
            head += bytes([0x80 | size])
        elif size < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", size)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", size)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload)) if payload else b""
        self.send_all(head + mask + masked)

    def read_frame(self):
        """(fin, opcode, payload)."""
        first, second = self.read(2)
        fin, opcode = bool(first & 0x80), first & 0x0F
        size = second & 0x7F
        if size == 126:
            size = struct.unpack(">H", self.read(2))[0]
        elif size == 127:
            size = struct.unpack(">Q", self.read(8))[0]
        if size > MAX_MESSAGE:
            raise RoomError("gateway frame is over 16 MiB")
        mask = self.read(4) if second & 0x80 else None
        payload = self.read(size) if size else b""
        if mask:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return fin, opcode, payload

    def read_message(self):
        """The next data message as bytes. Pings are answered, pongs skipped, a close is an error."""
        parts, total = [], 0
        while True:
            fin, opcode, payload = self.read_frame()
            if opcode == 0x8:
                raise ConnectionLost("gateway closed the connection before the reply")
            if opcode == 0x9:
                self.send_frame(0xA, payload[:125])
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                if parts:
                    raise RoomError("gateway sent a broken fragmented message")
            elif opcode == 0x0:
                if not parts:
                    raise RoomError("gateway sent a stray continuation frame")
            else:
                raise RoomError("gateway sent an unknown frame")
            total += len(payload)
            if total > MAX_MESSAGE:
                raise RoomError("gateway message is over 16 MiB")
            parts.append(payload)
            if fin:
                return b"".join(parts)

    def close(self):
        try:
            self.sock.settimeout(1.0)
            self.send_frame(0x8, struct.pack(">H", 1000))
        except (RoomError, OSError):
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def dial(origin, ticket, deadline):
    parts = urllib.parse.urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise RoomError("gateway origin is not an http or https address")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise RoomError("gateway origin has an invalid port")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RoomError("gateway call timed out")
    sock = None
    try:
        sock = socket.create_connection((parts.hostname, port), timeout=remaining)
        if parts.scheme == "https":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parts.hostname)
    except (socket.timeout, TimeoutError):
        if sock:
            sock.close()
        raise RoomError("gateway call timed out")
    except OSError as error:
        if sock:
            sock.close()
        raise RoomError(f"cannot connect to the gateway: {error.strerror or type(error).__name__}")
    conn = Connection(sock, deadline)
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        host = parts.hostname if ":" not in parts.hostname else f"[{parts.hostname}]"
        if parts.port:
            host = f"{host}:{parts.port}"
        request = ("GET /api/ws HTTP/1.1\r\n"
                   f"Host: {host}\r\n"
                   "Upgrade: websocket\r\n"
                   "Connection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\n"
                   "Sec-WebSocket-Version: 13\r\n"
                   f"Sec-WebSocket-Protocol: {PROTOCOL}, hermes-gateway-ticket.{ticket}\r\n\r\n")
        conn.send_all(request.encode("latin-1"))
        head = conn.read_head().split("\r\n")
        status = head[0].split(" ", 2)
        code = int(status[1]) if len(status) > 1 and status[1].isdigit() else None
        if code != 101:
            raise RoomError(f"gateway refused the upgrade: status {code if code is not None else 'unknown'}", code=code)
        headers = {}
        for line in head[1:]:
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
        expected = base64.b64encode(hashlib.sha1((key + GUID).encode("ascii")).digest()).decode("ascii")
        if headers.get("sec-websocket-accept") != expected:
            raise RoomError("gateway upgrade has a wrong Sec-WebSocket-Accept")
    except BaseException:
        conn.close()
        raise
    return conn


# ---- steps 3 to 5: requests and replies ------------------------------------------------------

class Session:
    """Calls on one connection (contract 12.11.2). The connection is dialled at the first call. `ticket` is
    (api_origin, ticket) from the caller or None; it is used for the first dial only (a ticket is single-use),
    and when that dial fails one ticket from the CLI is taken instead. A connection that fails inside a call is
    dialled again with a new CLI ticket and the call is repeated once; a JSON-RPC error answer never is."""

    def __init__(self, home, timeout=30.0, ticket=None):
        self.home = home
        self.timeout = timeout
        self._given = ticket if (isinstance(ticket, (tuple, list)) and len(ticket) == 2
                                 and all(isinstance(part, str) and part for part in ticket)) else None
        self._conn = None
        self._secret = None
        self._next_id = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __repr__(self):
        return f"Session(home={str(self.home)!r})"

    def close(self):
        conn, self._conn, self._secret = self._conn, None, None
        if conn is not None:
            conn.close()

    def _remaining(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RoomError("gateway call timed out")
        return remaining

    def _dial(self, origin, ticket, deadline):
        try:
            return dial(origin, ticket, deadline)
        except ConnectionLost as error:          # a failed upgrade is a failed dial, not a lost connection
            raise RoomError(str(error))

    def _connect(self, deadline, fresh):
        """The open connection, dialled when there is none. `fresh`: take a ticket from the CLI."""
        if self._conn is not None:
            self._conn.deadline = deadline
            return self._conn
        given, self._given = (None, None) if fresh else (self._given, None)
        conn = secret = None
        if given is not None:
            try:
                conn = self._dial(given[0], given[1], deadline)
                secret = given[1]
            except RoomError:
                conn = None                      # the given ticket failed: one CLI ticket, below
        if conn is None:
            origin, ticket = get_ticket(self.home, self._remaining(deadline))
            conn = self._dial(origin, ticket, deadline)
            secret = ticket
        self._conn, self._secret = conn, secret
        return conn

    def _request(self, conn, method, params):
        self._next_id += 1
        ident = self._next_id
        request = {"jsonrpc": "2.0", "id": ident, "method": method, "params": params}
        conn.send_frame(0x1, json.dumps(request, separators=(",", ":")).encode("utf-8"))
        while True:
            try:
                frame = json.loads(conn.read_message().decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if isinstance(frame, dict) and frame.get("id") == ident and ("result" in frame or "error" in frame):
                return frame

    def call(self, method, params):
        """The JSON-RPC result of `method`; a RoomError for every failure."""
        deadline = time.monotonic() + self.timeout
        frame = None
        for attempt in (0, 1):
            conn = self._connect(deadline, fresh=attempt == 1)
            try:
                frame = self._request(conn, method, params)
                break
            except ConnectionLost:
                self.close()
                if attempt == 1:
                    raise
            except BaseException:
                self.close()                     # a timeout or a broken stream: the connection is not reusable
                raise
        secret = self._secret
        error = frame.get("error")
        if error is not None:
            if not isinstance(error, dict):
                raise RoomError(self._scrub(str(error), secret)[:300])
            data = error.get("data")
            reason = data.get("reason") if isinstance(data, dict) else None
            raise RoomError(self._scrub(str(error.get("message") or "gateway error"), secret)[:300],
                            code=error.get("code"), reason=reason if isinstance(reason, str) else None)
        result = frame.get("result")
        return result if isinstance(result, dict) else {}

    @staticmethod
    def _scrub(text, secret):
        return text.replace(secret, "***") if secret else text


def call(home, method, params, timeout=30.0):
    """The JSON-RPC result of `method`; a RoomError for every failure. One Session, one call."""
    with Session(home, timeout=timeout) as session:
        return session.call(method, params)
