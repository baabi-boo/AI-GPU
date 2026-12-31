# SPDX-License-Identifier: Apache-2.0
"""Bounded local HTTP/1.1 transport and server-sent events for B2 inference."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import ipaddress
import re
import socket
import threading
import time
from urllib.parse import unquote
from uuid import uuid4

from .completions import Completions
from .engine import DeadlineExceeded
from .errors import (Closed, Conflict, InvalidRequest, NotFound, ServingError, boolean,
                     check, integer, number, state)
from .observability import TransportMetrics, prometheus
from .protocol import encode_json, read_json


class AuthenticationRequired(ServingError):
    code = "invalid_api_key"
    status = 401


class BodyTooLarge(ServingError):
    code = "request_too_large"
    status = 413


class MediaTypeError(ServingError):
    code = "unsupported_media_type"
    status = 415


class MethodError(ServingError):
    code = "method_not_allowed"
    status = 405


class LengthRequired(ServingError):
    code = "length_required"
    status = 411


def error_payload(exc):
    if isinstance(exc, ServingError) and exc.status < 500:
        record = exc.as_record()
    elif isinstance(exc, Closed):
        record = {"message": "model unavailable", "type": "server_error", "code": "closed"}
    else:
        record = {"message": "model execution failed", "type": "server_error", "code": "execution_error"}
    record["param"] = None
    return {"error": record}


@dataclass(frozen=True, slots=True)
class HttpOptions:
    host: str = "127.0.0.1"
    port: int = 8000
    max_clients: int = 64
    io_timeout: float = 15.
    heartbeat: float = 10.
    api_key: str | None = field(default=None, repr=False)
    metrics: bool = True

    def __post_init__(self):
        try:
            addr = ipaddress.ip_address(self.host)
        except ValueError as exc:
            raise InvalidRequest("host must be a numeric loopback address") from exc
        check(isinstance(self.host, str) and addr.is_loopback, "server only binds to loopback")
        object.__setattr__(self, "port", integer(self.port, "HTTP port", 0, 65535))
        object.__setattr__(self, "max_clients", integer(self.max_clients, "HTTP client limit", 1, 2048))
        object.__setattr__(self, "io_timeout", number(self.io_timeout, "socket timeout", .05, 3600))
        object.__setattr__(self, "heartbeat", number(self.heartbeat, "heartbeat", .001, 3600))
        boolean(self.metrics, "metrics")
        if self.api_key is not None:
            key = self.api_key
            check(isinstance(key, str) and 1 <= len(key) <= 1024 and key.isascii() and
                  key.isprintable() and not any(c.isspace() for c in key), "invalid bearer key")


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128
    allow_reuse_address = True

    def __init__(self, service, options):
        self.address_family = socket.AF_INET6 if ":" in options.host else socket.AF_INET
        self.options = options
        self.service = service
        self.stats = TransportMetrics()
        self._slots = threading.BoundedSemaphore(options.max_clients)
        self._condition = threading.Condition()
        self._clients = {}
        self._interrupt = False
        super().__init__((options.host, options.port), _Handler)

    def snapshot(self):
        result = self.service.dispatcher.snapshot()
        result["http"] = self.stats.snapshot()
        result["guides"] = self.service.endpoint.guides.snapshot()
        return result

    def handle_error(self, request, client_address):
        # Handler exceptions must not print request contents or socket addresses.
        self.stats.transport_error()

    def process_request(self, request, client_address):
        request.settimeout(self.options.io_timeout)
        if not self._slots.acquire(blocking=False):
            self.stats.overloaded()
            body = b'{"error":{"type":"server_error","message":"too many clients"}}'
            head = (b"HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n"
                    b"Content-Type: application/json\r\nRetry-After: 1\r\nContent-Length: ")
            with suppress(OSError):
                request.settimeout(.1)
                request.sendall(head + str(len(body)).encode() + b"\r\n\r\n" + body)
            self.shutdown_request(request)
            return
        with self._condition:
            self._clients[request] = None
            self.stats.connected()
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._release(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._release(request)

    def _release(self, sock):
        with self._condition:
            del self._clients[sock]
            self.stats.disconnected()
            self._slots.release()
            self._condition.notify_all()

    def track(self, sock, call):
        with self._condition:
            self._clients[sock] = call
            interrupt = self._interrupt
        # A handler may have been preparing a request when the drain
        # deadline expired and thus missed the active-exchange snapshot.
        if interrupt and call is not None:
            call.close()

    def drain(self, timeout):
        with self._condition:
            if self._condition.wait_for(lambda: not self._clients, timeout):
                return True
            self._interrupt = True
            pending = tuple(self._clients.items())
        for conn, call in pending:
            if call is not None:
                call.close()
        # Cancelling a waiter unblocks the handler, which can still send
        # a complete JSON error or the SSE terminator. Do not close the
        # socket between its headers and body. Force-close only handlers
        # still stuck in I/O after this bounded cancellation window.
        with self._condition:
            self._condition.wait_for(lambda: not self._clients, .5)
            unfinished = tuple(self._clients)
        for conn in unfinished:
            with suppress(OSError):
                conn.shutdown(socket.SHUT_RDWR)
        with self._condition:
            return self._condition.wait_for(lambda: not self._clients, 1.)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "aigpu-serve"
    sys_version = ""

    def log_message(self, format, *args):
        pass

    def setup(self):
        super().setup()
        self._request_id = "req-" + uuid4().hex
        self._responded = False
        self._sent = 0
        self._streaming = False
        self._route = "invalid"
        self._status = 0
        self._failed = False
        self._start = time.monotonic()

    def _headers(self, status, content_type, length=None):
        state(not self._responded, "response headers already sent")
        self._responded = True
        self._status = status
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Request-Id", self._request_id)
        self.send_header("X-Content-Type-Options", "nosniff")
        if length is not None:
            self.send_header("Content-Length", str(length))
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        if status in (429, 503):
            self.send_header("Retry-After", "1")
        if status == 405:
            self.send_header("Allow", "POST" if self._route in _POST else "GET, HEAD")
        if self._streaming:
            self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

    def handle_one_request(self):
        # The parser and Expect handler can send final responses before
        # method dispatch. Count each connection's one final response here.
        try:
            super().handle_one_request()
        except OSError:
            self._failed = True
        finally:
            self.close_connection = True
            if self._responded or self._failed:
                self.server.stats.response(self._route, self._status or 499,
                                           time.monotonic() - self._start, self._sent,
                                           stream=self._streaming, failed=self._failed)

    def _write(self, data):
        if self.command != "HEAD":
            self.wfile.write(data)
            self._sent += len(data)

    def _send(self, body, *, status=200, content_type="application/json; charset=utf-8"):
        self._headers(status, content_type, len(body))
        self._write(body)

    def _json(self, value, status=200):
        self._send(encode_json(value), status=status)

    def send_error(self, code, message=None, explain=None):
        # HTTP parser failures should use the same framing and should never
        # echo a malformed request line or arbitrary response header data.
        if not self._responded:
            self._json({"error": {"type": "invalid_request", "message": "invalid HTTP request",
                                  "code": "invalid_http", "param": None}}, code)

    def _auth(self):
        key = self.server.options.api_key
        if key is not None:
            values = self.headers.get_all("Authorization", [])
            check(len(values) == 1 and values[0].isascii() and
                  hmac.compare_digest(values[0], "Bearer " + key),
                  "missing or invalid bearer token", AuthenticationRequired)

    def _length(self):
        check("Transfer-Encoding" not in self.headers, "request transfer encoding unsupported")
        check("Content-Encoding" not in self.headers, "encoded request bodies unsupported", MediaTypeError)
        lengths = self.headers.get_all("Content-Length", [])
        check(lengths, "send a content length", LengthRequired)
        check(len(lengths) == 1 and re.fullmatch(r"[0-9]{1,18}", lengths[0]), "invalid content length")
        size = int(lengths[0])
        limit = self.server.service.endpoint.limits.input_bytes
        check(size <= limit, "request body too large", BodyTooLarge)
        check(len(self.headers.get_all("Content-Type", [])) == 1 and
              self.headers.get_content_type() == "application/json" and
              self.headers.get_content_charset("utf-8") in ("utf-8", "utf8"),
              "expected application/json encoded as UTF-8", MediaTypeError)
        return size

    def handle_expect_100(self):
        try:
            self._auth()
            self._path()
            check(self.command == "POST", "expected a POST request")
            self._length()
        except ServingError as exc:
            self._json(error_payload(exc), exc.status)
            return False
        return super().handle_expect_100()

    def _body(self):
        count = self._length()
        raw = bytearray()
        until = time.monotonic() + self.server.options.io_timeout
        try:
            while len(raw) < count:
                remaining = until - time.monotonic()
                if remaining <= 0:
                    raise DeadlineExceeded("request body deadline exceeded")
                self.connection.settimeout(remaining)
                data = self.rfile.read1(min(count - len(raw), 65536))
                check(data, "truncated request body")
                raw.extend(data)
        except TimeoutError as exc:
            raise DeadlineExceeded("request body deadline exceeded") from exc
        finally:
            self.connection.settimeout(self.server.options.io_timeout)
        return read_json(bytes(raw))

    def _path(self):
        check(len(self.path) <= 1024 and "?" not in self.path and "#" not in self.path,
              "expected a relative API path without query parameters")
        if self.path in _POST or self.path in _GET:
            self._route = self.path
        elif self.path.startswith("/v1/models/"):
            self._route = "/v1/models/:id"
        else:
            self._route = "unknown"
            raise NotFound("unknown endpoint")
        if self._route in _POST:
            check(self.command == "POST", "use POST on this endpoint", MethodError)
        else:
            check(self.command in ("GET", "HEAD"), "use GET on this endpoint", MethodError)

    def _get(self):
        endpoint = self.server.service.endpoint
        if self._route == "/health":
            ready = self.server.service.dispatcher.accepting
            self._json({"status": "ok" if ready else "unavailable"}, 200 if ready else 503)
        elif self._route == "/v1/models":
            self._json(endpoint.list_models())
        elif self._route == "/v1/models/:id":
            self._json(endpoint.describe(unquote(self.path[len("/v1/models/"):])))
        elif self._route in ("/metrics", "/stats"):
            check(self.server.options.metrics, "metrics disabled", NotFound)
            stats = self.server.snapshot()
            if self._route == "/metrics":
                content = prometheus(stats, endpoint.name).encode()
                self._send(content, content_type="text/plain; version=0.0.4; charset=utf-8")
            else:
                self._json(stats)
        else:
            raise NotFound("unknown endpoint")

    def _tokenize(self, body):
        endpoint = self.server.service.endpoint
        endpoint.require_model(body.get("model"))
        if self._route == "/detokenize":
            check(set(body) <= {"model", "tokens", "skip_special_tokens"} and
                  isinstance(body.get("tokens"), list), "expected token IDs")
            values = body["tokens"]
            check(len(values) <= endpoint.context, "token list exceeds context")
            output = endpoint.codec.decode(values, skip_special=body.get("skip_special_tokens", True))
            check(len(output.encode()) <= endpoint.limits.output_bytes, "detokenized text too large")
            self._json({"prompt": output})
        else:
            if "messages" in body:
                check(set(body) == {"model", "messages"}, "unexpected chat tokenization field")
                check(endpoint.chat is not None, "no chat template configured")
                ids = endpoint.chat.encode(body["messages"], limit=endpoint.context,
                                           byte_limit=endpoint.limits.input_bytes).ids
            else:
                check(set(body) <= {"model", "prompt", "add_bos"} and "prompt" in body,
                      "expected a text prompt")
                ids = endpoint.codec.encode(body["prompt"], limit=endpoint.context,
                                            bos=body.get("add_bos", endpoint.bos))
            self._json({"tokens": ids, "count": len(ids), "max_model_len": endpoint.context})

    def _sse(self, call):
        for record in call.chunks(heartbeat=self.server.options.heartbeat):
            if not self._responded:
                self._streaming = True
                self._headers(200, "text/event-stream; charset=utf-8")
            self._write(b": keep-alive\n\n" if record is None else b"data: " + encode_json(record) + b"\n\n")
            self.wfile.flush()
        state(self._streaming, "empty event stream")
        self._write(b"data: [DONE]\n\n")

    def _post(self):
        body = self._body()
        if self._route in ("/tokenize", "/detokenize"):
            self._tokenize(body)
            return
        with self.server.service.start(body, chat=self._route == "/v1/chat/completions") as call:
            self.server.track(self.connection, call)
            try:
                if call.plan.streaming:
                    self._sse(call)
                else:
                    self._json(call.response())
            finally:
                self.server.track(self.connection, None)

    def _serve(self):
        self.close_connection = True
        try:
            self._auth()
            self._path()
            if self.command == "POST":
                self._post()
            else:
                self._get()
        except OSError:
            self._failed = True
        except Exception as exc:
            if not self._responded:
                status = exc.status if isinstance(exc, ServingError) else 500
                with suppress(OSError):
                    self._json(error_payload(exc), status)
            elif self._streaming:
                self._failed = True
                with suppress(OSError):
                    self._write(b"data: " + encode_json(error_payload(exc)) + b"\n\ndata: [DONE]\n\n")

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _serve


_GET = {"/v1/models", "/health", "/metrics", "/stats"}
_POST = {"/v1/completions", "/v1/chat/completions", "/tokenize", "/detokenize"}


class LocalServer:
    """Loopback-only listener. The caller owns the dispatcher and its shutdown."""

    def __init__(self, service, options=HttpOptions()):
        check(isinstance(service, Completions), "expected a completion service")
        check(isinstance(options, HttpOptions), "invalid HTTP options")
        check(service.dispatcher.accepting, "model unavailable", Closed)
        self._server = _Server(service, options)
        self._thread = None
        self._closed = False
        self._lock = threading.Lock()
        self.host = options.host
        self.port = self._server.server_address[1]

    @property
    def base_url(self):
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}/v1"

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def snapshot(self):
        return self._server.snapshot()

    def start(self):
        with self._lock:
            check(not self._closed, "HTTP server closed", Closed)
            check(self._thread is None, "HTTP server already started", Conflict)
            thread = threading.Thread(target=self._server.serve_forever, args=(.05,),
                                      name="aigpu-http", daemon=True)
            try:
                thread.start()
            except BaseException:
                self._closed = True
                self._server.server_close()
                raise
            self._thread = thread
        return self

    def wait(self, timeout=None):
        check(self._thread is not None, "HTTP server has not started", Conflict)
        if timeout is not None:
            timeout = number(timeout, "wait timeout", 0, threading.TIMEOUT_MAX)
        self._thread.join(timeout)
        return not self.running

    def close(self, *, grace=2.):
        grace = number(grace, "shutdown grace", 0, 3600)
        with self._lock:
            if not self._closed:
                self._closed = True
                if self.running:
                    self._server.shutdown()
                    self._thread.join()
                self._server.server_close()
        if not self._server.drain(grace):
            raise DeadlineExceeded("request handlers still draining")

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.close()
