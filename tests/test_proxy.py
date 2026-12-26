"""Tests for proxy.py against a stub upstream.

The stub is deliberately honest about framing: streamed responses are written
with REAL chunked transfer-encoding on the wire (hex length / CRLF / data /
CRLF, terminal 0-chunk), so the proxy's de-chunk -> re-chunk path is what's
actually exercised — not a Content-Length shortcut a real Ollama never takes.

Every client call carries a timeout so a framing bug fails the test instead
of hanging it.
"""

import contextlib
import http.client
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

# Flat layout: proxy.py lives at the repo root, one level up from tests/.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proxy import LoggingProxy, _extract_usage, _usage_from_obj  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers: free ports, stub upstream, proxy lifecycle, test client
# ---------------------------------------------------------------------------


def free_port():
    """Ephemeral port via bind-0; freed immediately, reused by the caller."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def chunked_responder(
    pieces, content_type="application/x-ndjson", delay_before_body=0.0
):
    """Responder that streams `pieces` with hand-written chunked framing."""

    def respond(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        if delay_before_body:
            time.sleep(delay_before_body)  # simulate prefill before token 1
        for piece in pieces:
            handler.wfile.write(f"{len(piece):X}\r\n".encode("ascii"))
            handler.wfile.write(piece)
            handler.wfile.write(b"\r\n")
            handler.wfile.flush()
        handler.wfile.write(b"0\r\n\r\n")
        handler.wfile.flush()

    return respond


def content_length_responder(body, content_type="application/json"):
    """Responder for the non-streaming shape: plain Content-Length body."""

    def respond(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    return respond


@contextlib.contextmanager
def stub_upstream(responder):
    """Canned-response upstream on an ephemeral port.

    Yields (port, received): `received` collects one dict per request —
    method, path, headers, raw body, plus the client (host, port) the request
    arrived on — so tests can assert what the proxy actually sent upstream
    AND how many distinct upstream TCP connections carried it (same source
    port == same connection).
    """
    received = []

    class StubHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            pass

        def _serve(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            received.append(
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": dict(self.headers),
                    "body": body,
                    "client": self.client_address,
                }
            )
            responder(self)

        do_GET = _serve
        do_POST = _serve
        do_HEAD = _serve

    class StubServer(ThreadingHTTPServer):
        # A cancelled proxy resets its upstream connection on purpose. The reset
        # reaches this server whenever its handler is still reading or writing,
        # and is not an error that escaped the proxy.
        def handle_error(self, request, client_address):
            if not isinstance(
                sys.exc_info()[1], (ConnectionResetError, BrokenPipeError)
            ):
                super().handle_error(request, client_address)

    server = StubServer(("127.0.0.1", 0), StubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1], received
    finally:
        server.shutdown()
        server.server_close()


@contextlib.contextmanager
def proxy_for(upstream_port, extra_headers=None):
    proxy = LoggingProxy(
        f"http://127.0.0.1:{upstream_port}", free_port(), extra_headers=extra_headers
    )
    proxy.start()
    try:
        yield proxy
    finally:
        proxy.stop()


def call(
    proxy,
    method="POST",
    path="/api/chat",
    body=b'{"model":"m","messages":[]}',
    headers=None,
    timeout=5,
):
    """One request through the proxy; http.client de-chunks the reply body."""
    conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=timeout)
    try:
        conn.request(
            method,
            path,
            body=body,
            headers=headers
            if headers is not None
            else {"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


# Canned native /api/chat NDJSON stream; final done=true line carries counts.
NDJSON_LINES = [
    b'{"model":"m","message":{"role":"assistant","content":"He"},"done":false}\n',
    b'{"model":"m","message":{"role":"assistant","content":"llo"},"done":false}\n',
    b'{"model":"m","done":true,"prompt_eval_count":11,"eval_count":42,"eval_duration":2000000000}\n',
]
NDJSON_BODY = b"".join(NDJSON_LINES)


# ---------------------------------------------------------------------------
# 1. Chunked native NDJSON stream: byte-identical body, counts accumulate
# ---------------------------------------------------------------------------


def test_native_ndjson_chunked_stream():
    with stub_upstream(chunked_responder(NDJSON_LINES)) as (port, _):
        with proxy_for(port) as proxy:
            status, body = call(proxy, path="/api/chat")
            assert status == 200
            assert body == NDJSON_BODY  # byte-identical payload
            snap = proxy.metrics.snapshot()
            assert snap["calls"] == 1
            assert snap["prompt_tokens"] == 11
            assert snap["completion_tokens"] == 42
            assert snap["ollama_eval_count"] == 42
            assert snap["ollama_eval_duration_ns"] == 2_000_000_000
            assert snap["errored_calls"] == 0
            assert snap["wall_time_s"] > 0


# ---------------------------------------------------------------------------
# 2. /v1 SSE stream with a usage chunk
# ---------------------------------------------------------------------------


def test_v1_sse_stream():
    sse = [
        b'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n',
        b'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":9}}\n\n',
        b"data: [DONE]\n\n",
    ]
    with stub_upstream(chunked_responder(sse, content_type="text/event-stream")) as (
        port,
        _,
    ):
        with proxy_for(port) as proxy:
            status, body = call(proxy, path="/v1/chat/completions")
            assert status == 200
            assert body == b"".join(sse)  # byte-identical payload
            snap = proxy.metrics.snapshot()
            assert snap["calls"] == 1
            assert snap["prompt_tokens"] == 7
            assert snap["completion_tokens"] == 9


def test_task_disconnect_cancels_generation_and_next_request_runs():
    cancelled = threading.Event()

    def responder(handler):
        if len(upstream_requests) == 1:
            handler.send_response(200)
            handler.send_header("Content-Type", "application/x-ndjson")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            piece = b'{"message":{"thinking":"still generating"},"done":false}\n'
            try:
                while True:
                    handler.wfile.write(f"{len(piece):X}\r\n".encode())
                    handler.wfile.write(piece + b"\r\n")
                    handler.wfile.flush()
                    time.sleep(0.02)
            except OSError:
                cancelled.set()
                return

        body = json.dumps(
            {
                "message": {"content": "ready"},
                "done": True,
                "prompt_eval_count": 1,
                "eval_count": 1,
            }
        ).encode()
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    with stub_upstream(responder) as (port, upstream_requests):
        with proxy_for(port) as proxy:
            proxy.request_settings = {"max_tokens": 16}
            request = {
                "model": "m",
                "messages": [{"role": "user", "content": "task"}],
                "stream": False,
                "max_tokens": 64000,
            }
            client = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            client.request(
                "POST",
                "/v1/chat/completions",
                body=json.dumps(request),
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 200
            assert len(proxy._active_upstreams) == 1
            client.close()  # the task timeout kills the harness and closes its socket
            proxy.cancel_in_flight()
            assert not proxy._active_upstreams

            assert cancelled.wait(timeout=5), (
                "proxy left the fake Ollama generation running"
            )
            assert proxy.metrics.snapshot()["upstream_error"] is None
            sent = json.loads(upstream_requests[0]["body"])
            assert sent["options"]["num_predict"] == 16

            proxy.metrics.reset()
            request["stream"] = False
            status, body = call(
                proxy, path="/v1/chat/completions", body=json.dumps(request).encode()
            )
            assert status == 200
            assert json.loads(body)["choices"][0]["message"]["content"] == "ready"


def test_cancel_during_response_headers_does_not_retry_or_record_outage():
    started = threading.Event()
    release = threading.Event()
    result = {}

    def responder(handler):
        started.set()
        release.wait(timeout=5)
        try:
            handler.send_response(200)
            handler.send_header("Content-Length", "2")
            handler.end_headers()
            handler.wfile.write(b"{}")
        except OSError:
            pass

    with stub_upstream(responder) as (port, received):
        with proxy_for(port) as proxy:

            def request():
                try:
                    result["response"] = call(proxy, path="/v1/chat/completions")
                except (OSError, http.client.HTTPException) as exc:
                    result["error"] = exc

            thread = threading.Thread(target=request)
            thread.start()
            assert started.wait(timeout=5)
            proxy.cancel_in_flight()
            thread.join(timeout=5)
            release.set()
            assert not thread.is_alive()
            assert len(received) == 1
            assert proxy.metrics.snapshot()["upstream_error"] is None


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("phase", ["registered", "before_register"])
def test_cancel_rejects_late_upstream_dispatch(native, phase):
    registered = threading.Event()
    release = threading.Event()
    result = {}

    def responder(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", "2")
        handler.end_headers()
        handler.wfile.write(b"{}")

    with stub_upstream(responder) as (port, received):
        with proxy_for(port) as proxy:
            if native:
                proxy.request_settings = {"max_tokens": 16}
            register = proxy._register_upstream

            def delayed_register(connection, generation):
                if phase == "registered":
                    accepted = register(connection, generation)
                    registered.set()
                    release.wait(timeout=5)
                    return accepted
                registered.set()
                release.wait(timeout=5)
                return register(connection, generation)

            proxy._register_upstream = delayed_register

            def request():
                try:
                    result["response"] = call(proxy, path="/v1/chat/completions")
                except (OSError, http.client.HTTPException) as exc:
                    result["error"] = exc

            thread = threading.Thread(target=request)
            thread.start()
            assert registered.wait(timeout=5)
            proxy.cancel_in_flight()
            release.set()
            thread.join(timeout=5)
            assert not thread.is_alive()
            assert received == []
            assert proxy.metrics.snapshot()["upstream_error"] is None


def test_cancel_does_not_wait_for_blocked_upstream_send():
    sending = threading.Event()
    release = threading.Event()

    class UpstreamSocket:
        def setsockopt(self, *args):
            pass

        def shutdown(self, how):
            pass

    class BlockedConnection:
        sock = None

        def connect(self):
            self.sock = UpstreamSocket()

        def request(self, *args, **kwargs):
            sending.set()
            release.wait(timeout=5)

    proxy = LoggingProxy("http://127.0.0.1:1", free_port())
    connection = BlockedConnection()
    generation = proxy.metrics.current_generation()
    assert proxy._register_upstream(connection, generation)

    sender = threading.Thread(
        target=proxy._send_upstream_request,
        args=(connection, generation, "POST", "/", b"body"),
    )
    sender.start()
    assert sending.wait(timeout=5)
    cancellation_finished = threading.Event()

    def cancel():
        try:
            proxy.cancel_in_flight()
        finally:
            cancellation_finished.set()

    canceller = threading.Thread(target=cancel)
    canceller.start()
    try:
        assert cancellation_finished.wait(timeout=1), (
            "cancellation waited for the blocked send"
        )
        assert sending.is_set()
        assert connection._cancelled
        assert not proxy._active_upstreams
    finally:
        release.set()
        sender.join(timeout=5)
        canceller.join(timeout=5)
    assert not sender.is_alive()
    assert not canceller.is_alive()


def test_cancel_during_passthrough_body_read_is_not_an_outage():
    cancelled = threading.Event()

    def responder(handler):
        handler.send_response(200)
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        piece = b"x" * 1024
        try:
            while True:
                handler.wfile.write(b"400\r\n" + piece + b"\r\n")
                handler.wfile.flush()
                time.sleep(0.02)
        except OSError:
            cancelled.set()

    with stub_upstream(responder) as (port, _):
        with proxy_for(port) as proxy:
            client = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            client.request("POST", "/v1/chat/completions", body=b'{"model":"m"}')
            response = client.getresponse()
            assert response.status == 200
            client.close()
            proxy.cancel_in_flight()
            assert cancelled.wait(timeout=5)
            assert proxy.metrics.snapshot()["upstream_error"] is None


def test_cancelled_passthrough_read_does_not_escape_handler(monkeypatch):
    read_started = threading.Event()
    continue_read = threading.Event()
    thread_errors = []
    original_handle_error = ThreadingHTTPServer.handle_error

    def cancelled_response_read(response, *args, **kwargs):
        read_started.set()
        continue_read.wait(timeout=5)
        raise AttributeError("response stream was closed during read")

    def capture_thread_error(server, request, client_address):
        thread_errors.append(sys.exc_info()[1])
        original_handle_error(server, request, client_address)

    monkeypatch.setattr(ThreadingHTTPServer, "handle_error", capture_thread_error)
    monkeypatch.setattr(http.client.HTTPResponse, "read1", cancelled_response_read)

    def responder(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", "2")
        handler.end_headers()
        handler.wfile.write(b"{}")

    with stub_upstream(responder) as (port, _):
        with proxy_for(port) as proxy:
            client = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            client.request("POST", "/v1/chat/completions", body=b'{"model":"m"}')
            response = client.getresponse()
            assert response.status == 200
            assert read_started.wait(timeout=5)
            client.close()
            proxy.cancel_in_flight()
            continue_read.set()
            deadline = time.monotonic() + 5
            while not thread_errors and time.monotonic() < deadline:
                time.sleep(0.01)
            assert thread_errors == []


def test_cancel_during_native_body_read_does_not_escape_handler(monkeypatch):
    headers_sent = threading.Event()
    read_started = threading.Event()
    continue_read = threading.Event()
    thread_errors = []
    original_handle_error = ThreadingHTTPServer.handle_error

    def pause_response_read(response, *args, **kwargs):
        read_started.set()
        continue_read.wait(timeout=5)
        raise AttributeError("response stream was closed during read")

    def capture_thread_error(server, request, client_address):
        thread_errors.append(sys.exc_info()[1])
        original_handle_error(server, request, client_address)

    monkeypatch.setattr(ThreadingHTTPServer, "handle_error", capture_thread_error)
    monkeypatch.setattr(http.client.HTTPResponse, "read", pause_response_read)

    def responder(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", "2")
        handler.end_headers()
        headers_sent.set()
        try:
            handler.wfile.write(b"{}")
        except OSError:
            pass

    with stub_upstream(responder) as (port, _):
        with proxy_for(port) as proxy:
            proxy.request_settings = {"max_tokens": 16}
            proxy.native_settings = True
            client = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            request = {
                "model": "m",
                "messages": [{"role": "user", "content": "task"}],
                "stream": False,
            }
            client.request(
                "POST",
                "/v1/chat/completions",
                body=json.dumps(request),
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 200
            assert headers_sent.wait(timeout=5)
            assert read_started.wait(timeout=5)
            proxy.cancel_in_flight()
            continue_read.set()
            client.close()
            deadline = time.monotonic() + 5
            while not thread_errors and time.monotonic() < deadline:
                time.sleep(0.01)
            assert thread_errors == []


# ---------------------------------------------------------------------------
# 3. Two sequential calls sum; reset() zeroes; snapshot() is a real copy
# ---------------------------------------------------------------------------


def test_accumulation_reset_and_snapshot():
    with stub_upstream(chunked_responder(NDJSON_LINES)) as (port, _):
        with proxy_for(port) as proxy:
            call(proxy)
            call(proxy)
            snap = proxy.metrics.snapshot()
            assert snap["calls"] == 2
            assert snap["prompt_tokens"] == 22
            assert snap["completion_tokens"] == 84
            assert len(snap["first_token_latencies"]) == 2
            assert snap["wall_time_s"] > 0

            proxy.metrics.reset()
            after = proxy.metrics.snapshot()
            assert after["calls"] == 0
            assert after["prompt_tokens"] == 0
            assert after["completion_tokens"] == 0
            assert after["wall_time_s"] == 0.0
            assert after["first_token_latencies"] == []
            assert after["errored_calls"] == 0

            # The earlier snapshot must hold its pre-reset values — a copy,
            # not a live view of the accumulator.
            assert snap["calls"] == 2
            assert snap["prompt_tokens"] == 22
            assert len(snap["first_token_latencies"]) == 2


# ---------------------------------------------------------------------------
# 4. No-usage response (/api/tags): forwarded intact, nothing recorded
# ---------------------------------------------------------------------------


def test_no_usage_response_forwarded_and_not_recorded():
    tags = b'{"models":[{"name":"qwen3:8b"},{"name":"llama3:8b"}]}'
    with stub_upstream(chunked_responder([tags])) as (port, _):
        with proxy_for(port) as proxy:
            status, body = call(
                proxy, method="GET", path="/api/tags", body=None, headers={}
            )
            assert status == 200
            assert body == tags
            snap = proxy.metrics.snapshot()
            assert snap["calls"] == 0
            assert snap["prompt_tokens"] == 0
            assert snap["completion_tokens"] == 0
            assert snap["wall_time_s"] == 0.0
            assert snap["first_token_latencies"] == []
            assert snap["errored_calls"] == 0


# ---------------------------------------------------------------------------
# 5. Upstream refused: 502 to the client, errored_calls, proxy survives
# ---------------------------------------------------------------------------


def test_upstream_refused_gives_502_and_proxy_survives(caplog):
    dead_port = free_port()  # nothing is listening here
    with proxy_for(dead_port) as proxy:
        status, body = call(proxy)
        assert status == 502
        assert b"upstream" in body
        assert any(
            "upstream socket error phase=upstream_connect_or_headers" in record.message
            and f"address=127.0.0.1:{dead_port}" in record.message
            for record in caplog.records
        )
        assert proxy.metrics.snapshot()["errored_calls"] == 1
        assert proxy.metrics.snapshot()["calls"] == 0

        # The proxy must still be serving: a subsequent request gets a clean
        # answer (another 502 — upstream is still dead — not a hang or reset).
        status2, _ = call(proxy)
        assert status2 == 502
        assert proxy.metrics.snapshot()["errored_calls"] == 2


# ---------------------------------------------------------------------------
# 6. POST body + Host forwarding (and extra_headers merge)
# ---------------------------------------------------------------------------


def test_post_body_and_host_forwarded_upstream():
    payload = json.dumps(
        {"model": "qwen3:8b", "messages": [{"role": "user", "content": "hi"}]}
    ).encode("utf-8")
    with stub_upstream(chunked_responder([b'{"ok":true}'])) as (port, received):
        with proxy_for(port, extra_headers={"Authorization": "Bearer t0k"}) as proxy:
            status, _ = call(proxy, path="/api/chat", body=payload)
            assert status == 200
    req = received[0]
    assert req["method"] == "POST"
    assert req["path"] == "/api/chat"
    assert req["body"] == payload  # exact bytes, unmodified
    # Host must name the upstream, not the proxy the client dialed.
    assert req["headers"]["Host"] == f"127.0.0.1:{port}"
    # Content-Length re-derived from the actual body.
    assert req["headers"]["Content-Length"] == str(len(payload))
    # extra_headers (future cloud auth) merged into the upstream request.
    assert req["headers"]["Authorization"] == "Bearer t0k"


@pytest.mark.parametrize("path", ["/api/chat", "/v1/chat/completions", "/v1/messages"])
@pytest.mark.parametrize(
    "client_name,override_name",
    [("authorization", "AUTHORIZATION"), ("AUTHORIZATION", "authorization")],
)
def test_credential_override_is_case_insensitive(path, client_name, override_name):
    response = json.dumps(
        {
            "message": {"content": "ok"},
            "done": True,
            "prompt_eval_count": 1,
            "eval_count": 1,
        }
    ).encode()
    with stub_upstream(content_length_responder(response)) as (port, received):
        with proxy_for(
            port,
            extra_headers={
                override_name: "Bearer real",
                "content-type": "application/json",
            },
        ) as proxy:
            proxy.request_settings = {"temperature": 0.2}
            assert (
                call(
                    proxy,
                    path=path,
                    headers={
                        client_name: "Bearer dummy",
                        "aUtHoRiZaTiOn": "Bearer another-dummy",
                        "Content-Type": "application/json",
                    },
                )[0]
                == 200
            )
    headers = received[0]["headers"]
    assert [
        value for name, value in headers.items() if name.lower() == "authorization"
    ] == ["Bearer real"]
    assert [
        value for name, value in headers.items() if name.lower() == "content-type"
    ] == ["application/json"]


def test_reset_discards_outage_and_model_response_evidence():
    from proxy import RunMetrics

    metrics = RunMetrics()
    generation = metrics.current_generation()
    metrics.add_error(generation=generation, reason="upstream connection refused")
    metrics.add_model_response(generation=generation)
    assert metrics.snapshot()["upstream_error"] == "upstream connection refused"
    assert metrics.snapshot()["model_responses"] == 1
    metrics.reset()
    metrics.add_error(generation=generation, reason="late upstream error")
    metrics.add_model_response(generation=generation)
    snapshot = metrics.snapshot()
    assert snapshot["upstream_error"] is None
    assert snapshot["model_responses"] == snapshot["errored_calls"] == 0


@pytest.mark.parametrize(
    "path", ["/api/chat", "/api/generate", "/v1/chat/completions", "/v1/messages"]
)
def test_model_response_evidence_precedes_completion(path):
    release = threading.Event()
    release_output = threading.Event()
    started = threading.Event()

    def responder(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/x-ndjson")
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        assert release_output.wait(timeout=10)
        first = (
            b'{"response":"ok","done":false}\n'
            if path == "/api/generate"
            else b'{"message":{"content":"ok"},"done":false}\n'
        )
        handler.wfile.write(b"%X\r\n" % len(first) + first + b"\r\n")
        handler.wfile.flush()
        assert release.wait(timeout=10)
        body = b'{"done":true,"prompt_eval_count":1,"eval_count":1}\n'
        handler.wfile.write(b"%X\r\n" % len(body) + body + b"\r\n0\r\n\r\n")
        handler.wfile.flush()

    with stub_upstream(responder) as (port, _):
        with proxy_for(port) as proxy:
            proxy.request_settings = {"temperature": 0.2}
            result = {}

            def client():
                conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=10)
                try:
                    conn.request(
                        "POST", path, body=b'{"model":"m","messages":[],"stream":true}'
                    )
                    response = conn.getresponse()
                    started.set()
                    result["body"] = response.read()
                finally:
                    conn.close()

            thread = threading.Thread(target=client, daemon=True)
            thread.start()
            try:
                assert started.wait(timeout=5)
                assert proxy.metrics.snapshot()["model_responses"] == 0
                release_output.set()
                deadline = time.monotonic() + 5
                while (
                    proxy.metrics.snapshot()["model_responses"] == 0
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.01)
                snapshot = proxy.metrics.snapshot()
                assert snapshot["model_responses"] == 1
                assert snapshot["calls"] == 0
            finally:
                release_output.set()
                release.set()
                thread.join(timeout=10)
            assert not thread.is_alive()
            assert result["body"]
            assert proxy.metrics.snapshot()["calls"] == 1


@pytest.mark.parametrize(
    "path,control,output",
    [
        (
            "/api/chat",
            b'{"message":{"role":"assistant","content":""},"done":false}\n',
            b'{"message":{"thinking":"plan"},"done":false}\n',
        ),
        (
            "/v1/chat/completions",
            b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n',
            b'data: {"choices":[{"delta":{"reasoning_content":"plan"}}]}\n\n',
        ),
        (
            "/v1/messages",
            b'event: message_start\ndata: {"type":"message_start","message":{"content":[]}}\n\n',
            b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"plan"}}\n\n',
        ),
    ],
)
def test_forwarded_response_evidence_requires_model_output(path, control, output):
    release = threading.Event()
    control_received = threading.Event()

    def responder(handler):
        handler.send_response(200)
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        handler.wfile.write(b"%X\r\n" % len(control) + control + b"\r\n")
        handler.wfile.flush()
        assert release.wait(timeout=10)
        for piece in [output[:10], output[10:]]:
            handler.wfile.write(b"%X\r\n" % len(piece) + piece + b"\r\n")
            handler.wfile.flush()
        handler.wfile.write(b"0\r\n\r\n")
        handler.wfile.flush()

    with stub_upstream(responder) as (port, _):
        with proxy_for(port) as proxy:
            proxy.native_settings = False
            result = {}

            def client():
                conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=10)
                try:
                    conn.request("POST", path, body=b'{"model":"m","messages":[]}')
                    response = conn.getresponse()
                    result["control"] = response.read1(len(control))
                    control_received.set()
                    result["output"] = response.read()
                finally:
                    conn.close()

            thread = threading.Thread(target=client, daemon=True)
            thread.start()
            try:
                assert control_received.wait(timeout=5)
                assert proxy.metrics.snapshot()["model_responses"] == 0
            finally:
                release.set()
                thread.join(timeout=10)
            assert not thread.is_alive()
            assert result["control"] + result["output"] == control + output
            assert proxy.metrics.snapshot()["model_responses"] == 1


# ---------------------------------------------------------------------------
# 7. TTFB recorded: upstream stalls 150ms before the first body byte
# ---------------------------------------------------------------------------


def test_ttfb_recorded_for_streamed_call():
    lines = [
        b'{"done":false}\n',
        b'{"done":true,"prompt_eval_count":1,"eval_count":2}\n',
    ]
    responder = chunked_responder(lines, delay_before_body=0.15)
    with stub_upstream(responder) as (port, _):
        with proxy_for(port) as proxy:
            status, body = call(proxy, path="/api/chat")
            assert status == 200
            assert body == b"".join(lines)
            snap = proxy.metrics.snapshot()
            assert len(snap["first_token_latencies"]) == 1
            assert snap["first_token_latencies"][0] >= 0.1


# ---------------------------------------------------------------------------
# 8. Non-streaming single JSON body (shape c): Content-Length upstream,
#    counts still extracted, body still byte-identical after re-framing
# ---------------------------------------------------------------------------


def test_non_streaming_json_body():
    doc = json.dumps(
        {
            "model": "m",
            "response": "hello",
            "done": True,
            "prompt_eval_count": 5,
            "eval_count": 13,
        }
    ).encode("utf-8")
    with stub_upstream(content_length_responder(doc)) as (port, _):
        with proxy_for(port) as proxy:
            status, body = call(proxy, path="/api/generate")
            assert status == 200
            assert body == doc
            snap = proxy.metrics.snapshot()
            assert snap["calls"] == 1
            assert snap["prompt_tokens"] == 5
            assert snap["completion_tokens"] == 13


# ---------------------------------------------------------------------------
# 9. include_usage injection: the one sanctioned request mutation
# ---------------------------------------------------------------------------


def test_v1_stream_gets_include_usage_injected():
    """A /v1 streaming chat POST without stream_options reaches the upstream
    WITH include_usage injected — and everything else passes through untouched."""
    responder = content_length_responder(b'{"ok":true}')
    with stub_upstream(responder) as (port, received):
        with proxy_for(port) as proxy:
            # Streaming /v1 chat without stream_options -> injected.
            call(
                proxy,
                path="/v1/chat/completions",
                body=b'{"model":"m","messages":[],"stream":true}',
            )
            sent = json.loads(received[0]["body"])
            assert sent["stream_options"] == {"include_usage": True}

            # Client already asked -> body forwarded as-is, not doubled up.
            original = (
                b'{"model":"m","stream":true,"stream_options":{"include_usage":true}}'
            )
            call(proxy, path="/v1/chat/completions", body=original)
            assert received[1]["body"] == original

            # Non-streaming /v1 call -> untouched.
            original = b'{"model":"m","messages":[],"stream":false}'
            call(proxy, path="/v1/chat/completions", body=original)
            assert received[2]["body"] == original

            # Native /api path -> untouched even when streaming.
            original = b'{"model":"m","messages":[],"stream":true}'
            call(proxy, path="/api/chat", body=original)
            assert received[3]["body"] == original

            # Existing stream_options keys survive the merge.
            call(
                proxy,
                path="/v1/completions",
                body=b'{"model":"m","stream":true,"stream_options":{"chunk_size":1}}',
            )
            sent = json.loads(received[4]["body"])
            assert sent["stream_options"] == {"chunk_size": 1, "include_usage": True}


# ---------------------------------------------------------------------------
# 10. Generation guard: an in-flight call from before reset() must not bleed
#     its sums into the next run's accumulator
# ---------------------------------------------------------------------------


def test_inflight_call_from_before_reset_is_dropped():
    """The cross-cell metric bleed scenario: a harness killed at its timeout
    can leave an in-flight Ollama generation still streaming through a
    laggard handler thread. When the runner reset()s for the next cell, that
    call's completion must be dropped, not added to the fresh sums."""
    streaming = threading.Event()  # stub has sent headers + first chunk
    release = threading.Event()  # test lets the stub finish the stream

    def responder(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/x-ndjson")
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        first = NDJSON_LINES[0]
        handler.wfile.write(f"{len(first):X}\r\n".encode("ascii"))
        handler.wfile.write(first + b"\r\n")
        handler.wfile.flush()
        streaming.set()
        assert release.wait(timeout=10), "test never released the stub"
        last = NDJSON_LINES[2]  # the done=true line carrying the counts
        handler.wfile.write(f"{len(last):X}\r\n".encode("ascii"))
        handler.wfile.write(last + b"\r\n")
        handler.wfile.write(b"0\r\n\r\n")
        handler.wfile.flush()

    with stub_upstream(responder) as (port, _):
        with proxy_for(port) as proxy:
            result = {}

            def client():
                result["status"], result["body"] = call(proxy, timeout=15)

            t = threading.Thread(target=client, daemon=True)
            t.start()
            assert streaming.wait(timeout=10)
            # The "run" ends while the call is mid-stream: next cell resets.
            proxy.metrics.reset()
            release.set()
            t.join(timeout=15)
            assert not t.is_alive()
            # The stale call itself completed normally toward the client...
            assert result["status"] == 200
            # ...but its counts must NOT land in the fresh accumulator.
            # (add_call runs before the terminal chunk reaches the client,
            # so once the client read returns, recording already happened.)
            snap = proxy.metrics.snapshot()
            assert snap["calls"] == 0
            assert snap["prompt_tokens"] == 0
            assert snap["completion_tokens"] == 0
            assert snap["wall_time_s"] == 0.0
            assert snap["first_token_latencies"] == []


# ---------------------------------------------------------------------------
# 11. Bodiless responses (204 etc.): no chunk framing, kept-alive client
#     stays in sync for its next request
# ---------------------------------------------------------------------------


def test_204_no_body_keeps_kept_alive_client_in_sync():
    def responder(handler):
        handler.send_response(204)
        handler.end_headers()

    with stub_upstream(responder) as (port, received):
        with proxy_for(port) as proxy:
            conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            try:
                conn.request("GET", "/first")
                resp = conn.getresponse()
                assert resp.status == 204
                assert resp.read() == b""
                # Second request on the SAME client connection: had the proxy
                # emitted chunked framing on the 204, its stray terminal
                # chunk would now be misread as this response's status line.
                conn.request("GET", "/second")
                resp2 = conn.getresponse()
                assert resp2.status == 204
                assert resp2.read() == b""
            finally:
                conn.close()
    assert [r["path"] for r in received] == ["/first", "/second"]


# ---------------------------------------------------------------------------
# 12. Upstream connection reuse across a client's kept-alive requests
# ---------------------------------------------------------------------------


def test_upstream_connection_reused_across_kept_alive_requests():
    with stub_upstream(chunked_responder(NDJSON_LINES)) as (port, received):
        with proxy_for(port) as proxy:
            conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            try:
                for _ in range(2):
                    conn.request(
                        "POST",
                        "/api/chat",
                        body=b"{}",
                        headers={"Content-Type": "application/json"},
                    )
                    resp = conn.getresponse()
                    assert resp.status == 200
                    assert resp.read() == NDJSON_BODY
            finally:
                conn.close()
    assert len(received) == 2
    # Same upstream-side source port == both requests rode ONE upstream
    # TCP connection (no per-call reconnect inside the timed window).
    assert received[0]["client"] == received[1]["client"]


# ---------------------------------------------------------------------------
# 13. Stale cached upstream connection: silently closed between requests,
#     the proxy's rebuild-and-retry still serves the second call
# ---------------------------------------------------------------------------


def test_stale_upstream_connection_is_rebuilt():
    body = b'{"ok":true}'

    def responder(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        # Close the server side WITHOUT a Connection: close header — the
        # proxy's cached upstream conn goes stale silently, exactly like an
        # upstream idle-timeout between agentic calls.
        handler.close_connection = True

    with stub_upstream(responder) as (port, received):
        with proxy_for(port) as proxy:
            conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            try:
                for _ in range(2):
                    conn.request("GET", "/api/version")
                    resp = conn.getresponse()
                    assert resp.status == 200
                    assert resp.read() == body
                    time.sleep(0.05)  # let the upstream's FIN land
            finally:
                conn.close()
    assert len(received) == 2
    # Different upstream-side source ports: the retry built a fresh
    # connection instead of failing the client's second request.
    assert received[0]["client"] != received[1]["client"]


# ---------------------------------------------------------------------------
# 14. Upstream dies mid-stream: client sees a truncated body, errored_calls
#     increments (same generation), and the proxy serves the next request
# ---------------------------------------------------------------------------


def test_midstream_upstream_death_errors_call_and_proxy_survives():
    died_once = threading.Event()

    def responder(handler):
        if not died_once.is_set():
            died_once.set()
            handler.send_response(200)
            handler.send_header("Content-Type", "application/x-ndjson")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            first = NDJSON_LINES[0]
            handler.wfile.write(f"{len(first):X}\r\n".encode("ascii"))
            handler.wfile.write(first + b"\r\n")
            handler.wfile.flush()
            # Die without the terminal chunk: FIN mid-stream.
            handler.connection.shutdown(socket.SHUT_WR)
            handler.close_connection = True
        else:
            chunked_responder(NDJSON_LINES)(handler)

    with stub_upstream(responder) as (port, _):
        with proxy_for(port) as proxy:
            conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            try:
                conn.request(
                    "POST",
                    "/api/chat",
                    body=b"{}",
                    headers={"Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                # Truncated/aborted mid-body: the read must fail, not hang
                # or silently return a short "complete" body.
                with pytest.raises((http.client.HTTPException, OSError)):
                    resp.read()
            finally:
                conn.close()
            snap = proxy.metrics.snapshot()
            assert snap["errored_calls"] == 1  # no reset -> same generation
            assert snap["calls"] == 0

            # The proxy is still alive: a fresh request completes fully and
            # is recorded as a normal call.
            status, full = call(proxy, path="/api/chat")
            assert status == 200
            assert full == NDJSON_BODY
            snap = proxy.metrics.snapshot()
            assert snap["calls"] == 1
            assert snap["errored_calls"] == 1


# ---------------------------------------------------------------------------
# 15. Malformed /v1 body: injection is best-effort, bytes pass through intact
# ---------------------------------------------------------------------------


def test_malformed_v1_body_forwarded_byte_identical():
    bad = b'{"model": "m", this is not json'
    with stub_upstream(content_length_responder(b'{"ok":true}')) as (port, received):
        with proxy_for(port) as proxy:
            status, _ = call(proxy, path="/v1/chat/completions", body=bad)
            assert status == 200
    assert received[0]["body"] == bad
    assert received[0]["headers"]["Content-Length"] == str(len(bad))


# ---------------------------------------------------------------------------
# 16. _usage_from_obj / _extract_usage: Anthropic-style usage.input_tokens/
#     usage.output_tokens (Claude Code's harness), plus a regression
#     guard that the existing two field styles still work alongside it.
# ---------------------------------------------------------------------------


def test_usage_from_obj_anthropic_non_streaming():
    obj = {
        "id": "msg_1",
        "type": "message",
        "usage": {"input_tokens": 23167, "output_tokens": 42},
    }
    assert _usage_from_obj(obj) == (23167, 42)


def test_usage_from_obj_ollama_native_still_works():
    obj = {"done": True, "prompt_eval_count": 11, "eval_count": 42}
    assert _usage_from_obj(obj) == (11, 42)


def test_usage_from_obj_openai_compat_still_works():
    obj = {"usage": {"prompt_tokens": 7, "completion_tokens": 9}}
    assert _usage_from_obj(obj) == (7, 9)


def test_usage_from_obj_anthropic_style_does_not_shadow_openai_style():
    # A usage dict carrying OpenAI-style keys must not be misread as
    # Anthropic-style (both branches check membership, not just "usage
    # exists"), and vice versa — asserted directly since the two new/old
    # branches sit side by side in the same function.
    openai_obj = {"usage": {"prompt_tokens": 1, "completion_tokens": 2}}
    anthropic_obj = {"usage": {"input_tokens": 3, "output_tokens": 4}}
    assert _usage_from_obj(openai_obj) == (1, 2)
    assert _usage_from_obj(anthropic_obj) == (3, 4)


def test_extract_usage_anthropic_sse_final_message_delta_wins():
    """The regression test that matters most: a realistic Anthropic SSE
    stream carries message_start with usage NESTED under message.usage
    (output_tokens still 0 at that point) followed by message_delta with a
    TOP-LEVEL usage carrying the real final counts. _extract_usage must
    pick message_delta's numbers, not message_start's — proving the "last
    line with counts wins" scan isn't fooled by message_start's shape."""
    sse = "\n".join(
        [
            "event: message_start",
            'data: {"type":"message_start","message":{"id":"msg_1",'
            '"usage":{"input_tokens":23167,"output_tokens":0}}}',
            "",
            "event: content_block_delta",
            'data: {"type":"content_block_delta","delta":{"type":"text_delta",'
            '"text":"hi"}}',
            "",
            "event: message_delta",
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
            '"usage":{"input_tokens":23167,"output_tokens":314}}',
            "",
        ]
    ).encode("utf-8")
    assert _extract_usage(sse) == (23167, 314)
