"""Tests for scripts/room_client.py (contract section 12.2).

A fake gateway runs in this process: a socket server on 127.0.0.1 that does the WebSocket upgrade,
checks the two subprotocols, the ticket and the mask bit, and answers from a table (FakeGateway,
reused by tests/test_ideas.py). The ticket comes from the fake `hermes` of tests/fixtures/projects/
(`gateway tickets --serve`). Nothing leaves 127.0.0.1; no real hermes, no real gateway, no real home.
"""

import base64
import hashlib
import importlib.util
import json
import os
import shutil
import socket
import socketserver
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "room_client.py"
FIX = ROOT / "tests" / "fixtures" / "projects"
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
TICKET = "tkt-SECRET-0123456789abcdef"


def load_module():
    spec = importlib.util.spec_from_file_location("room_client_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True   # no __pycache__ next to the source
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


def server_frame(opcode, payload=b"", fin=True):
    """One unmasked frame, as a server sends it."""
    head = bytes([(0x80 if fin else 0) | opcode])
    size = len(payload)
    if size < 126:
        head += bytes([size])
    elif size < 65536:
        head += bytes([126]) + struct.pack(">H", size)
    else:
        head += bytes([127]) + struct.pack(">Q", size)
    return head + payload


class GatewayError(Exception):
    def __init__(self, code, message, reason=None):
        super().__init__(message)
        self.code, self.message, self.reason = code, message, reason


class _Handler(socketserver.BaseRequestHandler):
    def read(self, count):
        data = b""
        while len(data) < count:
            chunk = self.request.recv(count - len(data))
            if not chunk:
                raise EOFError
            data += chunk
        return data

    def frame(self):
        """(opcode, payload, masked) of the next client frame."""
        first, second = self.read(2)
        size = second & 0x7F
        if size == 126:
            size = struct.unpack(">H", self.read(2))[0]
        elif size == 127:
            size = struct.unpack(">Q", self.read(8))[0]
        mask = self.read(4) if second & 0x80 else None
        payload = self.read(size)
        if mask:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return first & 0x0F, payload, bool(second & 0x80)

    def handle(self):
        gateway = self.server.gateway
        self.request.settimeout(10)
        try:
            raw = b""
            while b"\r\n\r\n" not in raw:
                chunk = self.request.recv(4096)
                if not chunk:
                    return
                raw += chunk
            lines = raw.split(b"\r\n\r\n")[0].decode("latin-1").split("\r\n")
            headers = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:])}
            gateway.upgrades.append({"request_line": lines[0], "headers": headers})
            protocols = [p.strip() for p in headers.get("sec-websocket-protocol", "").split(",")]
            good = (lines[0].startswith("GET /api/ws ") and headers.get("upgrade", "").lower() == "websocket"
                    and headers.get("sec-websocket-version") == "13"
                    and protocols == ["hermes-gateway-v1", f"hermes-gateway-ticket.{gateway.ticket}"])
            if gateway.upgrade_status != 101 or not good:
                status = gateway.upgrade_status if gateway.upgrade_status != 101 else 401
                self.request.sendall(f"HTTP/1.1 {status} No\r\nContent-Length: 0\r\n\r\n".encode())
                return
            accept = base64.b64encode(hashlib.sha1((headers["sec-websocket-key"] + GUID).encode()).digest()).decode()
            if gateway.wrong_accept:
                accept = "AAAAAAAAAAAAAAAAAAAAAAAAAAA="
            self.request.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                                  f"Sec-WebSocket-Accept: {accept}\r\n"
                                  "Sec-WebSocket-Protocol: hermes-gateway-v1\r\n\r\n").encode())
            opcode, payload, masked = self.frame()
            gateway.masked.append(masked)
            request = json.loads(payload.decode("utf-8"))
            gateway.requests.append(request)
            gateway.respond(self, request)
            while True:                       # until the client closes; record what it sends
                opcode, payload, masked = self.frame()
                gateway.later.append(opcode)
                if opcode == 8:
                    break
        except (EOFError, OSError, ValueError):
            pass

    def send(self, data):
        self.request.sendall(data)

    def send_json(self, value):
        self.send(server_frame(1, json.dumps(value).encode()))


class FakeGateway:
    """The gateway of the tests: `table` maps a method to a function(params) -> result (it raises
    GatewayError for an error reply). `respond` may be replaced to write any frames."""

    def __init__(self, ticket=TICKET):
        self.ticket = ticket
        self.table = {}
        self.requests, self.masked, self.upgrades, self.later = [], [], [], []
        self.upgrade_status = 101
        self.wrong_accept = False
        self.lock = threading.Lock()
        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        self.server.gateway = self
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def respond(self, conn, request):
        handler = self.table.get(request["method"])
        if handler is None:
            conn.send_json({"jsonrpc": "2.0", "id": request["id"],
                            "error": {"code": -32601, "message": f"unknown method {request['method']}"}})
            return
        try:
            with self.lock:
                result = handler(request["params"])
        except GatewayError as error:
            data = {"reason": error.reason} if error.reason else {}
            conn.send_json({"jsonrpc": "2.0", "id": request["id"],
                            "error": {"code": error.code, "message": error.message, "data": data}})
            return
        conn.send_json({"jsonrpc": "2.0", "id": request["id"], "result": result})


class Base(unittest.TestCase):
    def setUp(self):
        (FIX / "hermes").chmod(0o755)
        self.tmp = Path(tempfile.mkdtemp(prefix="room-client-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "hermes-home"
        self.home.mkdir()
        self.log = self.tmp / "hermes.log"
        self.gateway = FakeGateway()
        self.addCleanup(self.gateway.stop)
        env = {"ISSUE_FLOW_HERMES_BIN": str(FIX / "hermes"), "FAKE_HERMES_STATE": str(self.tmp / "state.json"),
               "FAKE_HERMES_LOG": str(self.log), "FAKE_GATEWAY_ORIGIN": self.gateway.origin,
               "FAKE_GATEWAY_TICKET": TICKET}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("FAKE_TICKET_MODE", None)
        self.rc = load_module()

    def reply(self, conn, request, result):
        conn.send_json({"jsonrpc": "2.0", "id": request["id"], "result": result})


class CallTests(Base):
    def test_result_and_request_shape(self):
        self.gateway.table["groups.capabilities"] = lambda params: {"driver": True, "seatable_profiles": ["if-pm"]}
        result = self.rc.call(self.home, "groups.capabilities", {"x": 1})
        self.assertEqual(result, {"driver": True, "seatable_profiles": ["if-pm"]})
        self.assertEqual(self.gateway.requests,
                         [{"jsonrpc": "2.0", "id": 1, "method": "groups.capabilities", "params": {"x": 1}}])
        self.assertEqual(self.gateway.masked, [True])
        upgrade = self.gateway.upgrades[0]
        self.assertEqual(upgrade["headers"]["sec-websocket-protocol"],
                         f"hermes-gateway-v1, hermes-gateway-ticket.{TICKET}")
        self.assertEqual(upgrade["headers"]["sec-websocket-version"], "13")
        self.assertEqual(len(base64.b64decode(upgrade["headers"]["sec-websocket-key"])), 16)

    def test_ticket_call_arguments_and_home(self):
        self.gateway.table["m"] = lambda params: {}
        self.rc.call(self.home, "m", {})
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(calls, [{"argv": ["gateway", "tickets", "--serve"], "home": str(self.home)}])

    def test_one_ticket_for_each_call_and_close_frame_sent(self):
        self.gateway.table["m"] = lambda params: {"n": 1}
        self.rc.call(self.home, "m", {})
        self.rc.call(self.home, "m", {})
        self.assertEqual(len(self.log.read_text().splitlines()), 2)
        self.assertEqual(len(self.gateway.upgrades), 2)
        deadline = __import__("time").time() + 3
        while len(self.gateway.later) < 2 and __import__("time").time() < deadline:
            __import__("time").sleep(0.02)
        self.assertEqual(self.gateway.later, [8, 8])

    def test_error_reply(self):
        def refuse(params):
            raise GatewayError(4118, "hosted room not found", "room_not_found")
        self.gateway.table["groups.state"] = refuse
        with self.assertRaises(self.rc.RoomError) as caught:
            self.rc.call(self.home, "groups.state", {"room_id": "r"})
        self.assertEqual(str(caught.exception), "hosted room not found")
        self.assertEqual(caught.exception.code, 4118)
        self.assertEqual(caught.exception.reason, "room_not_found")

    def test_error_reply_without_reason(self):
        def refuse(params):
            raise GatewayError(-32602, "bad params")
        self.gateway.table["m"] = refuse
        with self.assertRaises(self.rc.RoomError) as caught:
            self.rc.call(self.home, "m", {})
        self.assertEqual((caught.exception.code, caught.exception.reason), (-32602, None))

    def test_event_frames_before_the_reply_are_skipped(self):
        def respond(conn, request):
            conn.send_json({"jsonrpc": "2.0", "method": "event", "params": {"seq": 1}})
            conn.send_json({"jsonrpc": "2.0", "id": 7, "result": {"other": True}})
            conn.send_json({"type": "event", "kind": "x"})
            self.reply(conn, request, {"ok": 1})
        self.gateway.respond = respond
        self.assertEqual(self.rc.call(self.home, "m", {}), {"ok": 1})

    def test_fragmented_reply(self):
        def respond(conn, request):
            text = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"text": "é" * 40}}).encode()
            a, b, c = text[:10], text[10:33], text[33:]    # may cut a UTF-8 character in two
            conn.send(server_frame(1, a, fin=False) + server_frame(0, b, fin=False) + server_frame(0, c))
        self.gateway.respond = respond
        self.assertEqual(self.rc.call(self.home, "m", {}), {"text": "é" * 40})

    def test_ping_between_fragments_is_answered(self):
        def respond(conn, request):
            text = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"a": 1}}).encode()
            conn.send(server_frame(9, b"hi"))
            conn.send(server_frame(1, text[:8], fin=False))
            conn.send(server_frame(9, b"again"))
            conn.send(server_frame(10, b"unasked pong"))
            conn.send(server_frame(0, text[8:]))
        self.gateway.respond = respond
        self.assertEqual(self.rc.call(self.home, "m", {}), {"a": 1})
        deadline = __import__("time").time() + 3
        while self.gateway.later.count(10) < 2 and __import__("time").time() < deadline:
            __import__("time").sleep(0.02)
        self.assertEqual(self.gateway.later.count(10), 2)

    def test_ping_before_the_reply(self):
        def respond(conn, request):
            conn.send(server_frame(9, b"are you there"))
            self.reply(conn, request, {"after": "ping"})
        self.gateway.respond = respond
        self.assertEqual(self.rc.call(self.home, "m", {}), {"after": "ping"})

    def test_long_replies(self):
        for size in (126, 200, 65535, 65536, 300000):
            with self.subTest(size=size):
                text = "x" * size
                self.gateway.table["m"] = lambda params, text=text: {"text": text}
                self.assertEqual(self.rc.call(self.home, "m", {}), {"text": text})

    def test_long_request_is_sent_masked(self):
        seen = []
        self.gateway.table["m"] = lambda params: seen.append(params) or {}
        self.rc.call(self.home, "m", {"text": "y" * 70000})
        self.assertEqual(seen, [{"text": "y" * 70000}])
        self.assertEqual(self.gateway.masked, [True])

    def test_wrong_accept_header(self):
        self.gateway.wrong_accept = True
        with self.assertRaises(self.rc.RoomError) as caught:
            self.rc.call(self.home, "m", {})
        self.assertIn("Sec-WebSocket-Accept", str(caught.exception))
        self.assertEqual(self.gateway.requests, [])

    def test_upgrade_refused_names_the_status(self):
        self.gateway.upgrade_status = 403
        with self.assertRaises(self.rc.RoomError) as caught:
            self.rc.call(self.home, "m", {})
        self.assertIn("403", str(caught.exception))
        self.assertEqual(caught.exception.code, 403)

    def test_wrong_ticket_is_refused_by_the_gateway(self):
        self.gateway.ticket = "another"
        with self.assertRaises(self.rc.RoomError) as caught:
            self.rc.call(self.home, "m", {})
        self.assertIn("401", str(caught.exception))

    def test_close_before_the_reply(self):
        self.gateway.respond = lambda conn, request: conn.send(server_frame(8, struct.pack(">H", 1001)))
        with self.assertRaises(self.rc.RoomError) as caught:
            self.rc.call(self.home, "m", {})
        self.assertIn("closed", str(caught.exception))

    def test_end_of_stream_before_the_reply(self):
        self.gateway.respond = lambda conn, request: conn.request.shutdown(socket.SHUT_RDWR)
        with self.assertRaises(self.rc.RoomError):
            self.rc.call(self.home, "m", {})

    def test_message_over_16_mib(self):
        def respond(conn, request):
            conn.send(server_frame(1, b"x" * 1000, fin=False))
            head = bytes([0, 127]) + struct.pack(">Q", 16 * 1024 * 1024 + 1)   # a frame header only
            conn.send(head)
        self.gateway.respond = respond
        with self.assertRaises(self.rc.RoomError) as caught:
            self.rc.call(self.home, "m", {})
        self.assertIn("16 MiB", str(caught.exception))

    def test_fragments_add_up_over_16_mib(self):
        self.rc.MAX_MESSAGE = 3000
        def respond(conn, request):
            conn.send(server_frame(1, b"x" * 2000, fin=False) + server_frame(0, b"x" * 2000))
        self.gateway.respond = respond
        with self.assertRaises(self.rc.RoomError) as caught:
            self.rc.call(self.home, "m", {})
        self.assertIn("16 MiB", str(caught.exception))

    def test_timeout(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.gateway.respond = lambda conn, request: release.wait(5)
        started = __import__("time").monotonic()
        with self.assertRaises(self.rc.RoomError) as caught:
            self.rc.call(self.home, "m", {}, timeout=0.5)
        self.assertLess(__import__("time").monotonic() - started, 3)
        self.assertIn("timed out", str(caught.exception))

    def test_nothing_listening(self):
        port = self.gateway.server.server_address[1]
        self.gateway.stop()
        with self.assertRaises(self.rc.RoomError):
            self.rc.call(self.home, "m", {}, timeout=3)
        self.assertEqual(port, self.gateway.server.server_address[1])

    def test_https_origin_uses_tls(self):
        # the fake server speaks no TLS: the handshake fails and is a RoomError, not a hang or a crash
        with mock.patch.dict(os.environ, {"FAKE_GATEWAY_ORIGIN": self.gateway.origin.replace("http", "https")}):
            with self.assertRaises(self.rc.RoomError) as caught:
                self.rc.call(self.home, "m", {}, timeout=3)
        self.assertNotIn(TICKET, str(caught.exception))

    def test_bad_origin(self):
        with mock.patch.dict(os.environ, {"FAKE_GATEWAY_ORIGIN": "ftp://127.0.0.1:1"}):
            with self.assertRaises(self.rc.RoomError):
                self.rc.call(self.home, "m", {})


class TicketTests(Base):
    def refused(self, mode, text):
        with mock.patch.dict(os.environ, {"FAKE_TICKET_MODE": mode}):
            with self.assertRaises(self.rc.RoomError) as caught:
                self.rc.call(self.home, "m", {}, timeout=5)
        self.assertTrue(str(caught.exception).startswith("no gateway ticket: "), str(caught.exception))
        self.assertIn(text, str(caught.exception))
        self.assertEqual(self.gateway.upgrades, [])
        return str(caught.exception)

    def test_refusal(self):
        self.refused("refuse", "forbidden")

    def test_no_gateway(self):
        self.refused("noserver", "no_gateway")

    def test_no_hello(self):
        self.refused("nohello", "hello")

    def test_no_ticket_line(self):
        self.refused("noreply", "no reply")

    def test_hermes_missing(self):
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_HERMES_BIN": str(self.tmp / "nope")}):
            with self.assertRaises(self.rc.RoomError) as caught:
                self.rc.call(self.home, "m", {})
        self.assertTrue(str(caught.exception).startswith("no gateway ticket: "))

    def test_ticket_call_is_bounded_by_the_timeout(self):
        with mock.patch.dict(os.environ, {"FAKE_TICKET_MODE": "hang"}):
            with self.assertRaises(self.rc.RoomError) as caught:
                self.rc.call(self.home, "m", {}, timeout=0.5)
        self.assertIn("timeout", str(caught.exception))


class SecretTests(Base):
    def assert_no_secret(self, error):
        text = " ".join([str(error), repr(error), repr(error.args), error.code and str(error.code) or "",
                         error.reason or ""])
        self.assertNotIn(TICKET, text)
        self.assertNotIn("SECRET", text)

    def test_ticket_is_in_no_exception(self):
        cases = []

        def run(setup=None, **kw):
            with mock.patch.dict(os.environ, kw.pop("env", {})):
                try:
                    if setup:
                        setup()
                    self.rc.call(self.home, "m", {}, timeout=kw.get("timeout", 5))
                except self.rc.RoomError as error:
                    cases.append(error)
                    return
            self.fail("no RoomError")

        def error_reply(params):
            raise GatewayError(1, f"echo of the ticket {TICKET}", f"r-{TICKET}"[:3])
        self.gateway.table["m"] = error_reply
        run()                                                   # the gateway echoes the ticket
        self.gateway.wrong_accept = True
        run()
        self.gateway.wrong_accept = False
        self.gateway.upgrade_status = 500
        run()
        self.gateway.upgrade_status = 101
        run(env={"FAKE_GATEWAY_ORIGIN": "http://127.0.0.1:1"})   # connection refused
        self.gateway.respond = lambda conn, request: conn.send(server_frame(8))
        run()
        release = threading.Event()
        self.addCleanup(release.set)
        self.gateway.respond = lambda conn, request: release.wait(5)
        run(timeout=0.4)
        self.assertEqual(len(cases), 6)
        for error in cases:
            self.assert_no_secret(error)

    def test_ticket_is_not_printed_or_logged(self):
        self.gateway.table["m"] = lambda params: {}
        import contextlib, io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.rc.call(self.home, "m", {})
        self.assertEqual(out.getvalue() + err.getvalue(), "")
        self.assertNotIn(TICKET, self.log.read_text())


if __name__ == "__main__":
    unittest.main()
