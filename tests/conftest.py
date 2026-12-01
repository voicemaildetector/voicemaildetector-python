"""Stand-ins for the API, speaking its wire format. They decide by loudness: a byte above LOUD
means a machine. REST and the stream run on separate ports, so each test points a client at one."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from websockets.sync.server import serve

KEY = "vd_test_key"
LOUD = 0x40


def loud(n: int) -> bytes:
    return bytes([LOUD + 0x20]) * n


def quiet(n: int) -> bytes:
    return bytes([0x10]) * n


class Seen:
    def __init__(self) -> None:
        self.user_agents: list[str] = []
        self.queries: list[str] = []
        self.frames: list[int] = []
        self.ends = 0


@pytest.fixture
def rest():
    seen = Seen()
    refuse = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _fail(self, status, error, message):
            body = json.dumps({"error": error, "message": message}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            url = urlparse(self.path)
            seen.user_agents.append(self.headers.get("User-Agent"))
            seen.queries.append(url.query)
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.headers.get("Authorization") != f"Bearer {KEY}":
                return self._fail(401, "unauthorized", "invalid API key")
            if refuse:
                return self._fail(refuse["status"], refuse["error"], refuse["message"])
            if not body:
                return self._fail(400, "bad_audio", "no audio")
            verdict = "machine" if any(b > LOUD for b in body) else "human"
            out = json.dumps({"verdict": verdict, "results": [{"verdict": verdict, "stage": "decision", "at_ms": 3250}], "audio_ms": 3250}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.seen = seen
    server.refuse = refuse
    server.url = f"http://127.0.0.1:{server.server_address[1]}"
    yield server
    server.shutdown()


@pytest.fixture
def stream_api():
    seen = Seen()
    refuse = {}

    def process_request(connection, request):
        url = urlparse(request.path)
        seen.user_agents.append(request.headers.get_all("User-Agent"))
        seen.queries.append(url.query)
        reject = lambda status, error, message: connection.respond(status, json.dumps({"error": error, "message": message}))
        if request.headers.get("Authorization") != f"Bearer {KEY}":
            return reject(401, "unauthorized", "invalid API key")
        if refuse:
            return reject(refuse["status"], refuse["error"], refuse["message"])
        if "encoding" not in parse_qs(url.query):
            return reject(400, "bad_request", "streams need ?encoding=pcm16, mulaw or alaw")
        return None

    def handler(ws):
        query = parse_qs(urlparse(ws.request.path).query)
        limit = int(query.get("decision_timeout_ms", ["2500"])[0])
        ws.send(json.dumps({"type": "ready"}))
        heard = 0

        def decide(verdict, reason):
            ws.send(json.dumps({"type": "result", "verdict": verdict, "stage": "decision", "at_ms": heard}))
            ws.send(json.dumps({"type": "done", "audio_ms": heard}))
            ws.close(1000, reason)

        for message in ws:
            if isinstance(message, str):
                if json.loads(message).get("type") == "end":
                    seen.ends += 1
                    return decide("unknown", "end of audio")
                continue
            seen.frames.append(len(message))
            if query.get("drop") == ["1"]:
                ws.socket.shutdown(socket.SHUT_RDWR)  # drop the TCP connection without a close frame
                ws.socket.close()
                return
            heard += len(message) // 8
            if any(b > LOUD for b in message):
                return decide("machine", "verdict given")
            if heard >= limit:
                return decide("human", "verdict given")

    server = serve(handler, "127.0.0.1", 0, process_request=process_request, compression=None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.seen = seen
    server.refuse = refuse
    server.url = f"http://127.0.0.1:{server.socket.getsockname()[1]}"
    yield server
    server.shutdown()
