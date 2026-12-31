# SPDX-License-Identifier: Apache-2.0
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
import json
import socket
import threading
import unittest
from unittest.mock import patch

from aigpu_serve import Closed, Conflict, InvalidRequest
from aigpu_serve.http_server import HttpOptions, LocalServer, _Handler
from aigpu_serve.protocol import ApiLimits, encode_json
from service_fixture import Alphabet, body, chat_body, service


def connect(server):
    return HTTPConnection(server.host, server.port, timeout=8)


def send(server, path, data=None, *, headers=None, method=None):
    headers = dict(headers or {})
    method = method or ("GET" if data is None else "POST")
    if isinstance(data, dict):
        data = encode_json(data)
        headers.setdefault("Content-Type", "application/json")
    conn = connect(server)
    try:
        conn.request(method, path, data, headers)
        reply = conn.getresponse()
        result = reply.read()
        return reply, result
    finally:
        conn.close()


@contextmanager
def host(model=None, *, limits=ApiLimits(), **kwargs):
    with service(model, limits=limits) as api:
        with LocalServer(api, HttpOptions(port=0, **kwargs)) as server:
            yield server


def frames(raw):
    data = [line[6:] for line in raw.splitlines() if line.startswith(b"data: ")]
    if not data or data.pop() != b"[DONE]":
        raise AssertionError("missing stream terminator")
    return list(map(json.loads, data))


class HttpTests(unittest.TestCase):
    def test_service_info(self):
        with host() as srv:
            info, data = send(srv, "/health")
            self.assertEqual(info.status, 200)
            self.assertEqual(json.loads(data)["status"], "ok")
            self.assertEqual(int(info.headers["Content-Length"]), len(data))
            self.assertEqual(info.headers["Connection"], "close")
            self.assertTrue(info.headers["X-Request-Id"].startswith("req-"))
            self.assertEqual(send(srv, "/health", method="HEAD")[1], b"")
            models = json.loads(send(srv, "/v1/models")[1])["data"]
            self.assertEqual(models[0]["id"], "local/b2")
            self.assertEqual(json.loads(send(srv, "/v1/models/local%2Fb2")[1]), models[0])
            self.assertEqual(send(srv, "/v1/models/missing")[0].status, 404)
            for path in ("/missing", "/v1/chat", "/v1/completion"):
                self.assertEqual(send(srv, path)[0].status, 404)
            self.assertEqual(send(srv, "/v1/models?x=1")[0].status, 400)
            self.assertEqual(send(srv, "/v1/models", {})[0].status, 405)
            self.assertEqual(send(srv, "/v1/completions")[0].headers["Allow"], "POST")
            self.assertEqual(send(srv, "/health", method="PUT")[0].status, 405)

    def test_nonstream_and_sse(self):
        with host() as srv:
            result, raw = send(srv, "/v1/completions", body())
            self.assertEqual(result.status, 200)
            self.assertEqual(json.loads(raw)["choices"][0]["text"], "bcdef")
            payload = chat_body(guided_choice=["β"], stream=True, stream_options={"include_usage": True})
            reply, data = send(srv, "/v1/chat/completions", payload)
            self.assertEqual(reply.status, 200)
            self.assertEqual(reply.headers.get_content_type(), "text/event-stream")
            chunks = frames(data)
            self.assertEqual(chunks[0]["choices"][0]["delta"]["role"], "assistant")
            text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks[:-1])
            self.assertEqual(text, "β")
            self.assertEqual(chunks[-1]["usage"]["completion_tokens"], 3)

    def test_tokens(self):
        with host() as srv:
            model = {"model": "local/b2"}
            prompt = {"prompt": "猫🐈", "add_bos": True}
            tokens = json.loads(send(srv, "/tokenize", {**model, **prompt})[1])
            self.assertEqual(tokens["count"], 8)
            req = dict(model, tokens=tokens["tokens"])
            self.assertEqual(json.loads(send(srv, "/detokenize", req)[1])["prompt"], prompt["prompt"])
            req = dict(model, messages=chat_body()["messages"])
            self.assertGreater(json.loads(send(srv, "/tokenize", req)[1])["count"], 8)
            for path, payload in (("/tokenize", dict(model, prompt=None)),
                                  ("/detokenize", dict(model, tokens=[259])),
                                  ("/tokenize", dict(req, prompt="also"))):
                self.assertEqual(send(srv, path, payload)[0].status, 400)

    def test_access(self):
        secret = "local-integration-test"
        self.assertNotIn(secret, repr(HttpOptions(api_key=secret)))
        with host(api_key=secret) as srv:
            for headers in ({}, {"Authorization": "Bearer invalid"}):
                reply, raw = send(srv, "/health", headers=headers)
                self.assertEqual(reply.status, 401)
                self.assertEqual(reply.headers["WWW-Authenticate"], "Bearer")
                self.assertNotIn(secret.encode(), raw)
            headers = {"Authorization": "Bearer " + secret}
            self.assertEqual(send(srv, "/health", headers=headers)[0].status, 200)
        for options in (dict(host="0.0.0.0"), dict(host="invalid"), dict(port=70000),
                        dict(api_key="bad key"), dict(max_clients=0)):
            with self.assertRaises(InvalidRequest):
                HttpOptions(**options)

    def test_framing(self):
        path = "/v1/completions"
        with host(limits=ApiLimits(input_bytes=180)) as srv:
            for invalid, headers, expected in (
                (b"{}", {}, 415),
                (b"{}", {"Content-Type": "text/html"}, 415),
                (b"{}", {"Content-Type": "application/json;charset=utf-16"}, 415),
                (b"{}", {"Content-Type": "application/json", "Content-Encoding": "gzip"}, 415),
                (b"{", {"Content-Type": "application/json"}, 400),
                (b"{}", {"Content-Type": "application/json", "Content-Length": "-1"}, 400),
                (b"z"*181, {"Content-Type": "application/json"}, 413),
                (b"{}", {"Content-Type": "application/json", "Transfer-Encoding": "chunked"}, 400),
            ):
                response, data = send(srv, path, invalid, headers=headers)
                self.assertEqual(response.status, expected, data)
                self.assertIn("error", json.loads(data))
            for fields, code in (([], 411), (["Content-Length: 2"]*2, 400)):
                with socket.create_connection((srv.host, srv.port), timeout=3) as sock:
                    lines = ["POST /v1/completions HTTP/1.1", "Host: localhost", *fields,
                             "Content-Type: application/json", "", "{}"]
                    sock.sendall("\r\n".join(lines).encode())
                    self.assertIn(f" {code} ".encode(), sock.recv(1024))

    def test_continue(self):
        with host() as srv, socket.create_connection((srv.host, srv.port), timeout=3) as conn:
            raw = encode_json(body())
            lines = ["POST /v1/completions HTTP/1.1", "Host: localhost", "Expect: 100-continue",
                     f"Content-Length: {len(raw)}", "Content-Type: application/json", "", ""]
            conn.sendall("\r\n".join(lines).encode())
            self.assertIn(b" 100 ", conn.recv(1024))
            conn.sendall(raw)
            self.assertIn(b" 200 ", conn.recv(1024))

    def test_early_responses_counted_once(self):
        with host(limits=ApiLimits(input_bytes=128)) as srv:
            for size, status in ((999, 413), (None, 411), (0, 400)):
                with socket.create_connection((srv.host, srv.port), timeout=5) as sock:
                    lines = ["POST /v1/completions HTTP/1.1", "Host: localhost",
                             "Content-Type: application/json", "Expect: 100-continue"]
                    if size is not None:
                        lines.append(f"Content-Length: {size}")
                    sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
                    data = bytearray()
                    while chunk := sock.recv(4096):
                        data.extend(chunk)
                    self.assertIn(f" {status} ".encode(), data)
            response, data = send(srv, "/v1/completions", body(), headers={"Expect": "100-continue"})
            self.assertEqual(response.status, 200, data)
            srv.close()
            metrics = srv.snapshot()["http"]
            self.assertEqual(metrics["statuses"], {"400": 1, "411": 1, "413": 1, "200": 1})
            self.assertEqual(metrics["latency"]["count"], 4)
            self.assertEqual(metrics["routes"], {"/v1/completions": 4})
            self.assertEqual(metrics["counters"]["responses"], 4)

    def test_metrics(self):
        with host() as srv:
            for _ in range(2):
                send(srv, "/v1/completions", body(prompt="my secret prompt"))
            raw = send(srv, "/stats")[1]
            stats = json.loads(raw)
            self.assertEqual(stats["http"]["statuses"]["200"], 2)
            self.assertEqual(stats["counters"]["finished"], 2)
            self.assertGreater(stats["counters"]["cached_tokens"], 0)
            reply, text = send(srv, "/metrics")
            self.assertEqual(reply.status, 200, text)
            self.assertIn(b'aigpu_serve_model_info{model="local/b2"} 1', text)
            self.assertIn(b'aigpu_serve_http_duration_seconds_bucket{le="+Inf"} 3', text)
            self.assertNotIn(b"my secret prompt", text + raw)
            samples = [line.split()[0] for line in text.splitlines() if not line.startswith(b"#")]
            self.assertEqual(len(samples), len(set(samples)))
        with host(metrics=False) as srv:
            for path in ("/stats", "/metrics"):
                self.assertEqual(send(srv, path)[0].status, 404)

    def test_dispatch_failures(self):
        with host(Alphabet(failure="first")) as srv:
            reply, data = send(srv, "/v1/completions", body())
            self.assertEqual(reply.status, 500)
            self.assertEqual(json.loads(data)["error"]["code"], "execution_error")
            self.assertNotIn(b"sensitive", data)
        with host(Alphabet(failure="late")) as srv:
            reply, data = send(srv, "/v1/completions", body(stream=True))
            self.assertEqual(reply.status, 200)
            chunks = frames(data)
            self.assertEqual(chunks[0]["choices"][0]["text"], "b")
            self.assertIn("error", chunks[-1])
            self.assertNotIn(b"sensitive", data)

    def test_parallel(self):
        with host(max_clients=16) as srv:
            def req(i):
                prompt = chr(65 + i % 18)
                response, data = send(srv, "/v1/completions", body(prompt=prompt, stream=i % 2 == 0))
                if i % 2 == 0:
                    text = "".join(r["choices"][0]["text"] for r in frames(data))
                else:
                    text = json.loads(data)["choices"][0]["text"]
                return response.status == 200 and text == "".join(chr(ord(prompt)+j) for j in range(1, 6))
            with ThreadPoolExecutor(8) as pool:
                self.assertTrue(all(pool.map(req, range(32))))
            self.assertEqual(srv.snapshot()["http"]["statuses"]["200"], 32)

    def test_bounded_connections(self):
        model = Alphabet(blocked=True)
        with host(model, max_clients=1) as srv:
            with ThreadPoolExecutor(1) as pool:
                entry = pool.submit(send, srv, "/v1/completions", body())
                try:
                    self.assertTrue(model.entered.wait(5))
                    rejected, raw = send(srv, "/health")
                    self.assertEqual(rejected.status, 503)
                    self.assertIn("error", json.loads(raw))
                finally:
                    model.release.set()
                self.assertEqual(entry.result()[0].status, 200)
            self.assertEqual(srv.snapshot()["http"]["counters"]["rejected_connections"], 1)

    def test_disconnect(self):
        model = Alphabet(blocked=True)
        with service(model) as api:
            with LocalServer(api, HttpOptions(port=0, heartbeat=.01)) as srv:
                conn = connect(srv)
                conn.request("POST", "/v1/completions", encode_json(body(stream=True, max_tokens=64)),
                             {"Content-Type": "application/json"})
                reply = conn.getresponse()
                self.assertEqual(reply.readline(), b": keep-alive\n")
                reply.close()
                conn.close()
                # Watch for release of the handler while forward is blocked.
                until = threading.Event()
                for _ in range(200):
                    if not srv.snapshot()["http"]["active_connections"]:
                        break
                    until.wait(.01)
                self.assertEqual(srv.snapshot()["http"]["active_connections"], 0)
                model.release.set()
                self.assertTrue(api.dispatcher.wait_idle(5))
                self.assertEqual(len(model.calls), 1)
                self.assertEqual(srv.snapshot()["http"]["counters"]["interrupted"], 1)

    def test_shutdown_waits_for_final_body(self):
        model = Alphabet(blocked=True)
        ready, flush = threading.Event(), threading.Event()
        write = _Handler._write

        def hold_body(handler, data):
            ready.set()
            if not flush.wait(3):
                raise TimeoutError("test flush barrier expired")
            write(handler, data)

        with patch.object(_Handler, "_write", hold_body), host(model) as srv:
            with ThreadPoolExecutor(2) as pool:
                request = pool.submit(send, srv, "/v1/completions", body())
                try:
                    self.assertTrue(model.entered.wait(5))
                    closing = pool.submit(srv.close, grace=0)
                    self.assertTrue(ready.wait(3))
                    # At this point the call is unregistered but the JSON
                    # error has only emitted its headers. Model another
                    # request finishing and waking the shutdown waiter.
                    with srv._server._condition:
                        srv._server._condition.notify_all()
                    with self.assertRaises(TimeoutError):
                        request.result(timeout=.1)
                finally:
                    flush.set()
                    model.release.set()
                response, payload = request.result(timeout=3)
                self.assertEqual(response.status, 409)
                self.assertEqual(json.loads(payload)["error"]["code"], "cancelled")
                closing.result(timeout=3)

    def test_shutdown(self):
        model = Alphabet(blocked=True)
        with service(model) as api:
            srv = LocalServer(api, HttpOptions(port=0))
            self.assertFalse(srv.running)
            srv.start()
            try:
                self.assertFalse(srv.wait(0))
                with self.assertRaises(Conflict):
                    srv.start()
                with ThreadPoolExecutor(1) as pool:
                    request = pool.submit(send, srv, "/v1/completions", body())
                    self.assertTrue(model.entered.wait(5))
                    self.assertEqual(srv.snapshot()["dispatch"]["outstanding"], 1)
                    srv.close(grace=0)
                    response, payload = request.result(timeout=2)
                    self.assertEqual(response.status, 409)
                    self.assertEqual(json.loads(payload)["error"]["code"], "cancelled")
                    self.assertFalse(srv.snapshot()["http"]["active_connections"])
            finally:
                srv.close()
            self.assertTrue(srv.wait(2))
            with self.assertRaises(Closed):
                srv.start()
