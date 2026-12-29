"""Logging proxy in front of Ollama — the harness-neutral metrics tap.

Every harness is pointed at this proxy via its base-URL/host config; the proxy
routes each HTTP call to the configured upstream and records token counts
and timing into a run-scoped accumulator. Settings and protocol translation
are documented in docs/ladder-build.md.
The harnesses never know it exists, so metric capture can't be broken by a
harness changing its output format.

The one genuinely tricky part is transport framing. Ollama streams responses
with `Transfer-Encoding: chunked`, and Python's http.client TRANSPARENTLY
DE-CHUNKS the body as we read it. That means the bytes we hold are the decoded
payload, not what was on the wire — so echoing the upstream's framing headers
(Transfer-Encoding / Content-Length) over a decoded body would make the
harness's HTTP client misparse or hang mid-run. The rule throughout this file:
pass-through response bodies remain byte-identical, but their FRAMING is
re-emitted fresh. Native bridges translate the payload into the client's
protocol and must emit framing for that translated body, not copy the
upstream framing. Metrics remain independent of harness output parsing.

Stdlib only. Runs execute sequentially (an origin decision), so per-run
attribution is just "reset the accumulator at run start, snapshot at run end".
"""

import jobnames
from request_settings import (
    native_request,
    openai_response,
    anthropic_request,
    anthropic_response,
    anthropic_events,
)

import errno
import hashlib
import select
from pathlib import Path
import http.client
import json
import logging
import socket
import struct
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_UPSTREAM_CONNECT_TIMEOUT_S = 5
_LOG = logging.getLogger(__name__)


def _log_upstream_socket_error(proxy, request_id, phase, exc):
    address = f"{proxy.upstream_host}:{proxy.upstream_port}"
    _LOG.warning(
        "upstream socket error phase=%s address=%s request_id=%s error_type=%s error=%s",
        phase,
        address,
        request_id,
        type(exc).__name__,
        exc,
    )
    if request_id is not None:
        proxy.evidence_event(
            "upstream_socket_error",
            request_id=request_id,
            phase=phase,
            upstream_address=address,
            error_type=type(exc).__name__,
            error=str(exc),
        )


def _log_cell_fence(proxy, request_id, reason, original_error_type):
    _LOG.info(
        "cell cancellation fence entered request_id=%s reason=%s original_error_type=%s",
        request_id,
        reason,
        original_error_type,
    )
    if request_id is not None:
        proxy.evidence_event(
            "cell_cancelled",
            request_id=request_id,
            reason=reason,
            original_error_type=original_error_type,
        )

# Hop-by-hop headers describe one TCP connection's transport, not the message,
# so they must never be copied across the proxy boundary in either direction.
# Transfer-Encoding / Content-Length are the load-bearing ones (see module
# docstring); Host is in the set because the upstream must see its OWN name —
# a copied client Host breaks TLS SNI/routing toward ollama.com (we set a
# fresh Host from the upstream URL instead).
_HOP_BY_HOP = frozenset(
    {
        "transfer-encoding",
        "content-length",
        "connection",
        "keep-alive",
        "proxy-authorization",
        "proxy-authenticate",
        "te",
        "trailer",
        "upgrade",
        "host",
    }
)


def _is_model_request(method, path):
    return method == "POST" and (
        path in ("/api/chat", "/api/generate")
        or path.endswith(("/completions", "/messages"))
    )


def _abort_connection(connection):
    if connection is None:
        return
    upstream_socket = getattr(connection, "sock", None)
    response = getattr(connection, "_active_response", None)
    if response is not None:
        stream = getattr(response, "fp", None)
        upstream_socket = (
            getattr(stream, "_sock", None)
            or getattr(getattr(stream, "raw", None), "_sock", None)
            or upstream_socket
        )
    connection._cancelled = True
    if upstream_socket is not None:
        try:
            upstream_socket.setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
            )
        except OSError:
            pass
        try:
            upstream_socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    if response is not None:
        response.close()


def _cancelled(connection):
    return getattr(connection, "_cancelled", False)


class RunMetrics:
    """Per-run sums across the many agentic calls in one harness run.

    Handlers run on their own threads (ThreadingHTTPServer), so every mutation
    and read happens with the lock held. `reset()` at run start, `snapshot()`
    at run end — valid because runs are strictly sequential.
    """

    def __init__(self):
        self._lock = threading.Lock()
        # Generation counter — the cross-run attribution guard. A harness
        # killed on timeout can leave an in-flight Ollama generation still
        # streaming through a laggard handler thread; without the guard, that
        # call's completion would land in the NEXT cell's sums after reset().
        # Handlers pin their call to the generation current when the upstream
        # request went out; add_call/add_error silently drop stale ones.
        # Lives outside _zero() so it survives (and is bumped by) reset().
        self.generation = 0
        self._zero()

    def _zero(self):
        # Callers hold the lock (or we're in __init__, before any thread
        # can see us).
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.wall_time_s = 0.0  # sum of per-call durations
        self.ollama_eval_count = 0
        self.ollama_eval_duration_ns = 0
        self.first_token_latencies = []  # per-call TTFB, seconds
        self.errored_calls = 0
        self.model_responses = 0
        self.upstream_error = None

    def reset(self):
        with self._lock:
            self._zero()
            self.generation += 1

    def current_generation(self):
        with self._lock:
            return self.generation

    def add_call(
        self, prompt_tokens, completion_tokens, wall_time_s, ttfb_s, generation=None,
        eval_count=None, eval_duration_ns=None,
    ):
        with self._lock:
            if generation is not None and generation != self.generation:
                return  # stale call from before a reset() — not this run's
            self.calls += 1
            self.prompt_tokens += prompt_tokens
            self.completion_tokens += completion_tokens
            self.wall_time_s += wall_time_s
            if eval_count is not None and eval_duration_ns is not None:
                self.ollama_eval_count += eval_count
                self.ollama_eval_duration_ns += eval_duration_ns
            if ttfb_s is not None:  # None only if the body was empty
                self.first_token_latencies.append(ttfb_s)

    def add_model_response(self, generation=None):
        with self._lock:
            if generation is not None and generation != self.generation:
                return
            self.model_responses += 1

    def add_error(self, generation=None, reason=None):
        with self._lock:
            if generation is not None and generation != self.generation:
                return  # stale error from before a reset() — not this run's
            self.errored_calls += 1
            if reason:
                self.upstream_error = reason

    def snapshot(self):
        """Plain-dict copy of the current sums (list copied, not aliased)."""
        with self._lock:
            return {
                "calls": self.calls,
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "wall_time_s": self.wall_time_s,
                "ollama_eval_count": self.ollama_eval_count,
                "ollama_eval_duration_ns": self.ollama_eval_duration_ns,
                "first_token_latencies": list(self.first_token_latencies),
                "errored_calls": self.errored_calls,
                "model_responses": self.model_responses,
                "upstream_error": self.upstream_error,
            }


def _usage_from_obj(obj):
    """Pull (prompt_tokens, completion_tokens) out of one decoded JSON object.

    Handles three field styles Ollama speaks: native /api/* uses top-level
    prompt_eval_count/eval_count; the OpenAI-compat /v1 path nests them under
    usage.{prompt,completion}_tokens; the Anthropic-compat /v1/messages path
    (verified live: Claude Code's harness) nests them under
    usage.{input,output}_tokens instead. Returns None if this object carries
    none of the three.

    Anthropic's streaming message_start event nests its usage under
    message.usage (not top-level), so this function correctly returns None
    for it — _extract_usage's "last line with counts wins" scan then falls
    through to the later message_delta event, whose usage IS top-level and
    carries the final counts. No change needed there; the shape mismatch
    does the filtering for us.
    """
    if not isinstance(obj, dict):
        return None
    if "prompt_eval_count" in obj or "eval_count" in obj:
        return (int(obj.get("prompt_eval_count") or 0), int(obj.get("eval_count") or 0))
    usage = obj.get("usage")
    if isinstance(usage, dict) and (
        "prompt_tokens" in usage or "completion_tokens" in usage
    ):
        return (
            int(usage.get("prompt_tokens") or 0),
            int(usage.get("completion_tokens") or 0),
        )
    if isinstance(usage, dict) and (
        "input_tokens" in usage or "output_tokens" in usage
    ):
        return (
            int(usage.get("input_tokens") or 0),
            int(usage.get("output_tokens") or 0),
        )
    return None


def _response_objects(body):
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return

    try:
        yield json.loads(text)
        return
    except json.JSONDecodeError:
        pass

    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            line = line[len("data:") :].strip()
        if not line or line == "[DONE]":
            continue
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def _extract_usage(body):
    found = None
    for obj in _response_objects(body):
        usage = _usage_from_obj(obj)
        if usage is not None:
            found = usage
    return found


def _extract_ollama_speed(body):
    """Return the final native Ollama generation counts, when present."""
    found = None
    for obj in _response_objects(body):
        if "eval_count" in obj and "eval_duration" in obj:
            found = (obj["eval_count"], obj["eval_duration"])
    return found


def _model_output_from_obj(obj):
    if not isinstance(obj, dict) or obj.get("error") or obj.get("type") == "error":
        return False
    if any(
        isinstance(obj.get(key), str) and obj[key]
        for key in (
            "response",
            "content",
            "text",
            "thinking",
            "reasoning_content",
            "refusal",
            "partial_json",
        )
    ):
        return True
    if obj.get("type") == "tool_use" and obj.get("name"):
        return True
    if any(
        (call.get("function") or {}).get("name")
        or (call.get("function") or {}).get("arguments")
        for call in (obj.get("tool_calls") or [])
        if isinstance(call, dict)
    ):
        return True
    return (
        any(
            _model_output_from_obj(obj.get(key))
            for key in ("message", "delta", "content_block")
        )
        or any(
            _model_output_from_obj(part)
            for part in (obj.get("content") or [])
            if isinstance(part, dict)
        )
        or any(_model_output_from_obj(choice) for choice in obj.get("choices", []))
    )


def _ensure_v1_usage(path, method, body):
    """The ONE sanctioned request mutation: make /v1 streams report usage.

    Verified live (2026-07-17): Ollama's OpenAI-compat /v1 path emits NO
    usage data on streamed responses unless the client asks via
    stream_options.include_usage — and the /v1-routed harnesses (Pi,
    Qwen-Code) don't ask. Without this, two of three harnesses would log
    blank token counts and the cross-harness tok/s comparison collapses.

    Injecting the flag stays harness-neutral because it applies uniformly
    to ALL /v1 streaming chat/completion POSTs, whoever sent them. The
    response gains one extra standard SSE chunk (empty choices + usage),
    which OpenAI-compatible clients handle. Everything else — any other
    path, non-streaming calls, unparseable bodies — passes through
    untouched, and any hiccup here falls back to the original body.
    """
    if method != "POST" or not (
        path.endswith("/chat/completions") or path.endswith("/completions")
    ):
        return body
    try:
        obj = json.loads(body)
        if not isinstance(obj, dict) or obj.get("stream") is not True:
            return body
        opts = obj.get("stream_options")
        if isinstance(opts, dict) and opts.get("include_usage"):
            return body  # client already asked; nothing to do
        obj["stream_options"] = {**(opts or {}), "include_usage": True}
        return json.dumps(obj).encode("utf-8")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return body


class _ProxyHandler(BaseHTTPRequestHandler):
    """Forwards one client request to the upstream and streams the reply back.

    Reaches its LoggingProxy through self.server.proxy (attached in start()).
    """

    def _native_chat(self, body, anthropic=False):
        """Translate local OpenAI chat to native Ollama, including streamed tools."""
        proxy = self.server.proxy
        try:
            obj = json.loads(body)
            native = (anthropic_request if anthropic else native_request)(
                obj, proxy.request_settings
            )
            applied_max_tokens = (
                native["options"].get("num_predict")
                if proxy.request_settings.get("max_tokens") is not None
                else None
            )
        except (ValueError, KeyError, TypeError) as exc:
            payload = json.dumps(
                {
                    "type": "error",
                    "error": {"type": "invalid_request_error", "message": str(exc)},
                }
            ).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        conn = proxy._connection_class(proxy.upstream_host, proxy.upstream_port)
        gen = self._request_generation
        self._evidence_conn = conn
        if not proxy._register_upstream(conn, gen):
            self.close_connection = True
            return
        # Stream only the upstream leg to retain partial output; the mini client
        # still receives its original complete OpenAI response.
        collect_native = hasattr(self, "_evidence_id") and not native["stream"] and not anthropic
        if collect_native:
            native["stream"] = True
        start = time.monotonic()
        upstream_error = None
        response_recorded = False
        try:
            try:
                native_body = json.dumps(native)
                if not proxy._send_upstream_request(
                    conn,
                    gen,
                    "POST",
                    proxy.path_prefix + "/api/chat",
                    native_body,
                    {"Content-Type": "application/json", **proxy.extra_headers},
                    connect_timeout=(
                        _UPSTREAM_CONNECT_TIMEOUT_S
                        if hasattr(self, "_evidence_id")
                        else None
                    ),
                ):
                    self.close_connection = True
                    return
                proxy.record_sent_temperature("POST", "/api/chat", native_body, gen)
                resp = conn.getresponse()
                conn._active_response = resp
            except (OSError, http.client.HTTPException) as exc:
                if not _cancelled(conn):
                    _log_upstream_socket_error(
                        proxy,
                        getattr(self, "_evidence_id", None),
                        "upstream_connect_or_headers",
                        exc,
                    )
                    proxy.metrics.add_error(
                        generation=gen, reason=f"upstream connection failed: {exc}"
                    )
                self._send_502()
                return
            if resp.status != 200:
                proxy.metrics.add_error(
                    generation=gen, reason=f"upstream HTTP {resp.status}: {resp.reason}"
                )
                payload = resp.read()
                self.send_response(resp.status)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_response(200)
            self.send_header(
                "Content-Type",
                "text/event-stream" if native["stream"] and not collect_native else "application/json",
            )
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            def send(payload):
                self.wfile.write(b"%X\r\n" % len(payload) + payload + b"\r\n")
                self.wfile.flush()

            first = None
            last = {}
            tool_index = 0

            def items():
                nonlocal first, last, upstream_error, response_recorded
                while True:
                    try:
                        line = resp.readline()
                        if not line:
                            if not last.get("done"):
                                raise ValueError(
                                    "native response ended before completion"
                                )
                            return
                        self._evidence_chunk(line)
                        item = json.loads(line)
                        if item.get("error"):
                            raise ValueError(item["error"])
                    except (OSError, http.client.HTTPException, ValueError) as exc:
                        upstream_error = f"upstream response failed: {exc}"
                        raise
                    first = first if first is not None else time.monotonic() - start
                    last = item
                    if not response_recorded and _model_output_from_obj(item):
                        if not collect_native:
                            proxy.metrics.add_model_response(generation=gen)
                        if applied_max_tokens is not None:
                            proxy.record_applied_max_tokens(
                                applied_max_tokens, generation=gen
                            )
                        response_recorded = True
                    yield item

            if collect_native:
                message = {"role": "assistant", "content": ""}
                for item in items():
                    for key in ("content", "thinking"):
                        message[key] = message.get(key, "") + item.get("message", {}).get(key, "")
                    if item.get("message", {}).get("tool_calls"):
                        message.setdefault("tool_calls", []).extend(item["message"]["tool_calls"])
                last = dict(last, message=message)
                if _model_output_from_obj(last):
                    proxy.metrics.add_model_response(generation=gen)
                send(json.dumps(openai_response(last, obj["model"])).encode())
            elif native["stream"] and anthropic:
                for event in anthropic_events(items(), obj["model"]):
                    send(
                        b"event: "
                        + event["type"].encode()
                        + b"\ndata: "
                        + json.dumps(event).encode()
                        + b"\n\n"
                    )
            elif native["stream"]:
                for item in items():
                    translated = openai_response(item, obj["model"])
                    choice = translated["choices"][0]
                    delta = choice.pop("message")
                    for call in delta.get("tool_calls", []):
                        call["index"] = tool_index
                        call["id"] = f"call_{tool_index}"
                        tool_index += 1
                    choice["delta"] = delta
                    choice["finish_reason"] = (
                        (
                            "tool_calls"
                            if tool_index
                            else "length"
                            if item.get("done_reason") == "length"
                            else "stop"
                        )
                        if item.get("done")
                        else None
                    )
                    translated["object"] = "chat.completion.chunk"
                    if not item.get("done"):
                        translated.pop("usage", None)
                    send(b"data: " + json.dumps(translated).encode() + b"\n\n")
                send(b"data: [DONE]\n\n")
            else:
                try:
                    last = json.loads(resp.read())
                    if last.get("error") or not last.get("done"):
                        raise ValueError(
                            last.get("error")
                            or "native response ended before completion"
                        )
                except (OSError, http.client.HTTPException, ValueError) as exc:
                    upstream_error = f"upstream response failed: {exc}"
                    raise
                if _model_output_from_obj(last):
                    proxy.metrics.add_model_response(generation=gen)
                    if applied_max_tokens is not None:
                        proxy.record_applied_max_tokens(
                            applied_max_tokens, generation=gen
                        )
                first = time.monotonic() - start
                send(
                    json.dumps(
                        (anthropic_response if anthropic else openai_response)(
                            last, obj["model"]
                        )
                    ).encode()
                )
            proxy.applied_settings.update(
                k
                for k, v in proxy.request_settings.items()
                if v is not None and k not in proxy.unsupported_settings
            )
            if hasattr(self, "_evidence_id"):
                self._evidence_usage = _usage_from_obj(last)
            proxy.metrics.add_call(
                last.get("prompt_eval_count", 0),
                last.get("eval_count", 0),
                time.monotonic() - start,
                first,
                generation=gen,
                eval_count=last.get("eval_count"),
                eval_duration_ns=last.get("eval_duration"),
            )
            self.wfile.write(b"0\r\n\r\n")
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ) as exc:
            if hasattr(self, "_evidence_id") and isinstance(exc, OSError) and upstream_error is None:
                # A failed client write can beat the disconnect watcher.
                proxy.cancel_in_flight(
                    reason="client_write_failed",
                    request_id=self._evidence_id,
                    original_error_type=type(exc).__name__,
                )
            elif isinstance(exc, (OSError, http.client.HTTPException)) and upstream_error is not None:
                _log_upstream_socket_error(
                    proxy,
                    getattr(self, "_evidence_id", None),
                    "upstream_response_body",
                    exc,
                )
            if not _cancelled(conn):
                proxy.metrics.add_error(generation=gen, reason=upstream_error)
            self.close_connection = True
        finally:
            proxy._unregister_upstream(conn)
            conn.close()

    # Chunked transfer-encoding only exists in HTTP/1.1. Under the default
    # HTTP/1.0 the client would ignore our chunk framing and read raw framing
    # bytes as body until the connection closed.
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        # A log line per agentic call is pure stderr noise during a sweep.
        pass

    def _forward(self):
        proxy = self.server.proxy
        path = urllib.parse.urlsplit(self.path).path
        if proxy.evidence_path is None or self.command != "POST" or path != "/v1/chat/completions":
            return self._forward_request()
        # A client timeout is abandonment, not permission to generate twice.
        # Serialize admission, cancel on disconnect, and fence this entire cell
        # after abandonment. Closing TCP cannot prove a remote engine stopped,
        # so no replacement generation is admitted in the same cell.
        length = int(self.headers.get("Content-Length") or 0)
        self._request_body = self.rfile.read(length) if length else b""
        digest = hashlib.sha256(self._request_body).hexdigest()
        self._evidence_id = proxy.evidence_start(digest, self.headers)
        with proxy._mini_request_lock:
            if self._evidence_id == 1:
                initial = json.loads(self._request_body)
                (proxy.evidence_path.parent / "mini_initial_messages.json").write_text(
                    json.dumps(initial.get("messages", []), ensure_ascii=False)
                )
            self._evidence_conn = None
            self._evidence_usage = None
            self._evidence_bytes = 0
            self._evidence_sample = bytearray()
            done = threading.Event()

            def watch_client():
                while not done.wait(0.02):
                    try:
                        readable, _, _ = select.select([self.connection], [], [], 0)
                        if readable and not self.connection.recv(1, socket.MSG_PEEK):
                            proxy.evidence_event("client_abandoned", request_id=self._evidence_id)
                            proxy.cancel_in_flight(
                                reason="client_abandoned",
                                request_id=self._evidence_id,
                                original_error_type="ClientDisconnect",
                            )
                            return
                    except OSError:
                        proxy.cancel_in_flight(
                            reason="client_abandoned",
                            request_id=self._evidence_id,
                            original_error_type="ClientDisconnect",
                        )
                        return

            watcher = threading.Thread(target=watch_client, daemon=True)
            watcher.start()
            try:
                if proxy._cancelled_generation == proxy.metrics.current_generation():
                    self._send_cell_cancelled()
                    return
                self._forward_request()
            finally:
                done.set()
                watcher.join()
                conn = self._evidence_conn
                cancelled = _cancelled(conn) if conn is not None else proxy._cancelled_generation == proxy.metrics.current_generation()
                # Always drop an incomplete request before releasing admission.
                if self._evidence_usage is None and conn is not None:
                    _abort_connection(conn)
                    conn.close()
                proxy.evidence_event(
                    "request_end", request_id=self._evidence_id,
                    state="cancelled" if cancelled else "complete" if self._evidence_usage else "error",
                    usage=None if cancelled else self._evidence_usage,
                    response_bytes=self._evidence_bytes,
                )
                del self._request_body
                del self._evidence_id

    def _evidence_chunk(self, chunk):
        if not hasattr(self, "_evidence_id"):
            return
        self._evidence_bytes += len(chunk)
        remaining = min(4096 - len(self._evidence_sample), self.server.proxy._sample_budget)
        if remaining > 0:
            sample = chunk[:remaining]
            self._evidence_sample.extend(sample)
            self.server.proxy._sample_budget -= len(sample)
            self.server.proxy.evidence_event(
                "response_partial", request_id=self._evidence_id,
                sample=sample.decode("utf-8", errors="replace"),
            )

    def _forward_request(self):
        proxy = self.server.proxy
        self._request_generation = proxy.metrics.current_generation()
        path = urllib.parse.urlsplit(self.path).path

        # ---- request side -------------------------------------------------
        # Harness clients send bodies with Content-Length (never chunked),
        # so reading exactly that many bytes is the whole story.
        length = int(self.headers.get("Content-Length") or 0)
        body = self._request_body if hasattr(self, "_request_body") else (self.rfile.read(length) if length else b"")
        if (
            self.command == "POST"
            and path.endswith("/chat/completions")
            and proxy.request_settings
            and proxy.native_settings
        ):
            self._native_chat(body)
            return
        if (
            self.command == "POST"
            and path.endswith("/messages")
            and proxy.request_settings
            and proxy.native_settings
        ):
            self._native_chat(body, anthropic=True)
            return
        applied = set()
        applied_max_tokens = None
        if self.command == "POST" and body and proxy.request_settings:
            obj = json.loads(body)
            if path in ("/api/chat", "/api/generate"):
                obj.setdefault("options", {})
                if "sampling" in proxy.request_settings:
                    for key in (
                        "temperature",
                        "top_k",
                        "top_p",
                        "min_p",
                        "presence_penalty",
                        "repeat_penalty",
                    ):
                        obj["options"].pop(key, None)
                    obj["options"].update(proxy.request_settings["sampling"])
                    applied.add("sampling")
                for key, target in (
                    ("context_length", "num_ctx"),
                    ("temperature", "temperature"),
                ):
                    if proxy.request_settings.get(key) is not None:
                        obj["options"][target] = proxy.request_settings[key]
                        applied.add(key)
                if proxy.request_settings.get("thinking") is not None:
                    obj["think"] = proxy.request_settings["thinking"]
                    applied.add("thinking")
                cap = proxy.request_settings.get("max_tokens")
                if cap is not None:
                    applied_max_tokens = min(
                        cap, obj["options"].get("num_predict", cap)
                    )
                    obj["options"]["num_predict"] = applied_max_tokens
                    applied.add("max_tokens")
            elif path.endswith("/chat/completions"):
                if proxy.request_settings.get("temperature") is not None:
                    obj["temperature"] = proxy.request_settings["temperature"]
                    applied.add("temperature")
                if proxy.request_settings.get("thinking") is not None:
                    level = proxy.request_settings["thinking"]
                    obj["reasoning"] = (
                        (
                            {"enabled": False}
                            if proxy.reasoning_provider == "openrouter"
                            else {"effort": "none"}
                        )
                        if level in ("off", "none", False)
                        else {"effort": "medium" if level is True else level}
                    )
                    applied.add("thinking")
                cap = proxy.request_settings.get("max_tokens")
                if cap is not None:
                    token_field = (
                        "max_completion_tokens"
                        if "max_completion_tokens" in obj
                        else "max_tokens"
                    )
                    applied_max_tokens = min(cap, obj.get(token_field, cap))
                    obj[token_field] = applied_max_tokens
                    applied.add("max_tokens")
            elif path.endswith("/messages"):
                if proxy.request_settings.get("temperature") is not None:
                    obj["temperature"] = proxy.request_settings["temperature"]
                    applied.add("temperature")
                level = proxy.request_settings.get("thinking")
                if level is not None and proxy.reasoning_provider in (
                    "ollama",
                    "ollama-cloud",
                ):
                    if isinstance(level, bool):
                        obj["thinking"] = {"type": "enabled" if level else "disabled"}
                        if level:
                            obj["thinking"]["budget_tokens"] = 1024
                    else:
                        obj.pop("thinking", None)
                        obj.setdefault("output_config", {})["effort"] = level
                    applied.add("thinking")
                cap = proxy.request_settings.get("max_tokens")
                if cap is not None:
                    applied_max_tokens = min(cap, obj.get("max_tokens", cap))
                    obj["max_tokens"] = applied_max_tokens
                    applied.add("max_tokens")
            body = json.dumps(obj).encode()
        body = _ensure_v1_usage(path, self.command, body)

        # Rebuild headers for the upstream: end-to-end headers pass through,
        # hop-by-hop are dropped (see _HOP_BY_HOP), then we set our own
        # framing — Host names the upstream, Content-Length matches the body
        # we actually hold. extra_headers merge last so cloud auth can
        # inject/override anything.
        up_headers = {}
        for name, value in self.headers.items():
            if name.lower() not in _HOP_BY_HOP:
                up_headers[name.title()] = value
        up_headers["Host"] = proxy.host_header
        up_headers["Content-Length"] = str(len(body))
        up_headers.update(proxy.extra_headers)

        # One upstream connection per client connection, reused across the
        # kept-alive requests it carries (a handler instance lives for one
        # client connection). Without reuse, every agentic call pays a fresh
        # TCP+TLS handshake toward ollama.com INSIDE the timed window —
        # proxy-imposed latency a harness talking directly would not feel.
        # A stale kept-alive connection (upstream closed it between calls)
        # gets one rebuild-and-retry before we give up with a 502.
        #
        # Pin this call to the accumulator generation BEFORE the upstream
        # request goes out: if the runner reset()s mid-flight (harness killed
        # at its timeout while Ollama keeps streaming through this laggard
        # thread), the recorded generation won't match and add_call/add_error
        # drop the stale sums instead of bleeding them into the next cell.
        gen = self._request_generation
        start = time.monotonic()  # wall clock: request-sent -> body streamed
        resp = None
        for attempt in ((2,) if hasattr(self, "_evidence_id") else (1, 2)):
            conn = getattr(self, "_upstream_conn", None)
            if conn is None:
                conn = proxy._connection_class(proxy.upstream_host, proxy.upstream_port)
                self._upstream_conn = conn
            self._evidence_conn = conn
            if not proxy._register_upstream(conn, gen):
                self.close_connection = True
                self._upstream_conn = None
                return
            try:
                if not proxy._send_upstream_request(
                    conn,
                    gen,
                    self.command,
                    proxy.path_prefix + self.path,
                    body=body or None,
                    headers=up_headers,
                    connect_timeout=(
                        _UPSTREAM_CONNECT_TIMEOUT_S
                        if hasattr(self, "_evidence_id")
                        else None
                    ),
                ):
                    self.close_connection = True
                    self._upstream_conn = None
                    return
                proxy.record_sent_temperature(self.command, path, body, gen)
                resp = conn.getresponse()
                conn._active_response = resp
                break
            except (OSError, http.client.HTTPException) as exc:
                proxy._unregister_upstream(conn)
                if _cancelled(conn):
                    self.close_connection = True
                    self._upstream_conn = None
                    return
                conn.close()
                self._upstream_conn = None
                if attempt == 2:
                    # Upstream genuinely unreachable (refused, DNS, reset
                    # before headers). Tell the harness plainly; the handler
                    # thread survives and the next request starts fresh.
                    _log_upstream_socket_error(
                        proxy,
                        getattr(self, "_evidence_id", None),
                        "upstream_connect_or_headers",
                        exc,
                    )
                    proxy.metrics.add_error(
                        generation=gen, reason=f"upstream connection failed: {exc}"
                    )
                    self._send_502()
                    return

        if resp.status == 200:
            proxy.applied_settings.update(applied - proxy.unsupported_settings)
        elif resp.status >= 400:
            proxy.metrics.add_error(
                generation=gen, reason=f"upstream HTTP {resp.status}: {resp.reason}"
            )

        # ---- response side (the load-bearing part) ------------------------
        # Bodiless responses first: HEAD replies and 204/304/1xx statuses
        # carry no body by definition, so declaring chunked encoding and
        # writing a terminal chunk here would desync a kept-alive client —
        # it would read our framing bytes as the start of its NEXT response.
        # Unreachable with current harnesses, but free to be correct.
        if (
            self.command == "HEAD"
            or resp.status in (204, 304)
            or 100 <= resp.status < 200
        ):
            resp.read()  # zero-length drain; keeps the upstream conn reusable
            try:
                self.send_response(resp.status)
                for name, value in resp.getheaders():
                    if name.lower() not in _HOP_BY_HOP:
                        self.send_header(name, value)
                self.end_headers()
            except OSError:
                self.close_connection = True  # client gone; nothing recorded
            proxy._unregister_upstream(conn)
            return

        # http.client has ALREADY de-chunked resp for us, so we must not echo
        # the upstream's framing headers. Forward status + end-to-end headers,
        # then declare our own chunked encoding and write the framing
        # ourselves, streaming each piece through as it arrives — no
        # full-body buffering before the first client write, or the harness
        # would see nothing until generation finished.
        tee = bytearray()  # decoded-body copy for post-stream metric parsing
        ttfb = None
        upstream_error = None
        phase = "client_response_headers"
        response_recorded = False
        model_request = _is_model_request(self.command, path)
        try:
            self.send_response(resp.status)
            for name, value in resp.getheaders():
                if name.lower() not in _HOP_BY_HOP:
                    self.send_header(name, value)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            while True:
                # read1, not read: read(8192) on a chunked body BLOCKS until
                # the full 8 KB accumulates, which would batch ~80 tokens
                # before the harness sees byte one and record TTFB at
                # first-8KB instead of first token. read1 returns whatever
                # has arrived (b"" only at EOF), keeping the stream live and
                # the TTFB ≈ TTFT approximation honest.
                try:
                    phase = "upstream_response_body"
                    chunk = resp.read1(8192)
                    if not chunk and resp.length:
                        raise http.client.IncompleteRead(bytes(tee), resp.length)
                except (OSError, http.client.HTTPException, AttributeError) as exc:
                    upstream_error = f"upstream response failed: {exc}"
                    raise
                if not chunk:
                    break
                if ttfb is None:
                    # First decoded body bytes = first token(s) on streamed
                    # generation calls, so this approximates TTFT.
                    ttfb = time.monotonic() - start
                tee += chunk
                self._evidence_chunk(chunk)
                if (
                    resp.status == 200
                    and model_request
                    and not response_recorded
                    and any(
                        _model_output_from_obj(obj) for obj in _response_objects(tee)
                    )
                ):
                    proxy.metrics.add_model_response(generation=gen)
                    if applied_max_tokens is not None:
                        proxy.record_applied_max_tokens(
                            applied_max_tokens, generation=gen
                        )
                    response_recorded = True
                # One wire chunk per upstream read — framed and written as a
                # single send (wfile is unbuffered, so separate writes would
                # be 3 syscalls per token-sized chunk).
                phase = "client_response_body"
                self.wfile.write(b"%X\r\n" % len(chunk) + chunk + b"\r\n")
                self.wfile.flush()
        except (OSError, http.client.HTTPException, AttributeError) as exc:
            # Upstream died mid-stream (IncompleteRead is an HTTPException,
            # NOT an OSError — verified) or the client hung up. Headers may
            # already be on the wire, so a 502 is impossible — count the
            # call as errored and drop this connection. The upstream
            # connection is half-read and unusable — discard it too.
            if isinstance(exc, AttributeError) and not _cancelled(conn):
                raise
            if phase.startswith("upstream_") and not _cancelled(conn):
                _log_upstream_socket_error(
                    proxy, getattr(self, "_evidence_id", None), phase, exc
                )
            if hasattr(self, "_evidence_id") and isinstance(exc, OSError) and upstream_error is None:
                proxy.cancel_in_flight(
                    reason="client_write_failed",
                    request_id=self._evidence_id,
                    original_error_type=type(exc).__name__,
                )
            if not _cancelled(conn):
                proxy.metrics.add_error(generation=gen, reason=upstream_error)
            self.close_connection = True
            conn.close()
            self._upstream_conn = None
            proxy._unregister_upstream(conn)
            return
        # Body fully read to EOF — the upstream connection is clean and
        # stays cached on this handler for the client's next request.

        wall = time.monotonic() - start  # upstream body fully consumed

        # Tee-parse and record BEFORE the terminal chunk goes out: the
        # harness (and the runner's snapshot) treat read-complete as
        # call-complete, and the client's read can't finish until the
        # terminal chunk arrives — so recording first makes the ordering
        # race-free. Only usage-bearing calls are recorded — a /api/tags
        # or /v1/models probe is not a model call and must not dilute the
        # calls/wall-time sums ("record nothing").
        usage = _extract_usage(tee)  # bytearray decodes directly; no copy
        ollama_speed = _extract_ollama_speed(tee)
        if hasattr(self, "_evidence_id") and resp.status == 200:
            self._evidence_usage = usage
        if usage is not None and resp.status == 200:
            proxy.metrics.add_call(
                usage[0], usage[1], wall, ttfb, generation=gen,
                eval_count=ollama_speed[0] if ollama_speed else None,
                eval_duration_ns=ollama_speed[1] if ollama_speed else None,
            )

        try:
            # Terminal zero-length chunk ends the chunked body.
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except OSError:
            self.close_connection = True  # client gone; call already recorded
        proxy._unregister_upstream(conn)

    # Same forwarding path for every method a harness could plausibly use.
    do_GET = _forward
    do_POST = _forward
    do_PUT = _forward
    do_DELETE = _forward
    do_PATCH = _forward
    do_HEAD = _forward
    do_OPTIONS = _forward

    def _send_cell_cancelled(self):
        payload = json.dumps({
            "error": {
                "message": "generation cancelled; replacement requests are not accepted in this cell",
                "type": "cell_cancelled",
                "code": "cell_cancelled",
            }
        }).encode()
        try:
            self.send_response(409)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except OSError:
            pass

    def _send_502(self):
        msg = b"logging-proxy: upstream connection failed\n"
        try:
            self.send_response(502)
            self.send_header("Content-Type", "text/plain")
            # A fixed-length error body gets a real Content-Length — no need
            # for chunked here, and HTTP/1.1 keep-alive requires one of the
            # two so the client knows where the body ends.
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
        except OSError:
            pass  # client already gone; nothing left to tell it


class _QuietServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that doesn't dump tracebacks for routine hangups.

    Harness HTTP clients reset kept-alive connections when they're done (seen
    live with Goose/Qwen-Code); socketserver's default handle_error prints a
    full traceback to stderr for each one, polluting sweep output. Real
    errors in our handler are already dealt with inside _forward; connection
    teardown noise is simply dropped.
    """

    def handle_error(self, request, client_address):
        import sys

        exc = sys.exception()
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


class LoggingProxy:
    """Thin logging proxy: start() a ThreadingHTTPServer on 127.0.0.1:port
    forwarding everything to upstream_base_url, stop() to tear down.

    extra_headers (optional dict) is merged into every upstream request —
    the hook for cloud auth headers.
    """

    def __init__(self, upstream_base_url, port, extra_headers=None):
        parts = urllib.parse.urlsplit(upstream_base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(
                f"upstream_base_url must be http(s)://host[:port], "
                f"got {upstream_base_url!r}"
            )
        self.upstream_host = parts.hostname
        self.upstream_port = parts.port or (443 if parts.scheme == "https" else 80)
        # netloc keeps any explicit :port, which the Host header should carry.
        self.host_header = parts.netloc
        # If the upstream URL carries a path prefix, requests are forwarded
        # under it (Ollama's is empty; kept for generality).
        self.path_prefix = parts.path.rstrip("/")
        self._connection_class = (
            http.client.HTTPSConnection
            if parts.scheme == "https"
            else http.client.HTTPConnection
        )
        self.extra_headers = {
            name.title(): value
            for name, value in {
                **jobnames.headers(upstream_base_url),
                **(extra_headers or {}),
            }.items()
        }
        self.request_settings = {}
        self.applied_settings = set()
        self.applied_max_tokens = set()
        # Distinct temperatures of generation requests that left the proxy;
        # None means a request went out without one, [] that none went out.
        self.sent_temperatures = []
        self.unsupported_settings = set()
        self._settings_lock = threading.Lock()
        self.native_settings = True
        self.reasoning_provider = "ollama"
        self.port = port
        self.metrics = RunMetrics()
        self._active_lock = threading.Lock()
        self._active_upstreams = set()
        self._cancelled_generation = None
        self._server = None
        self._thread = None
        self.evidence_path = None
        self._mini_request_lock = threading.Lock()
        self._evidence_lock = threading.Lock()
        self._open_evidence_requests = set()
        self._request_ids = {}
        self._request_count = 0
        self._sample_budget = 32768

    def record_applied_max_tokens(self, value, generation):
        with self._settings_lock:
            if generation != self.metrics.current_generation():
                return
            self.applied_max_tokens.add(value)

    def record_sent_temperature(self, method, path, body, generation):
        """Call only after the request is written: the upstream may still reject it."""
        if not body or not _is_model_request(method, path):
            return
        try:
            obj = json.loads(body)
            if path in ("/api/chat", "/api/generate"):
                obj = obj.get("options") or {}
            value = obj.get("temperature")
        except (ValueError, AttributeError):
            return  # forwarded byte for byte, but not a readable generation body
        with self._settings_lock:
            if generation != self.metrics.current_generation():
                return
            if value not in self.sent_temperatures:
                self.sent_temperatures.append(value)

    def retain_mini_evidence(self, workspace, prompt):
        """Enable bounded request evidence and abandonment fencing for mini."""
        self.evidence_path = Path(workspace) / "mini_requests.jsonl"
        (Path(workspace) / "mini_prompt.txt").write_text(prompt)

    def finish_mini_evidence(self):
        self.cancel_in_flight()
        if self._mini_request_lock.acquire(timeout=0.25):
            self._mini_request_lock.release()

    def evidence_event(self, event, **fields):
        if self.evidence_path is None:
            return
        with self._evidence_lock:
            request_id = fields.get("request_id")
            if event == "request_end" and request_id not in self._open_evidence_requests:
                return
            self._append_evidence_event(event, fields)
            if event == "request_start":
                self._open_evidence_requests.add(request_id)
            elif event == "request_end":
                self._open_evidence_requests.remove(request_id)

    def _append_evidence_event(self, event, fields):
        with self.evidence_path.open("a") as output:
            output.write(json.dumps({"event": event, "time": time.time(), **fields}) + "\n")

    def evidence_start(self, digest, headers):
        with self._active_lock:
            cancelled = self._cancelled_generation == self.metrics.current_generation()
            with self._evidence_lock:
                self._request_count += 1
                request_id = self._request_count
                previous = self._request_ids.get(digest)
                self._request_ids[digest] = request_id
                fields = {
                    "request_id": request_id,
                    "retry_of": previous,
                    "request_sha256": digest,
                    "client_retry": headers.get("x-stainless-retry-count"),
                }
                self._append_evidence_event("request_start", fields)
                self._open_evidence_requests.add(request_id)
                if cancelled:
                    self._append_evidence_event(
                        "request_end",
                        {"request_id": request_id, "state": "cancelled", "usage": None},
                    )
                    self._open_evidence_requests.remove(request_id)
        return request_id

    def _register_upstream(self, connection, generation):
        with self._active_lock:
            if generation == self._cancelled_generation:
                connection._cancelled = True
                return False
            self._active_upstreams.add(connection)
            return True

    def _send_upstream_request(
        self, connection, generation, *args, connect_timeout=None, **kwargs
    ):
        if connection.sock is None:
            if connect_timeout is None:
                connection.connect()
            else:
                timeout = connection.timeout
                bounded_timeout = connect_timeout
                if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT and timeout is not None:
                    bounded_timeout = min(timeout, bounded_timeout)
                connection.timeout = bounded_timeout
                try:
                    connection.connect()
                finally:
                    try:
                        if connection.sock is not None:
                            socket_timeout = (
                                socket.getdefaulttimeout()
                                if timeout is socket._GLOBAL_DEFAULT_TIMEOUT
                                else timeout
                            )
                            connection.sock.settimeout(socket_timeout)
                    finally:
                        connection.timeout = timeout
        with self._active_lock:
            if generation == self._cancelled_generation or _cancelled(connection):
                _abort_connection(connection)
                return False
        connection.request(*args, **kwargs)
        return True

    def _unregister_upstream(self, connection):
        with self._active_lock:
            self._active_upstreams.discard(connection)

    def cancel_in_flight(
        self, reason="cell_cleanup", request_id=None, original_error_type="CellCleanup"
    ):
        """Cancel every model request still serving the current task."""
        if request_id is not None:
            _log_cell_fence(self, request_id, reason, original_error_type)
        with self._active_lock:
            self._cancelled_generation = self.metrics.current_generation()
            connections = tuple(self._active_upstreams)
            self._active_upstreams.clear()
            for connection in connections:
                connection._cancelled = True
        for connection in connections:
            _abort_connection(connection)
        with self._evidence_lock:
            request_ids = tuple(self._open_evidence_requests)
        for request_id in request_ids:
            self.evidence_event(
                "request_end", request_id=request_id, state="cancelled", usage=None
            )

    def start(self):
        if self._server is not None:
            raise RuntimeError("LoggingProxy is already running")
        try:
            server = _QuietServer(("127.0.0.1", self.port), _ProxyHandler)
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                raise RuntimeError(
                    f"LoggingProxy: 127.0.0.1:{self.port} is already in use — "
                    f"a stale proxy or another server is bound there. "
                    f"Free the port or pick another."
                ) from exc
            raise
        server.proxy = self  # handlers reach us via self.server.proxy
        self._server = server
        # Daemon thread (and ThreadingHTTPServer's handler threads are daemon
        # by default): a crashed runner never leaves the process hanging on
        # a live proxy.
        self._thread = threading.Thread(
            target=server.serve_forever,
            name=f"logging-proxy-{self.port}",
            daemon=True,
        )
        self._thread.start()

    def stop(self):
        if self._server is None:
            return
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
        self._server = None
        self._thread = None
