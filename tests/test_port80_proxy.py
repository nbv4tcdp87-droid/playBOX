from __future__ import annotations

import http.client
import importlib.machinery
import importlib.util
import io
import os
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


PROXY_PATH = Path(__file__).resolve().parents[1] / "deploy" / "playbox-port80-proxy"


def load_proxy_module():
    loader = importlib.machinery.SourceFileLoader("port80_proxy", str(PROXY_PATH))
    spec = importlib.util.spec_from_loader("port80_proxy", loader)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load port 80 proxy module.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeResponse:
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks

    def read1(self, _size: int) -> bytes:
        if not self.chunks:
            return b""
        return self.chunks.pop(0)


class FakeWriter:
    def __init__(self) -> None:
        self.data = bytearray()
        self.flushes = 0

    def write(self, chunk: bytes) -> None:
        self.data.extend(chunk)

    def flush(self) -> None:
        self.flushes += 1


class Port80ProxyTest(unittest.TestCase):
    def test_target_path_preserves_sse_path(self) -> None:
        proxy = load_proxy_module()
        handler = object.__new__(proxy.ProxyHandler)
        handler.command = "GET"
        handler.path = "/player/events"

        self.assertEqual(handler.target_path(), "/player/events")

    def test_stream_response_flushes_each_chunk(self) -> None:
        proxy = load_proxy_module()
        handler = object.__new__(proxy.ProxyHandler)
        handler.wfile = FakeWriter()

        handler.stream_response(FakeResponse([b"data: one\n\n", b"data: two\n\n"]))

        self.assertEqual(handler.wfile.data, b"data: one\n\ndata: two\n\n")
        self.assertEqual(handler.wfile.flushes, 2)


class UpstreamRecorder:
    """A stand-in for the setup server: records what it receives and answers as told."""

    def __init__(self, answer: tuple[int, bytes] = (200, b'{"ok": true}'), read_body: bool = True) -> None:
        recorder = self
        self.answer = answer
        self.read_body = read_body
        self.requests: list[dict[str, object]] = []
        self.finished = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length) if recorder.read_body and length else b""
                recorder.requests.append(
                    {"method": self.command, "path": self.path, "headers": dict(self.headers), "body": body}
                )
                recorder.finished.set()  # it has stopped reading; the answer below may find nobody there
                status, payload = recorder.answer
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # Linux refuses the write at once when the other side has gone; macOS often lets it through

            do_GET = do_POST = do_PUT = handle_any

            def log_message(self, *_args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class ProxyThroughSocketsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.proxy_module = load_proxy_module()
        self.proxy_module.ProxyHandler.log_message = lambda *_args, **_kwargs: None  # type: ignore[assignment]
        self.to_close: list[object] = []

    def tearDown(self) -> None:
        for item in self.to_close:
            item.close()  # type: ignore[attr-defined]

    def start(self, upstream: UpstreamRecorder) -> int:
        self.to_close.append(upstream)
        server = self.proxy_module.ProxyServer(("127.0.0.1", 0), self.proxy_module.ProxyHandler)
        server.target_host = "127.0.0.1"
        server.target_port = upstream.port
        threading.Thread(target=server.serve_forever, daemon=True).start()

        class Closer:
            def close(self_inner) -> None:
                server.shutdown()
                server.server_close()

        self.to_close.append(Closer())
        return server.server_address[1]

    def test_put_reaches_the_setup_server_whole_with_its_headers(self) -> None:
        # The upload tab sends each game or video as one PUT; the proxy used to answer it "501".
        upstream = UpstreamRecorder()
        port = self.start(upstream)
        body = os.urandom(300 * 1024)
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        connection.request(
            "PUT", "/tv/upload?kind=video&name=film.mkv", body=body, headers={"X-CSRF-Token": "abc123"}
        )
        response = connection.getresponse()

        self.assertEqual(response.status, 200)
        self.assertEqual(response.read(), b'{"ok": true}')
        seen = upstream.requests[0]
        self.assertEqual(seen["method"], "PUT")
        self.assertEqual(seen["path"], "/tv/upload?kind=video&name=film.mkv")
        self.assertEqual(seen["body"], body)
        self.assertEqual(seen["headers"]["X-CSRF-Token"], "abc123")  # type: ignore[index]
        self.assertEqual(seen["headers"]["Content-Length"], str(len(body)))  # type: ignore[index]

    def test_put_without_a_length_is_refused(self) -> None:
        upstream = UpstreamRecorder()
        port = self.start(upstream)
        with socket.create_connection(("127.0.0.1", port), timeout=10) as client:
            client.sendall(b"PUT /tv/upload HTTP/1.0\r\n\r\n")
            reply = client.recv(4096)

        self.assertTrue(reply.startswith(b"HTTP/1.0 411"), reply)
        self.assertEqual(upstream.requests, [])

    def test_an_early_answer_from_the_setup_server_still_reaches_the_browser(self) -> None:
        # Too big, wrong token ...: the setup server may answer without reading the body.
        upstream = UpstreamRecorder(answer=(413, b'{"ok": false}'), read_body=False)
        port = self.start(upstream)
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        connection.request("PUT", "/tv/upload?kind=video&name=big.mkv", body=os.urandom(3 * 1024 * 1024))
        response = connection.getresponse()

        self.assertEqual(response.status, 413)
        self.assertEqual(response.read(), b'{"ok": false}')

    def test_a_browser_that_stops_early_does_not_leave_the_setup_server_waiting(self) -> None:
        upstream = UpstreamRecorder()
        port = self.start(upstream)
        with socket.create_connection(("127.0.0.1", port), timeout=10) as client:
            client.sendall(
                b"PUT /tv/upload?kind=video&name=film.mkv HTTP/1.0\r\nContent-Length: 1048576\r\n\r\n" + b"x" * 100_000
            )
        # The browser has gone; the proxy drops its connection to the setup server, which stops reading.
        self.assertTrue(upstream.finished.wait(10), "the setup server was left waiting for the rest of the file")
        self.assertLess(len(upstream.requests[0]["body"]), 1048576)  # type: ignore[arg-type]

    def test_get_and_post_are_still_forwarded(self) -> None:
        upstream = UpstreamRecorder()
        port = self.start(upstream)
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        connection.request("GET", "/status")
        self.assertEqual(connection.getresponse().read(), b'{"ok": true}')
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        connection.request("POST", "/settings/tv", body=b"games_enabled=0")
        self.assertEqual(connection.getresponse().status, 200)

        self.assertEqual([item["method"] for item in upstream.requests], ["GET", "POST"])
        self.assertEqual(upstream.requests[1]["body"], b"games_enabled=0")


class UploadBodyTest(unittest.TestCase):
    def test_the_body_is_handed_on_in_pieces_never_whole(self) -> None:
        proxy = load_proxy_module()
        handler = object.__new__(proxy.ProxyHandler)
        payload = os.urandom(proxy.UPLOAD_CHUNK_BYTES * 2 + 123)
        handler.rfile = io.BytesIO(payload)

        chunks = list(handler.iter_body(len(payload)))

        self.assertEqual(b"".join(chunks), payload)
        self.assertTrue(all(len(chunk) <= proxy.UPLOAD_CHUNK_BYTES for chunk in chunks))
        self.assertEqual(len(chunks), 3)
        self.assertEqual(handler.upload_remaining, 0)

    def test_a_short_body_raises_so_the_setup_server_is_told(self) -> None:
        proxy = load_proxy_module()
        handler = object.__new__(proxy.ProxyHandler)
        handler.rfile = io.BytesIO(b"only this much")

        with self.assertRaises(ConnectionResetError):
            list(handler.iter_body(1000))
        self.assertTrue(handler.upload_aborted)

    def test_request_length_must_be_a_whole_number(self) -> None:
        proxy = load_proxy_module()
        handler = object.__new__(proxy.ProxyHandler)

        class Headers(dict):
            def get(self, key, default=None):  # type: ignore[override]
                return super().get(key, default)

        for raw, expected in (("0", 0), ("5120", 5120), ("-1", None), ("abc", None), (None, None)):
            handler.headers = Headers({} if raw is None else {"Content-Length": raw})  # type: ignore[assignment]
            self.assertEqual(handler.request_length(), expected, raw)


if __name__ == "__main__":
    unittest.main()
