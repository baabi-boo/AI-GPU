# SPDX-License-Identifier: Apache-2.0

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from copy import copy, deepcopy
from dataclasses import replace
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import selectors
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from aigpu_serve import Closed, Conflict, InvalidModel, InvalidRequest, ModelConfig, NotFound, ResourceLimit
from aigpu_serve.adapters import load_peft, save_peft
from aigpu_serve.adapters.manifest import LocalModels, Manifest
from aigpu_serve.cli import main
from aigpu_serve.completions import Completions
from aigpu_serve.deployment import CacheOptions, Deployment, LocalCheckpoint, TextOptions
from aigpu_serve.http_server import LocalServer, HttpOptions
from aigpu_serve.model import ModelOptions
from aigpu_serve.parallel import ParallelOptions

from adapter_fixture import make_adapter
from model_fixture import base, export
from test_http import frames, send


class Models(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        data = base(vocab_size=259, max_position_embeddings=128)
        cls.config = ModelConfig.from_dict(data)
        cls.path = cls.root / "adapters.json"
        cls.model = cls.root / "decoder"
        export(cls.model, data, max_shard_bytes=1 << 14)
        cls.factors = {}
        for i, name in enumerate(("first", "second", "later")):
            data = make_adapter(cls.config, seed=437 + i, base_model="tiny/decoder", strength=.22)
            cls.factors[name] = data
            save_peft(cls.root / name, data)

    def setUp(self):
        self.adapter = {"directory": "first", "fingerprint": self.factors["first"].fingerprint}
        self.data = {
            "version": 1, "base_model": "tiny/decoder",
            "adapters": {"private-X": self.adapter, "private-Y": {"directory": "second"}},
            "models": {
                "news/v1": [{"adapter": "private-X"}],
                "mixed": [{"adapter": "private-X", "coefficient": .75},
                          {"adapter": "private-Y", "coefficient": -.25}],
            },
        }
        self.write(self.data)
        self.target = LocalCheckpoint(self.model, options=ModelOptions(page_size=2))
        self.app = Deployment(self.target, name="local", text=TextOptions(byte_offset=3, template="plain"),
                              adapter_manifest=self.path, audit=True, cache=CacheOptions(prefix_pages=12))

    def write(self, value):
        self.path.write_text(json.dumps(value), encoding="utf-8")

    def open(self):
        return self.enterContext(LocalModels(self.path, self.app.name, self.config))

    def update(self):
        self.data["adapters"]["private-X"] = {"directory": "later"}
        self.write(self.data)

    def test_plan_and_identity(self):
        summary = self.app.describe()["adapters"]
        self.assertEqual(summary["adapters"], 2)
        self.assertNotIn("private", repr(summary))
        self.assertNotIn(str(self.root), repr(summary))
        self.assertEqual(summary["models"][0]["versions"], [1, 2])
        with self.app.runtime() as (engine, models):
            self.assertTrue(models.resolve("mixed"))
            self.assertIsNone(models.resolve(self.app.name))
            self.assertEqual(models.summary(), summary)
            self.assertEqual(models.names(), ("local", "mixed", "news/v1"))
            with self.assertRaises(NotFound):
                models.resolve("private-X")
            for f in (copy, deepcopy):
                with self.assertRaises(TypeError):
                    f(models)
        self.assertTrue(engine.closed)
        self.assertTrue(models.bank.snapshot().closed)
        with self.assertRaises(Closed):
            models.reload()

    def test_replacement(self):
        models = self.open()
        old = models.resolve("mixed")
        noop = models.reload()
        self.assertEqual(noop.reused, 2)
        self.assertEqual(models.resolve("mixed"), old)
        self.update()
        record = models.reload()
        self.assertEqual((record.added, record.removed, record.replaced, record.reused), (0, 0, 1, 1))
        with self.assertRaises(Conflict):
            models.bank.acquire((old,))
        self.assertNotEqual(models.resolve("mixed"), old)
        self.assertEqual(models.resolve("mixed").terms[1].version, old.terms[1].version)
        self.data.update(adapters={}, models={})
        self.write(self.data)
        empty = models.reload()
        self.assertEqual(empty.removed, 2)
        self.assertEqual(models.names(), ("local",))
        self.assertEqual(models.bank.snapshot().resident_bytes, 0)

    def test_bad_manifests_preserve_old(self):
        models = self.open()
        original = models.resolve("mixed")
        unchanged = models.summary()
        for change in (
            {"version": 2}, {"version": True}, {"extra": 2}, {"base_model": "wrong"},
            {"budget": {"unknown": False}}, {"budget": {"slots": 24}},
            {"budget": {"limits": {"max_rank": 1}}}, {"budget": {"max_bindings": 0}},
            {"adapters": {}}, {"models": {}}, {"models": {"local": [{"adapter": "private-X"}]}},
            {"models": {"news/v1": []}}, {"models": {"private": [{"adapter": "unknown"}]}},
            {"models": {"a/../b": self.data["models"]["mixed"]}},
            {"models": {"mix": [{"adapter": "private-X", "coefficient": 0}]}},
            {"models": {"mix": [{"adapter": "private-X"}, {"adapter": "private-X"}]}},
            {"models": {"mix": [{"adapter": "private-X", "bogus": 42}]}},
            {"models": {"mix": [{"adapter": "private-X", "coefficient": 1e-100},
                                {"adapter": "private-Y"}]}},
        ):
            self.write({**self.data, **change})
            with self.subTest(change=change), self.assertRaises((InvalidModel, InvalidRequest)):
                models.reload()
            self.assertEqual(models.summary(), unchanged)
            self.assertEqual(models.resolve("mixed"), original)
        self.path.write_text('{"version": 1, "version": 1}')
        with self.assertRaises(InvalidModel):
            models.reload()
        models.bank.audit()

    def test_file_failures(self):
        models = self.open()
        for spec in ({"directory": "../outside"}, {"directory": "first", "url": "ignored"},
                     {"directory": str(self.root / "first")}, {"directory": "missing"},
                     {"directory": "later", "fingerprint": "bad"},
                     {"directory": "later", "fingerprint": "0" * 64}):
            self.data["adapters"]["private-X"] = spec
            self.write(self.data)
            with self.assertRaises(InvalidModel):
                models.reload()
            self.assertEqual(models.generation, 1)
        self.data["adapters"]["private-X"] = {"directory": "later"}
        self.write(self.data)
        with patch("aigpu_serve.adapters.manifest.load_peft", side_effect=[
                self.factors["later"], InvalidModel("invalid second file")]):
            with self.assertRaises(InvalidModel):
                models.reload()
        self.assertEqual(models.bank.get("private-X").fingerprint, self.factors["first"].fingerprint)

    def test_staged_and_retired_budgets(self):
        self.data["budget"] = {"slots": 2, "resident_bytes": 2 * self.factors["first"].nbytes}
        self.write(self.data)
        models = self.open()
        pinned, = models.bank.acquire([models.resolve("mixed")])
        self.update()
        with self.assertRaises(ResourceLimit):
            models.reload()
        self.assertEqual(models.generation, 1)
        models.bank.release(pinned)
        self.assertEqual(models.reload().replaced, 1)
        self.data["budget"]["resident_bytes"] -= 1
        self.write(self.data)
        with self.assertRaises(ResourceLimit):
            self.open()
        self.data["budget"] = {"slots": 1}
        self.write(self.data)
        with self.assertRaises(ResourceLimit):
            Manifest.read(self.path, "local")

    def test_check_workspace_before_publication(self):
        self.data["budget"] = {"limits": {"workspace": 11}}
        self.write(self.data)
        with self.assertRaisesRegex(ResourceLimit, "workspace"):
            self.app.describe()
        self.data["budget"]["limits"]["workspace"] = 12
        self.write(self.data)
        save_peft(self.root / "wider", make_adapter(self.config, base_model="tiny/decoder", rank=3))
        with self.app.serve() as service:
            catalog = service.endpoint.models
            prior = catalog.summary()
            self.data["adapters"]["private-X"] = {"directory": "wider"}
            self.write(self.data)
            with self.assertRaisesRegex(ResourceLimit, "workspace"):
                service.reload_adapters()
            self.assertEqual(catalog.summary(), prior)
            out = service.complete({"model": "mixed", "prompt": "B", "max_tokens": 1})
            self.assertEqual(out["model"], "mixed")

    def test_readers_are_available_during_staging(self):
        models = self.open()
        before = models.resolve("news/v1")
        loading, proceed = Event(), Event()
        self.update()

        def wait(*args, **kwargs):
            loading.set()
            if not proceed.wait(10):
                raise AssertionError("readers blocked by disk access")
            return load_peft(*args, **kwargs)

        with patch("aigpu_serve.adapters.manifest.load_peft", side_effect=wait):
            with ThreadPoolExecutor(1) as pool:
                task = pool.submit(models.reload)
                try:
                    self.assertTrue(loading.wait(5))
                    self.assertEqual(models.resolve("news/v1"), before)
                finally:
                    proceed.set()
                self.assertEqual(task.result(timeout=10).replaced, 1)
        self.assertNotEqual(models.resolve("news/v1"), before)

    def test_out_of_band_replacement(self):
        models = self.open()
        models.bank.publish("third", self.factors["later"])
        with self.assertRaises(Conflict):
            models.reload()

    def test_service_reload_and_stale_plan(self):
        with self.app.serve() as service:
            body = {"model": "news/v1", "prompt": "The news", "max_tokens": 1,
                    "temperature": 0, "guided_choice": ["A"]}
            plan = service.endpoint.plan(body)
            self.assertEqual(plan.model, "news/v1")
            service.complete(body)
            cached = service.complete(body)
            self.assertGreater(cached["usage"]["prompt_tokens_details"]["cached_tokens"], 0)
            self.update()
            self.assertEqual(service.reload_adapters().replaced, 1)
            with self.assertRaisesRegex(Conflict, "^stale adapter version$"):
                service.dispatcher.generate(plan.jobs)
            fresh = service.complete(body)
            self.assertEqual(fresh["model"], "news/v1")
            self.assertEqual(fresh["usage"]["prompt_tokens_details"]["cached_tokens"], 0)
        with replace(self.app, adapter_manifest=None).serve() as plain:
            with self.assertRaises(InvalidRequest):
                plain.reload_adapters()
        with self.assertRaises(InvalidRequest):
            replace(self.app, parallel=ParallelOptions())

    def test_catalog_identity(self):
        original = self.open()
        self.update()
        with self.app.serve() as service:
            # Same model dimensions and version numbers can refer to different weights.
            endpoint = self.app.endpoint(self.config, models=original)
            self.assertEqual(endpoint.require_model("mixed"), service.endpoint.require_model("mixed"))
            with self.assertRaisesRegex(InvalidModel, "same adapter bank"):
                Completions(endpoint, service.dispatcher)
        with replace(self.app, adapter_manifest=None).serve() as plain:
            with self.assertRaisesRegex(InvalidModel, "same adapter bank"):
                Completions(endpoint, plain.dispatcher)

    def test_http_discovery_chat_and_metrics(self):
        with self.app.serve() as service, LocalServer(service, HttpOptions(port=0)) as server:
            response, raw = send(server, "/v1/models")
            self.assertEqual(response.status, 200)
            models = json.loads(raw)["data"]
            self.assertEqual([m["id"] for m in models], ["local", "mixed", "news/v1"])
            self.assertEqual(json.loads(send(server, "/v1/models/news%2Fv1")[1]), models[-1])
            self.assertEqual(send(server, "/v1/models/private-X")[0].status, 404)
            self.assertEqual(send(server, "/v1/models/reload", {})[0].status, 405)
            payload = dict(model="mixed", messages=[{"role": "user", "content": "hello"}],
                           max_tokens=4, temperature=0, guided_choice=["yes"], stream=True)
            response, raw = send(server, "/v1/chat/completions", payload)
            self.assertEqual(response.status, 200, raw)
            parts = frames(raw)
            self.assertTrue(all(chunk["model"] == "mixed" for chunk in parts))
            self.assertEqual("".join(x["choices"][0]["delta"].get("content", "") for x in parts), "yes")
            self.assertEqual(send(server, "/tokenize", {"model": "mixed", "prompt": "Hi"})[0].status, 200)
            self.assertEqual(send(server, "/detokenize", {"model": "mixed", "tokens": [66]})[0].status, 200)
            self.assertTrue(service.dispatcher.wait_idle(timeout=8))
            metrics = send(server, "/metrics")[1]
            self.assertIn(b"aigpu_serve_adapter_bank_visible 2", metrics)
            self.assertIn(b"aigpu_serve_adapter_projections_total", metrics)
            for raw in (metrics, send(server, "/stats")[1], send(server, "/v1/models")[1]):
                self.assertNotIn(b"private-", raw)
                self.assertNotIn(str(self.root).encode(), raw)

    def _cli(self, command, *args, code=0, manifest=True):
        call = [command, str(self.model), *map(str, args)]
        if manifest:
            call += ["--adapter-manifest", str(self.path)]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main(call)
        self.assertEqual(status, code, (call, err.getvalue()))
        self.assertEqual(bool(err.getvalue()), bool(code))
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_cli_selection(self):
        plan, = self._cli("plan", "--byte-offset", 3)
        self.assertEqual(len(plan["adapters"]["models"]), 2)
        raw = ("--ids", "3,6,2,4", "--max-tokens", 4, "--logprobs", 2)
        base_output, = self._cli("generate", *raw)
        adapted, = self._cli("generate", *raw, "--variant", "mixed")
        self.assertNotEqual(adapted["scores"], base_output["scores"])
        text, = self._cli("generate", "--byte-offset", 3, "--prompt", "hello", "--guided-choice", "test",
                          "--variant", "mixed")
        self.assertEqual(text["model"], "mixed")
        self.assertEqual(text["choices"][0]["text"], "test")
        self._cli("generate", *raw, "--variant", "unknown", code=2)
        self._cli("generate", *raw, "--variant", "mixed", manifest=False, code=2)
        self._cli("serve", "--reload-adapters", manifest=False, code=2)

    def test_batch_selection(self):
        path = self.root / "requests.jsonl"
        rows = [{"prompt": "Hello", "guided_choice": ["a"], **extra}
                for extra in ({"model": "news/v1"}, {}, {"model": "mixed", "stream": True})]
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        first, second, *chunks, done, totals = self._cli("batch", path, "--byte-offset", 3)
        self.assertEqual(first["response"]["model"], "news/v1")
        self.assertEqual(second["response"]["model"], "aigpu")
        self.assertTrue(chunks)
        self.assertTrue(all(part["chunk"]["model"] == "mixed" for part in chunks))
        self.assertEqual(done, {"line": 3, "done": True})
        self.assertEqual(totals, {"completed": 3, "failed": 0})

    def test_reload_signal(self):
        command = [sys.executable, "-W", "error", "-m", "aigpu_serve", "serve", str(self.model),
                   "--port", "0", "--byte-offset", "3", "--reload-adapters",
                   "--adapter-manifest", str(self.path)]

        def message(pipe):
            with selectors.DefaultSelector() as poll:
                poll.register(pipe, selectors.EVENT_READ)
                self.assertTrue(poll.select(timeout=25))
                return json.loads(pipe.readline())

        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            try:
                ready = message(child.stdout)
                endpoint = urlsplit(ready["base_url"])
                self.path.write_text("{}")
                child.send_signal(signal.SIGHUP)
                self.assertEqual(message(child.stderr)["status"], "reload_failed")
                self.write({**self.data, "\ud800": None})
                child.send_signal(signal.SIGHUP)
                diagnostic = message(child.stderr)
                self.assertEqual(diagnostic["status"], "reload_failed")
                self.assertIn("unrecognized field", diagnostic["error"])
                self.update()
                child.send_signal(signal.SIGHUP)
                result = message(child.stdout)
                self.assertEqual((result["status"], result["replaced"]), ("reloaded", 1))
                connection = HTTPConnection(endpoint.hostname, endpoint.port, timeout=10)
                try:
                    connection.request("GET", "/v1/models/news/v1")
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(json.load(response)["id"], "news/v1")
                finally:
                    connection.close()
                child.send_signal(signal.SIGTERM)
                out, err = child.communicate(timeout=15)
                self.assertEqual(child.returncode, 0, err)
                self.assertEqual(json.loads(out)["status"], "stopped")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.communicate()


if __name__ == "__main__":
    unittest.main()
