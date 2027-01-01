# SPDX-License-Identifier: Apache-2.0
"""Disk prefix selection and strict, bounded inventory loading."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aigpu_serve import Conflict, InvalidModel, InvalidRequest, Request, ResourceLimit, Sampling
from aigpu_serve.adapters import AdapterBank
from aigpu_serve.cli import main
from aigpu_serve.deployment import Deployment, LocalCheckpoint, TextOptions
from aigpu_serve.engine import DeadlineExceeded
from aigpu_serve.http_server import HttpOptions, LocalServer
from aigpu_serve.kv_io import InvalidArchive, TransferLimits
from aigpu_serve.prefill import (CatalogLimits, CatalogSource, PrefillWorker, PrefixCatalog, Receiver,
                                 Ticket)
from aigpu_serve.prefill.radix import Builder

from adapter_fixture import make_adapter
from model_fixture import base, export
from test_http import send
from test_prefill import decoder, issue, request


class PrefixTree(unittest.TestCase):
    def test_reference_all_orders_and_truncations(self):
        rng = Random(122)
        records = {}
        for i in range(300):
            ids = tuple(rng.randrange(4) for _ in range(rng.randrange(1, 25)))
            scope = rng.choice(("one", "two"))
            records[scope, ids] = Ticket(str(i), "1"*64, "2"*64, scope, len(ids), 200)
        for i in range(3):
            tree = Builder()
            order = list(records)
            rng.shuffle(order)
            for scope, ids in order:
                tree.add(ids, records[scope, ids])
            index = tree.freeze()
            self.assertEqual(set(index.tickets()), set(records.values()))
            self.assertLessEqual(index.shape.vertices, 2 * len(records))
            self.assertLess(index.shape.positions, sum(len(ids) for scope, ids in records))
            for scope, prefix in records:
                prompt = prefix + tuple(rng.randrange(4) for _ in range(5))
                for stop in (0, len(prefix), len(prompt), rng.randrange(len(prompt))):
                    matches = (records[scope, prompt[:n]] for n in range(stop, 0, -1)
                               if (scope, prompt[:n]) in records)
                    self.assertEqual(index.longest(scope, prompt, stop), next(matches, None))
            self.assertIsNone(index.longest("other", (1, 2), 2))

    def test_deep_nonrecursive_index(self):
        tree = Builder()
        ids = (1,) * 1200
        for length in range(len(ids), 0, -1):
            tree.add(ids[:length], Ticket(str(length), "0"*64, "1"*64, "scope", length, 100))
        frozen = tree.freeze()
        self.assertEqual(frozen.shape.depth, 1200)
        self.assertEqual(frozen.shape.positions, 1200)
        self.assertEqual(frozen.longest("scope", ids, 1180).tokens, 1180)
        with self.assertRaises(TypeError):
            frozen.vertices[0].children[1] = 2


class Catalog(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.index = self.root / "index.json"
        self.model = self.enterContext(decoder())
        self.worker = self.enterContext(PrefillWorker(self.model, pages=9))
        self.job = request()
        self.short = issue(self.worker, self.job, self.root / "short.kv", leave=6)
        self.long = issue(self.worker, self.job, self.root / "long.kv", leave=2)
        self.other = issue(self.worker, replace(self.job, namespace="different"), self.root / "other.kv")
        self.files = ["other.kv", "long.kv", "short.kv"]
        self.catalog = PrefixCatalog.build(self.root, self.files)

    def test_published_inventory_is_order_independent(self):
        digest = self.catalog.write(self.index, durable=True)
        ordered = PrefixCatalog.build(self.root, reversed(self.files))
        self.assertEqual(ordered.digest, digest)
        restored = PrefixCatalog.open(self.index, expected_digest=digest)
        self.assertEqual(restored.summary(), self.catalog.summary())
        self.assertEqual(restored.tokens, 18)
        self.assertEqual(restored.shape.positions, 15)
        self.assertEqual(restored.shape.domains, 2)
        self.assertEqual(restored.match(self.short.namespace, self.job.prompt), self.long)
        self.assertEqual(restored.match(self.short.namespace, self.job.prompt, leave=3), self.short)
        self.assertIsNone(restored.match(self.short.namespace, self.job.prompt[:3]))
        self.assertIsNone(restored.match("other", self.job.prompt))
        with self.assertRaises(FileExistsError):
            self.catalog.write(self.index)
        with self.assertRaises(InvalidRequest):
            self.catalog.write(self.short.path)
        with self.assertRaises(InvalidRequest):
            self.catalog.write(self.root / "sibling" / "index.json")
        with self.assertRaises(InvalidArchive):
            PrefixCatalog.open(self.index, expected_digest="f"*64)

    def test_limits_cover_combined_and_individual_cost(self):
        self.catalog.write(self.index)
        record = self.catalog.summary()
        exact = CatalogLimits(index_bytes=record["index_bytes"], entries=3, tokens=18,
                              archive_bytes=record["archive_bytes"], cache_bytes=record["cache_bytes"])
        self.assertEqual(PrefixCatalog.open(self.index, limits=exact).digest, self.catalog.digest)
        for name in ("entries", "tokens", "index_bytes", "archive_bytes", "cache_bytes"):
            smaller = replace(exact, **{name: getattr(exact, name)-1})
            with self.subTest(name=name), self.assertRaises(ResourceLimit):
                PrefixCatalog.open(self.index, limits=smaller)
        with self.assertRaises(ResourceLimit):
            PrefixCatalog.open(self.index, transfers=TransferLimits(max_pages=2))
        with self.assertRaises(InvalidRequest):
            Receiver(self.model, limits=TransferLimits(max_tokens=5), catalog=self.catalog)
        with self.assertRaises(InvalidRequest):
            Receiver(self.model, minimum_saving=2)

    def test_no_mixed_models_or_duplicates(self):
        twin = issue(self.worker, self.job, self.root / "twin.kv", leave=2)
        self.assertEqual(twin.digest, self.long.digest)
        for files in (["twin.kv", "long.kv"], ["short.kv", "short.kv"]):
            with self.assertRaises(Conflict):
                PrefixCatalog.build(self.root, files)
        with decoder(seed=32) as remote, PrefillWorker(remote, pages=8) as worker:
            issue(worker, self.job, self.root / "new.kv")
            with self.assertRaises(InvalidModel):
                PrefixCatalog.build(self.root, ["new.kv", "long.kv"])
            with self.assertRaises(InvalidModel):
                Receiver(remote, catalog=self.catalog)

    def test_malformed_or_changed_catalog(self):
        for item in ("../long.kv", "/tmp/a", "a/b", "", "not utf8\ud800", "bad name", ".hidden", "evil\0"):
            with self.assertRaises(InvalidRequest):
                PrefixCatalog.build(self.root, [item])
        for record in (b'{"version":true,"archives":[]}', b'[]', b'{"version":1,"version":1}',
                       b'{"version":1,"archives":[{"file":"a","sha256":null}]}',
                       b'{"version":1,"archives":[1]}', b'{"version":1,"archives":[],"extra":0}'):
            self.index.write_bytes(record)
            with self.assertRaises(InvalidRequest):
                PrefixCatalog.open(self.index)
        self.index.unlink()
        self.catalog.write(self.index)
        data = self.index.read_bytes()
        self.index.write_bytes(data + b" ")
        with self.assertRaises(InvalidArchive):
            PrefixCatalog.open(self.index)
        self.index.write_bytes(data)
        issue(self.worker, self.job, self.long.path, leave=3)
        with self.assertRaises(InvalidArchive):
            PrefixCatalog.open(self.index)
        self.index.unlink()
        self.index.symlink_to(self.long.path)
        with self.assertRaises(OSError):
            PrefixCatalog.open(self.index)

    def test_choose_longest_eligible_then_prefer_ram(self):
        receiver = Receiver(self.model, catalog=self.catalog, minimum_saving=2)
        with self.model.engine(pages=12, prefix_pages=8, receiver=receiver, audit=True) as engine:
            first, = engine.generate([self.job])
            self.assertEqual(first.require_success().usage.cached_tokens, 7)
            self.long.path.unlink()
            # A previously generated continuation in RAM covers at most
            # six whole-page prompt tokens. A two-token minimum declines
            # the otherwise longer disk candidate, without opening it.
            second, = engine.generate([self.job])
            self.assertEqual(second.require_success().usage.cached_tokens, 6)
            self.assertEqual(first.tokens, second.tokens)
            unknown, = engine.generate([replace(self.job, namespace="unknown")])
            self.assertEqual(unknown.require_success().usage.cached_tokens, 0)
            selected, = engine.generate([replace(self.job, namespace="different")])
            self.assertEqual(selected.require_success().usage.cached_tokens, 8)
            explicit, = engine.generate([self.job], prefixes={"a": self.short})
            self.assertEqual(explicit.require_success().usage.cached_tokens, 3)
            counters = engine.snapshot()["counters"]
            self.assertEqual(counters["prefix_catalog_selected"], 2)
            self.assertEqual(counters["prefix_catalog_declined"], 1)
            self.assertEqual(counters["prefix_catalog_misses"], 1)
            self.assertEqual(counters["prefix_imports"], 3)

    def test_unavailable_selected_archive_isolated(self):
        self.long.path.unlink()
        with self.model.engine(pages=12, receiver=Receiver(self.model, catalog=self.catalog), audit=True) as engine:
            failed, short = engine.generate([self.job, replace(request("b"), prompt=(1, 7, 1, 8, 4))])
            self.assertIsInstance(failed.error, InvalidArchive)
            self.assertEqual(short.require_success().usage.cached_tokens, 3)
            self.assertEqual(engine.cache.pool.available, 12)

    def test_catalog_read_charges_deadline(self):
        clock = [0.]
        receiver = Receiver(self.model, catalog=self.catalog)
        load = receiver.restore

        def delayed(*args):
            clock[0] += .1
            return load(*args)

        with self.model.engine(pages=12, receiver=receiver, clock=lambda: clock[0]) as engine:
            with patch.object(receiver, "restore", side_effect=delayed):
                result, = engine.generate([replace(self.job, timeout=.04)])
            self.assertIsInstance(result.error, DeadlineExceeded)
            self.assertEqual(result.usage.model_tokens, 0)
            self.assertEqual(result.usage.cached_tokens, 7)

    def test_selection_pinned_with_adapter_replacement(self):
        with AdapterBank(self.model.config) as bank, PrefillWorker(self.model, pages=8, adapters=bank) as worker:
            a = bank.publish("x", make_adapter(self.model.config))
            job = replace(self.job, adapter="x")
            issue(worker, job, self.root / "adapted.kv")
            catalog = PrefixCatalog.build(self.root, [*self.files, "adapted.kv"])
            with self.model.engine(pages=8, receiver=Receiver(self.model, catalog=catalog),
                                   adapters=bank, audit=True) as engine:
                engine.submit(job)
                bank.publish("x", make_adapter(self.model.config, seed=220), expected=a.version)
                self.assertEqual(list(engine.stream())[-1].usage.cached_tokens, 8)
                fresh, = engine.generate([job])
                self.assertEqual(fresh.require_success().usage.cached_tokens, 0)
                self.assertEqual(bank.snapshot().references, 0)


class PublishedCatalog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.model = Path(folder.name) / "decoder"
        config = base(vocab_size=259, max_position_embeddings=128)
        export(cls.model, config, max_shard_bytes=16384)

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.index = self.root / "prefixes.json"
        self.options = ("--byte-offset", 3)
        for name, text in (("a.kv", "book."), ("b.kv", "book of.")):
            self.run_cli("prefill", self.model, *self.options, "--prompt", text,
                         "--output", self.root / name)
        summary, = self.run_cli("prefix-index", self.index, "a.kv", "b.kv", "--durable")
        self.summary = summary
        self.inventory = ["--prefix-index", self.index, "--index-sha256", summary["sha256"]]

    def run_cli(self, *argv, expected=0):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(map(str, argv)))
        self.assertEqual(code, expected, (argv, out.getvalue(), err.getvalue()))
        if expected:
            self.assertEqual(out.getvalue(), "")
            self.assertIn("error", json.loads(err.getvalue()))
            return
        self.assertFalse(err.getvalue())
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_verify_and_plan(self):
        summary, = self.run_cli("prefix-index", self.index, "--verify", *self.inventory[-2:])
        self.assertEqual(summary, self.summary)
        info, = self.run_cli("plan", self.model, *self.options, *self.inventory, "--prefix-saving", 3)
        detail = info["prefix_catalog"]
        self.assertFalse(detail["model_identity_checked"])
        self.assertEqual(detail["minimum_saving"], 3)
        self.assertEqual(detail["shape"]["vertices"], 2)
        self.assertNotIn(str(self.root), str(detail))
        for flags in (("--verify", "--durable"), ("--verify", "a.kv"), ("--verify", "--total-bytes", 10),
                      ("--index-sha256", "a"*64), (), ("--verify", "--index-sha256", "a"*64)):
            self.run_cli("prefix-index", self.index, *flags, expected=2)
        for flags in (("--prefix-saving", 3), ("--index-sha256", "0"*64),
                      (*self.inventory, "--prefix-saving", 0),
                      (*self.inventory, "--prefix-archive", self.root / "a.kv")):
            self.run_cli("generate", self.model, *self.options, "--prompt", "book it", *flags, expected=2)

    def test_batched_and_streaming_generation(self):
        source = self.root / "requests.jsonl"
        prompts = ["book of hours", "booking", "unrelated", "book of", "book"]
        source.write_text("".join(json.dumps({"prompt": p, "max_tokens": 2}) + "\n" for p in prompts))
        *answers, stats = self.run_cli("batch", self.model, source, *self.options, *self.inventory)
        self.assertEqual(stats, {"completed": 5, "failed": 0})
        self.assertEqual([a["response"]["usage"]["prompt_tokens_details"]["cached_tokens"] for a in answers],
                         [7, 4, 0, 4, 0])
        events = self.run_cli("generate", self.model, *self.options, *self.inventory, "--stream",
                              "--prompt", "book of days", "--max-tokens", 3, "--prefix-saving", 8)
        self.assertEqual(events[-1]["usage"]["prompt_tokens_details"]["cached_tokens"], 0)

    def test_local_server_keeps_pinned_inventory(self):
        source = CatalogSource(self.index, self.summary["sha256"])
        app = Deployment(LocalCheckpoint(self.model), text=TextOptions(byte_offset=3), prefix_catalog=source)
        with app.serve() as api, LocalServer(api, HttpOptions(port=0)) as server:
            self.index.unlink()
            body = {"model": "aigpu", "prompt": "book of stories", "max_tokens": 1}
            response, raw = send(server, "/v1/completions", body)
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(raw)["usage"]["prompt_tokens_details"]["cached_tokens"], 7)
            response, raw = send(server, "/v1/completions", dict(body, prefix_index=str(self.index)))
            self.assertEqual(response.status, 400)
            self.assertNotIn(bytes(self.index), raw)
            (self.root / "b.kv").unlink()
            response, raw = send(server, "/v1/completions", body)
            self.assertEqual(response.status, 400)
            self.assertNotIn(bytes(self.root), raw)
            response, raw = send(server, "/v1/completions", dict(body, prompt="bookstore"))
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(raw)["usage"]["prompt_tokens_details"]["cached_tokens"], 4)
        with self.assertRaises(FileNotFoundError), app.engine():
            self.fail("missing operator inventory")


if __name__ == "__main__":
    unittest.main()
