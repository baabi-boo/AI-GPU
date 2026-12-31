# SPDX-License-Identifier: Apache-2.0
"""Opt-in B2 CCL host integration. Requires the compiled collective library."""

from concurrent.futures import ThreadPoolExecutor
import copy
from dataclasses import replace
import json
from pathlib import Path
import pickle
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_serve import (Batch, Cache, Closed, Conflict, Decoder, Filters, InvalidModel, InvalidRequest,
                         Limits, ModelConfig, ModelOptions, NumericalError, Request, ResourceLimit,
                         Sampling, Storage, rank)
from aigpu_serve.batch import Work
from aigpu_serve.parallel import (CollectiveFailure, Fabric, Group, Interval, LogitShard, Mesh,
                                  ParallelDecoder, ParallelOptions, Timeline, Transport, distributed_topk)
from model_fixture import arrays, base, export


class CommunicationTests(unittest.TestCase):
    def setUp(self):
        self.settings = Transport(verify_plans=True, check_replicas=True, dies_per_device=2,
                                  local_delay_ns=33, remote_delay_ns=130, local_bytes_per_us=20000,
                                  remote_bytes_per_us=18000, plans=2, trace_events=3)
        self.mesh = Mesh(3, 2, 2, ordering=(8, 7, 6, 0, 5, 1, 2, 3, 11, 10, 9, 4))
        self.service = self.enterContext(Fabric(self.mesh, transport=self.settings))
        self.a = np.arange(35, dtype="f").reshape(5, 7)
        self.group = self.mesh.tensors(0, 1)

    def test_sums_gathers_and_transfers(self):
        items = [self.a, self.a[:, ::-1], self.a.copy()]
        ref = sum(items)
        for _ in range(2):
            np.testing.assert_array_equal(self.service.sum(self.group, items, "test"), ref)
        for axis in 1, 0:
            source = np.split(self.a, [0, 3], axis=axis)
            got = self.service.concat(self.group, source, "test", axis=axis)
            np.testing.assert_array_equal(got, self.a)
        pipeline = self.mesh.stages()
        output = self.service.transfer(pipeline, 0, 1, self.a, "test")
        np.testing.assert_array_equal(output, self.a)
        self.assertFalse(np.shares_memory(self.a, output))
        stats = self.service.snapshot(trace=True)
        self.assertEqual(stats["entries"], 2)
        self.assertEqual(stats["evictions"], 2)
        self.assertEqual(stats["totals"]["cache_hits"], 1)
        self.assertEqual(stats["totals"]["calls"], 5)
        self.assertEqual(stats["lost_events"], 2)
        self.assertEqual([r["sequence"] for r in stats["trace"]], [2, 3, 4])
        self.assertEqual(stats["trace"][-1]["group"], pipeline.ranks)
        self.assertEqual(stats["payload_by_axis"]["pipeline"], self.a.nbytes)
        self.assertEqual(sum(stats["payload_by_axis"].values()), stats["totals"]["payload_bytes"])
        json.dumps(stats)

    def test_native_errors_and_recovery(self):
        with self.assertRaises(InvalidRequest):
            self.service.sum(self.group, [self.a, self.a, self.a[:2]], "uneven")
        with self.assertRaises(InvalidRequest):
            self.service.concat(Group("tensor", (1, 2, 3)), [self.a]*3, "foreign")
        with self.assertRaises(InvalidRequest):
            self.service.transfer(self.mesh.stages(), 0, 0, self.a, "same")
        huge = np.full((2, 3), np.finfo("f").max, "f")
        with self.assertRaises(NumericalError):
            self.service.sum(self.group, [huge]*3, "overflow")
        self.assertGreater(self.service.snapshot()["failures"], 0)
        np.testing.assert_array_equal(self.service.sum(self.group, [self.a]*3, "ok"), self.a * 3)
        tiny = replace(self.settings, rank_bytes=8)
        with Fabric(self.mesh, transport=tiny) as restricted:
            with self.assertRaises(ResourceLimit):
                restricted.sum(self.group, [self.a]*3, "too big")

    def test_broadcast_view_rejected_before_copy(self):
        small = np.broadcast_to(np.float32(2), (3, 7))
        with Fabric(self.mesh, transport=replace(self.settings, rank_bytes=8)) as capped:
            with patch.object(np, "isfinite", side_effect=AssertionError("premature scan")), \
                    patch.object(np, "ascontiguousarray", side_effect=AssertionError("premature copy")):
                for call in (lambda: capped.sum(self.group, [small]*3, "sum"),
                             lambda: capped.transfer(self.mesh.stages(), 0, 1, small, "move"),
                             lambda: capped.scatter_rows(self.group, small, (1, 1, 1), "scatter")):
                    with self.assertRaises(ResourceLimit):
                        call()
        with Fabric(self.mesh, transport=replace(self.settings, total_bytes=128)) as capped:
            with patch.object(np, "isfinite", side_effect=AssertionError("premature scan")):
                with self.assertRaises(ResourceLimit):
                    capped.sum(self.group, [small]*3, "total")
        with Fabric(self.mesh, transport=replace(self.settings, rank_bytes=128)) as capped:
            with patch.object(np, "isfinite", side_effect=AssertionError("premature scan")):
                for gather in (capped.concat, capped.gather_rows):
                    with self.assertRaises(ResourceLimit):
                        gather(self.group, [small]*3, "aggregate")

    def test_lifetime(self):
        for operation in copy.copy, copy.deepcopy, pickle.dumps:
            with self.assertRaises(TypeError):
                operation(self.service)
        with ThreadPoolExecutor(1) as pool:
            with self.assertRaises(Conflict):
                pool.submit(self.service.snapshot).result()
            with self.assertRaises(Conflict):
                pool.submit(self.service.close).result()
        self.service.close()
        self.service.close()
        self.assertTrue(self.service.closed)
        with self.assertRaises(Closed):
            self.service.sum(self.group, [self.a]*3, "closed")

    def test_routing(self):
        group = self.mesh.experts(1)
        rows = [self.a[:3], self.a[3:]]
        ids = [np.array([[0, 1], [1, 0], [0, 1]]), np.array([[1, 0], [1, 0]])]
        weights = [np.full((len(item), 2), .5, "f") for item in rows]

        def call(owner, expert, data):
            self.assertEqual(owner, 1 - expert)
            with self.assertRaises(Conflict):
                self.service.close()
            return data * (expert + 1)

        result = self.service.exchange(group, (1, 0), rows, ids, weights, call, "experts")
        np.testing.assert_array_equal(np.concatenate(result), 1.5 * self.a)
        self.assertEqual(self.service.snapshot()["operations"], {"all_to_all": 2})

    def test_empty_ranks(self):
        zeros = np.empty((0, 7), dtype="f")
        self.assertEqual(self.service.concat(self.group, [zeros]*3, "empty").shape, (0, 21))
        result = self.service.concat(self.group, [zeros, self.a, zeros], "single", axis=0)
        np.testing.assert_array_equal(result, self.a)
        with Fabric(Mesh()) as unit:
            np.testing.assert_array_equal(unit.sum(unit.mesh.tensors(0), [self.a], "noop"), self.a)
            self.assertFalse(unit.snapshot()["operations"])


class ModelTests(unittest.TestCase):
    def create(self, family="deepseek_v3", *, mesh=None, options=None, storage=Storage(), parallel=None,
               pages=64, **kwargs):
        cfg = ModelConfig.from_dict(base(family, **kwargs))
        values = arrays(cfg, seed=1214)
        mesh = mesh or Mesh(3, 2 if cfg.mixture else 1, 2)
        parallel = parallel or ParallelOptions(mesh=mesh, microbatches=3)
        options = options or ModelOptions(page_size=3, expert_chunk=2)
        model = ParallelDecoder.from_arrays(cfg, values, parallel=parallel, options=options,
                                            storage=storage, pages=pages)
        ref = Decoder.from_arrays(cfg, values, options=options, storage=storage)
        return self.enterContext(model), self.enterContext(ref)

    def test_model_variants(self):
        variants = [
            ("llama", dict(mlp_bias=True, tie_word_embeddings=True, attention_bias=True)),
            ("qwen2", dict(use_sliding_window=True, sliding_window=3, max_window_layers=1)),
            ("qwen2_moe", {}), ("deepseek", {}),
            ("deepseek_v2", dict(q_lora_rank=None)), ("deepseek_v3", dict(attn_logit_softcapping=2.)),
        ]
        ids = (1, 3, 5, 8, 2, 4)
        for name, kw in variants:
            with self.subTest(family=name):
                storage = Storage(chunk_bytes=256, cache_bytes=1024)
                model, other = self.create(name, num_hidden_layers=3, storage=storage, **kw)
                a, b = model.logits(ids, chunk=3), other.logits(ids, chunk=3)
                np.testing.assert_allclose(a, b, atol=1.e-6, rtol=3.e-5)
                schedules = model.counters()["communication"]["operations"]
                self.assertGreater(schedules["all_gather"], 0)
                self.assertGreater(schedules["all_reduce"], 0)
                self.assertEqual(schedules["send_receive"], 2)
                if model.config.mixture:
                    self.assertGreater(schedules["all_to_all"], 0)
                report = model.counters()
                self.assertEqual(sum(item["embedding_rows"] for item in report["ranks"]), len(ids))
                self.assertTrue(all(item["macs"] > 0 for item in report["ranks"] if item["embedding_rows"]))
                model.weights.audit()
                model.close()
                other.close()

    def test_vocabulary(self):
        model, ref = self.create("llama", mesh=Mesh(5), tie_word_embeddings=True,
                                 final_logit_softcapping=2.)
        hidden = np.random.default_rng(3).normal(size=(7, 12)).astype("f")
        for start, stop in ((0, 23), (2, 17), (9, 10), (4, 4)):
            full = model.project(hidden, start=start, stop=stop)
            expected = ref.project(hidden, start=start, stop=stop)
            np.testing.assert_allclose(full, expected, atol=5e-7, rtol=2e-6)
        logits = model.project(hidden)
        top = model.topk(hidden, 9)
        oracle = np.argsort(-logits, kind="stable")[:, :9]
        np.testing.assert_array_equal(top.ids, oracle)
        np.testing.assert_array_equal(top.logits, np.take_along_axis(logits, oracle, axis=1))
        zero = np.zeros((1, 3), "f")
        shards = [LogitShard(1, Interval(3, 6), zero), LogitShard(0, Interval(6, 9), zero)]
        np.testing.assert_array_equal(distributed_topk(shards, 4).ids, [[3, 4, 5, 6]])
        with self.assertRaises(InvalidRequest):
            distributed_topk(shards[::-1], 2)

    def test_cache_and_generation(self):
        options = ModelOptions(page_size=3, latent_cache=True, cache_dtype="bf16")
        model, ref = self.create(options=options)
        settings = Limits(prefill_chunk=4, token_budget=12, max_batch=4, speculation=2)
        jobs = tuple(Request("r"+str(i), (1, 3, 4, 2, 4, i), Sampling(max_tokens=5,
                             filters=Filters(temperature=0))) for i in range(4))
        with model.engine(prefix_pages=10, limits=settings, audit=True) as engine:
            first = engine.generate(jobs)
            second = engine.generate(jobs)
            self.assertTrue(all(r.usage.cached_tokens >= 3 for r in second))
            self.assertEqual([r.tokens for r in first], [r.tokens for r in second])
            engine.audit()
        with ref.engine(pages=64, limits=settings) as engine:
            oracle = engine.generate(jobs)
        self.assertEqual([r.require_success().tokens for r in first], [r.require_success().tokens for r in oracle])
        metrics = model.counters(trace=True)
        self.assertGreater(metrics["last_pipeline"]["microbatches"], 1)
        self.assertGreater(metrics["communication"]["totals"]["cache_hits"], 0)
        for index, counts in model.expert_history().items():
            experts = metrics["layers"][str(index)]
            self.assertEqual(sum(counts), sum(experts["owner_counts"]))
            self.assertEqual(sum(counts), 2 * experts["tokens"])

    def test_biased_experts(self):
        for family in ("deepseek_v3", "qwen2_moe"):
            model, ref = self.create(family, mlp_bias=True)
            ids = (1, 7, 2, 4, 9)
            np.testing.assert_allclose(model.logits(ids), ref.logits(ids), atol=2.e-6, rtol=3.e-5)
            self.assertGreater(model.counters()["communication"]["operations"]["all_to_all"], 0)

    def test_shared_ranking(self):
        model, ref = self.create("qwen2_moe")
        prefix = (5, 3, 9)
        choices = ((3, 4), (5,), (6, 8, 2))
        a = rank(model, prefix, choices, chunk=2)
        b = rank(ref, prefix, choices, chunk=2)
        self.assertEqual(a.best.index, b.best.index)
        self.assertEqual(a.forwarded, b.forwarded)
        for one, other in zip(a.items, b.items):
            self.assertEqual(one.index, other.index)
            self.assertAlmostEqual(one.score, other.score, places=5)

    def _batch(self, model, lengths=(2, 1, 4, 3, 1)):
        cache = Cache(model.geometry, 24, vocab=model.vocab, context=model.context)
        work = []
        for i, length in enumerate(lengths):
            key = f"r{i}"
            cache.create(key)
            work.append(Work(key, tuple(range(i+1, i+1+length)), True, True))
        return cache, tuple(work)

    def _execute(self, decoder, cache, work, **kwargs):
        with cache.begin({part.name: part.ids for part in work}) as tx:
            batch = Batch(tx, work)
            return decoder.forward(batch, **kwargs)

    def test_pipeline_observation(self):
        model, oracle = self.create("qwen2_moe", num_hidden_layers=5, mesh=Mesh(2, 2, 3))
        outputs = []

        def run(decoder):
            cache, work = self._batch(decoder)
            observations = []
            with cache:
                logits = self._execute(decoder, cache, work, observe=lambda i, x, stats:
                                       observations.append((i, x.copy(), stats)))
                outputs.append((logits, observations))
                cache.audit()
                for name in cache.names:
                    for layer in range(model.config.layers):
                        cache.view(name).materialize(layer)
            return decoder.last_stats

        a = run(model)
        b = run(oracle)
        self.assertEqual(len(a), len(b))
        for (i, actual, stats), (j, expected, other) in zip(outputs[0][1], outputs[1][1], strict=True):
            self.assertEqual(i, j)
            np.testing.assert_allclose(actual, expected, atol=2e-6)
            self.assertEqual(stats.tokens, other.tokens)
            self.assertEqual(stats.attention.keys(), other.attention.keys())
            if stats.experts:
                self.assertEqual(stats.experts.counts, other.experts.counts)
                self.assertEqual(stats.experts.assignments, other.experts.assignments)
        np.testing.assert_allclose(outputs[0][0], outputs[1][0], atol=2e-6)
        last = model.pipeline.last
        self.assertEqual(last.transfers, 6)
        self.assertEqual(last.transfer_bytes, 2 * 11 * 12 * 4)
        self.assertEqual(last.busy_slots, 9)
        self.assertEqual(last.slots, 15)
        self.assertEqual(len(last.stage_elapsed_ns), 3)
        self.assertGreater(last.peak_observer_bytes, 0)

    def test_partial_layers(self):
        parallel = ParallelOptions(mesh=Mesh(2, 1, 3), stage_lengths=(1, 2, 1), microbatches=2)
        model, oracle = self.create("llama", parallel=parallel, num_hidden_layers=4)
        cache, work = self._batch(model)
        with cache, cache.begin({part.name: part.ids for part in work}) as tx:
            batch = Batch(tx, work)
            plan = Timeline.build(model.layout, batch, 2)
            plan.audit(batch.count)
            self.assertEqual(len(list(plan)), 6)
            hidden = model.embed(batch)
            empty, stats = model.run_layers(hidden, batch, start=1, stop=1)
            self.assertIs(empty, hidden)
            self.assertFalse(stats)
            left, _ = model.run_layers(hidden, batch, stop=2)
            self.assertEqual(model.pipeline.last.transfers, 2)
            right, _ = model.run_layers(left, batch, start=2)
            self.assertEqual(model.pipeline.last.transfers, 2)
            logits = model.project(model.normalize(batch.select(right)))
        other, work = self._batch(oracle)
        with other:
            expected = self._execute(oracle, other, work)
        np.testing.assert_allclose(logits, expected, atol=1.e-6)

    def test_rollback_across_stages(self):
        model, oracle = self.create()
        cache, work = self._batch(model)
        send = model.fabric.transfer
        count = 0

        def fail_second(*args):
            nonlocal count
            count += 1
            if count == 2:
                raise CollectiveFailure("injected second send failure")
            return send(*args)

        with cache:
            with patch.object(model.fabric, "transfer", fail_second):
                with self.assertRaises(CollectiveFailure):
                    self._execute(model, cache, work)
            self.assertEqual(count, 2)
            self.assertEqual(model.pipeline.failures, 1)
            self.assertIsNone(model.pipeline.last)
            self.assertTrue(all(cache.ids(name) == () for name in cache.names))
            cache.audit()
            actual = self._execute(model, cache, work)
            cache.audit()
        other, work = self._batch(oracle)
        with other:
            expected = self._execute(oracle, other, work)
        np.testing.assert_allclose(actual, expected, atol=2e-6)

    def test_observer_budget(self):
        opts = ParallelOptions(mesh=Mesh(2, 1, 2), observer_bytes=16, microbatches=3)
        model, _ = self.create("llama", parallel=opts)
        cache, work = self._batch(model)
        with cache:
            with self.assertRaises(ResourceLimit):
                self._execute(model, cache, work, observe=lambda *args: None)
            self.assertTrue(all(cache.ids(key) == () for key in cache.names))
            self._execute(model, cache, work)
            self.assertEqual(model.counters()["pipeline_failures"], 1)

    def test_cache_capacity_on_every_path(self):
        from aigpu_serve import Engine
        from aigpu_serve.draft_cache import DraftCursor
        from aigpu_serve.pool import PagePool
        target, _ = self.create("llama", pages=1)
        seq = (1, 2, 3, 4)
        with patch.object(PagePool, "__init__", side_effect=AssertionError("premature allocation")):
            for do in (lambda: target.engine(pages=2), lambda: Engine(target, pages=2),
                       lambda: target.logits(seq), lambda: list(target.chunks(seq)),
                       lambda: DraftCursor(target, context=4),
                       lambda: rank(target, (1, 2), [(3, 4, 5)])):
                with self.assertRaises(InvalidRequest):
                    do()
        external, work = self._batch(target, lengths=(2,))
        with external:
            with self.assertRaises(InvalidRequest):
                self._execute(target, external, work)
            external.audit()
        self.assertEqual(target.logits((1, 2, 3)).shape, (3, target.vocab))

    def test_bad_placement(self):
        with self.assertRaises(InvalidModel):
            ParallelOptions(library="/this/path/is/intentionally/absent")
        with self.assertRaises(InvalidRequest):
            ParallelOptions(mesh=Mesh(2, 2, 2), stage_lengths=(1, 2), layer_costs=(1, 2, 1))
        target, _ = self.create()
        with self.assertRaises(InvalidRequest):
            target.engine(pages=target.layout.pages+1)
        target.close()
        self.assertTrue(target.fabric.closed)

    def test_tied_expanded_parameters(self):
        with TemporaryDirectory() as folder:
            reference = Path(folder) / "ref"
            export(reference, base("llama", tie_word_embeddings=True))
            with ParallelDecoder.open(reference, parallel=ParallelOptions(mesh=Mesh(2, 1, 2))) as reader:
                self.assertIsNotNone(reader.layout.inventory.aliases.get("lm_head.weight"))
                self.assertGreater(reader.layout.as_record()["total_weight_bytes"],
                                   reader.weights.manifest.expanded_bytes)
                result = reader.logits((1, 2, 5))
            self.assertEqual(result.shape, (3, 23))


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "moe"
        export(self.root, base("qwen2_moe", vocab_size=259, max_position_embeddings=128),
               max_shard_bytes=16384)
        self.settings = ParallelOptions(mesh=Mesh(3, 2, 2), microbatches=3)

    def test_dispatch_with_experts(self):
        from aigpu_serve.deployment import CacheOptions, Deployment, LocalCheckpoint, TextOptions
        from aigpu_serve.http_server import HttpOptions, LocalServer
        from test_http import frames, send
        app = Deployment(LocalCheckpoint(self.root), parallel=self.settings, name="my/model",
                         cache=CacheOptions(prefix_pages=10), audit=True,
                         text=TextOptions(byte_offset=3, template="plain"))
        with app.serve() as service:
            with LocalServer(service, HttpOptions(port=0)) as server:
                payload = dict(prompt=["hello world", "hi", "other"], model=app.name, temperature=0,
                               max_tokens=5, guided_choice=["yes"], stream=True,
                               stream_options={"include_usage": True})
                reply, content = send(server, "/v1/completions", payload)
                self.assertEqual(reply.status, 200, content)
                chunks = frames(content)
                self.assertEqual(chunks[-1]["usage"]["completion_tokens"], 12)
                for index in range(3):
                    actual = "".join(choice["text"] for part in chunks for choice in part["choices"]
                                     if choice["index"] == index)
                    self.assertEqual(actual, "yes")
        with app.engine() as worker:
            self.assertIsInstance(worker.model, ParallelDecoder)
        self.assertTrue(worker.model.fabric.closed)

    def test_commands(self):
        import subprocess
        import sys
        import os

        def run(*args):
            return subprocess.run([sys.executable, "-W", "error", "-m", "aigpu_serve", "generate",
                                   self.root, "--ids", "1,5,7,2", "--max-tokens", "4", *args],
                                  capture_output=True, check=True, timeout=45).stdout

        args = ("--tensor-parallel", "2", "--expert-parallel", "2", "--pipeline-parallel", "2",
                "--ccl-library", os.environ["AIGPU_CCL_LIBRARY"], "--verify-ccl", "--ccl-plan-cache", "8")
        expected = json.loads(run())
        actual = json.loads(run(*args))
        self.assertEqual(actual["tokens"], expected["tokens"])
        self.assertEqual(actual["usage"], expected["usage"])
        stats = actual["parallel"]["communication"]
        self.assertEqual(set(stats["operations"]), {"all_reduce", "all_gather", "all_to_all", "send_receive",
                                                     "scatter", "gather"})
        self.assertLessEqual(stats["entries"], 8)
        stream = [json.loads(line) for line in run(*args, "--stream").splitlines()]
        self.assertEqual(stream[-1]["parallel"]["communication"]["operations"], stats["operations"])
        self.assertEqual([token for part in stream for token in part["tokens"]], expected["tokens"])

    def test_beam_command(self):
        import os
        import subprocess
        import sys

        def run(*extra):
            argv = [sys.executable, "-B", "-W", "error", "-m", "aigpu_serve", "beam", self.root,
                    "--prompt", "pick", "--byte-offset", "3", "--guided-regex", "(tea|cup|kettle)",
                    "--width", "4", "--results", "3", "--max-tokens", "8", "--stream",
                    "--decode-batch", "2", "--prefill-chunk", "3", "--audit", *extra]
            result = subprocess.run(argv, capture_output=True, check=True, timeout=45)
            return [json.loads(line) for line in result.stdout.splitlines()]

        *host, reference = run()
        *mesh, final = run("--tensor-parallel", "2", "--expert-parallel", "2",
                           "--pipeline-parallel", "2", "--ccl-library", os.environ["AIGPU_CCL_LIBRARY"],
                           "--verify-ccl", "--microbatches", "2")
        self.assertEqual(host, mesh)
        self.assertEqual(final["usage"], reference["usage"])
        self.assertGreater(final["model_counters"]["communication"]["operations"]["all_to_all"], 0)
        self.assertEqual({p["text"] for p in final["choices"]}, {"tea", "cup", "kettle"})
        for path, expected in zip(final["choices"], reference["choices"], strict=True):
            self.assertEqual(path["tokens"], expected["tokens"])
            self.assertAlmostEqual(path["score"], expected["score"], delta=3.e-6)

    def test_early_limits(self):
        from aigpu_serve.deployment import Deployment, LocalCheckpoint, TextOptions
        app = Deployment(LocalCheckpoint(self.root), parallel=replace(self.settings, rank_resident_bytes=16),
                         text=TextOptions(byte_offset=3))
        with self.assertRaises(ResourceLimit):
            with app.engine():
                self.fail("impossible placement was accepted")
        with self.assertRaises(ResourceLimit):
            app.describe()


if __name__ == "__main__":
    unittest.main()
