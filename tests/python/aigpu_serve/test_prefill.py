# SPDX-License-Identifier: Apache-2.0
"""Prompt handoffs between independently opened prefill and decode workers."""

from contextlib import contextmanager
from copy import copy, deepcopy
from dataclasses import replace
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_serve import (Closed, Conflict, Decoder, Filters, InvalidModel, InvalidRequest, Limits,
                         ModelConfig, ModelOptions, NumericalError, Request, ResourceLimit, Sampling,
                         StateError, Storage)
from aigpu_serve.adapters import AdapterBank
from aigpu_serve.adapters.catalog import base_namespace
from aigpu_serve.engine import DeadlineExceeded
from aigpu_serve.kv_io import InvalidArchive, Reader, TransferLimits
from aigpu_serve.prefill import ModelIdentity, PrefillOptions, PrefillWorker, Receiver, Ticket

from adapter_fixture import make_adapter
from model_fixture import arrays, base, export


def request(name="a", **kwargs):
    return Request(name, (1, 7, 1, 7, 4, 3, 6, 4, 8), Sampling(
        max_tokens=6, filters=Filters(temperature=0), top_logprobs=2), **kwargs)


@contextmanager
def decoder(family="llama", seed=100, *, page=3, dtype="f32", storage=Storage()):
    config = ModelConfig.from_dict(base(family))
    options = ModelOptions(page_size=page, cache_dtype=dtype, latent_cache=config.latent is not None)
    with Decoder.from_arrays(config, arrays(config, seed), options=options, storage=storage) as model:
        yield model


def issue(worker, job, path, **kwargs):
    with worker.prepare([job], **kwargs) as ready:
        return ready.save(job.name, path, replace=True)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_signature_measures_actual_content_and_policy(self):
        with decoder() as a, decoder() as b, decoder(seed=23) as other, decoder(dtype="f16") as reduced:
            original = ModelIdentity.measure(a)
            self.assertEqual(original, ModelIdentity.measure(b))
            self.assertNotEqual(original.digest, ModelIdentity.measure(other).digest)
            self.assertNotEqual(original.digest, ModelIdentity.measure(reduced).digest)
            self.assertEqual(original.expanded_bytes, a.weights.manifest.expanded_bytes)
            self.assertGreater(original.tensors, 0)
            # Equivalent weights in a sharded safetensors file produce
            # the same identity as an independent in-memory decoder.
            path = self.root / "data"
            export(path, base(), max_shard_bytes=1600)
            with Decoder.open(path, options=a.options) as local:
                self.assertEqual(ModelIdentity.measure(local), original)
            b.attention.split += 1
            self.assertNotEqual(ModelIdentity.measure(b), original)
            b.attention = object()
            with self.assertRaises(InvalidModel):
                ModelIdentity.measure(b)
        with self.assertRaises(Closed):
            ModelIdentity.measure(a)

    def test_fair_chunks_reuse_and_pinned_outputs(self):
        with decoder() as model:
            options = PrefillOptions(chunk=3, batch=2, token_budget=5, compression=2, audit=True)
            jobs = [request(name, namespace=name) for name in ("one", "two", "three")]
            seen = []
            forward = model.forward

            def trace(batch):
                seen.append(tuple(s.work.name for s in batch.spans))
                self.assertEqual(batch.rows, 0)
                return forward(batch)

            with PrefillWorker(model, pages=9, prefix_pages=9, options=options) as worker:
                with patch.object(model, "forward", side_effect=trace), worker.prepare(jobs) as ready:
                    self.assertEqual(ready.stats.forwarded_tokens, 24)
                    self.assertEqual(ready.stats.max_batch, 2)
                    self.assertEqual(ready.stats.max_rows, 5)
                    self.assertEqual(ready.names, ("one", "two", "three"))
                    self.assertEqual(ready["two"].pages, 3)
                    self.assertEqual(ready["two"].tokens, 8)
                    self.assertEqual(ready["two"].namespace, base_namespace("two"))
                    self.assertEqual(seen[:3], [("one", "two"), ("three", "one"), ("two", "three")])
                    buffer = io.BytesIO()
                    receipt = ready.send("two", buffer)
                    self.assertEqual(Reader(io.BytesIO(buffer.getvalue())).verify(), receipt)
                    with self.assertRaises(Conflict):
                        worker.close()
                    with self.assertRaises(Conflict), worker.prepare(jobs):
                        self.fail("nested prefill")
                    for obj in (worker, ready):
                        for fn in (copy, deepcopy):
                            with self.assertRaises(TypeError):
                                fn(obj)
                with self.assertRaises(Closed):
                    ready.send("two", io.BytesIO())
                self.assertEqual(len(worker.cache), 0)
                with worker.prepare(jobs) as again:
                    self.assertEqual(again.stats.cached_tokens, 18)
                    self.assertEqual(again.stats.forwarded_tokens, 6)
                self.assertEqual(model.projected, 0)
                with worker.prepare(jobs, leave=3) as exact:
                    self.assertEqual(exact.stats.cached_tokens, 18)
                    self.assertEqual(exact.stats.calls, 0)
            with self.assertRaises(Closed), worker.prepare(jobs):
                self.fail("closed worker")

    def test_atomic_admission_and_reentrant_inputs(self):
        with decoder() as model, PrefillWorker(model, pages=3) as worker:
            a, b = request(), request("b")
            cases = [
                ([], InvalidRequest), ([a, a], Conflict), ([a, b], ResourceLimit),
                ([replace(a, prompt=(1,))], InvalidRequest), ([object()], InvalidRequest),
                ([replace(a, adapter="offline")], InvalidRequest),
            ]
            for jobs, error in cases:
                with self.assertRaises(error), worker.prepare(jobs):
                    self.fail("bad admission")
                self.assertEqual(len(worker.cache), 0)
                self.assertEqual(model.calls, 0)

            def reenter():
                yield a
                worker.close()

            with self.assertRaises(Conflict), worker.prepare(reenter()):
                self.fail("mutated during admission")
            self.assertFalse(worker.cache.closed)
            with self.assertRaises(InvalidRequest), worker.prepare([a], leave=0):
                self.fail("missing decode input")
            self.assertEqual(worker.cache.pool.available, 3)

    def test_deadlines_failed_output_and_cleanup(self):
        t = [0.]
        with decoder() as model, AdapterBank(model.config) as bank:
            bank.publish("x", make_adapter(model.config))
            a = request(adapter="x", timeout=2.)
            with PrefillWorker(model, pages=4, adapters=bank, clock=lambda: t[0]) as worker:
                run = worker._forward

                def late(work):
                    t[0] += 3
                    return run(work)

                with patch.object(worker, "_forward", side_effect=late), self.assertRaises(DeadlineExceeded):
                    issue(worker, a, self.root / "unwritten")
                self.assertFalse((self.root / "unwritten").exists())
                self.assertEqual(bank.snapshot().references, 0)
                self.assertEqual(worker.cache.pool.available, 4)
                with patch.object(worker._session, "forward", side_effect=NumericalError("input")):
                    with self.assertRaises(NumericalError):
                        issue(worker, a, self.root / "bad")
                self.assertEqual(worker.cache.stats().rollbacks, 1)
                self.assertEqual(bank.snapshot().references, 0)
                with self.assertRaises(FileNotFoundError):
                    issue(worker, a, self.root / "missing" / "path")
                worker.cache.audit()
                self.assertEqual(bank.snapshot().references, 0)
                issue(worker, a, self.root / "ok")
                t[0] = -1
                with self.assertRaises(StateError):
                    issue(worker, a, self.root / "backward")


class EngineHandoffs(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.file = self.root / "prompt.kv"

    def assert_agree(self, actual, gold):
        self.assertEqual(actual.require_success().tokens, gold.require_success().tokens)
        self.assertEqual(actual.finish, gold.finish)
        np.testing.assert_allclose([x.logprob for x in actual.choices], [x.logprob for x in gold.choices],
                                   atol=2.e-6, rtol=2.e-6)

    def test_eager_deferred_and_speculative(self):
        for family in ("llama", "qwen2_moe", "deepseek_v2"):
            for dtype in ("f32", "bf16", "i8"):
                with self.subTest(family=family, dtype=dtype), decoder(family, dtype=dtype) as source, \
                        decoder(family, dtype=dtype) as model:
                    job = request()
                    second = replace(request("b"), prompt=(1, 7, 1, 7, 4, 3, 6, 5, 1))
                    with PrefillWorker(source, pages=4) as worker:
                        ticket = issue(worker, job, self.file, leave=2)
                    self.assertEqual(ticket.tokens, 7)
                    self.assertEqual(Ticket.reopen(self.file), ticket)
                    self.assertEqual(ticket.as_record()["tokens"], 7)
                    self.assertNotIn(str(self.file), str(ticket.as_record()))
                    with source.engine(pages=12, audit=True) as ref:
                        gold = ref.generate([job, second])
                    receiver = Receiver(model)
                    with model.engine(pages=12, receiver=receiver, audit=True,
                                      limits=Limits(speculation=2)) as engine:
                        actual = engine.generate([job, second], prefixes={"a": ticket, "b": ticket})
                        for a, b in zip(actual, gold, strict=True):
                            self.assert_agree(a, b)
                            self.assertEqual(a.usage.cached_tokens, 7)
                        metrics = engine.snapshot()["counters"]
                        self.assertEqual(metrics["prefix_import_bytes"], 2 * ticket.wire_bytes)
                        self.assertEqual(metrics["prefix_imports"], 2)
                        self.assertEqual(metrics["prefix_import_tokens"], 14)
                        self.assertEqual(metrics["prefill_inputs"], 4)
                        engine.audit()

    def test_separate_versions_are_pinned(self):
        with decoder("deepseek_v2") as model, AdapterBank(model.config) as bank:
            old = bank.publish("a", make_adapter(model.config, strength=.3))
            job = request(adapter="a")
            with PrefillWorker(model, pages=4, adapters=bank) as worker:
                ticket = issue(worker, job, self.file)
            receiver = Receiver(model)
            with model.engine(pages=6, adapters=bank, audit=True, receiver=receiver) as engine:
                gold, = engine.generate([job])
                engine.submit(job, prefix=ticket)
                self.assertEqual(engine.adapter_revisions(job.name), (old,))
                bank.publish("a", make_adapter(model.config, seed=14), expected=old.version)
                self.assertEqual(bank.snapshot().retired, 1)
                events = list(engine.stream())
                self.assertEqual([token for event in events for token in event.tokens], list(gold.tokens))
                self.assertEqual(events[-1].usage.cached_tokens, 8)
                self.assertEqual(bank.snapshot().references, 0)
                with self.assertRaises(InvalidArchive):
                    engine.submit_many([request("other"), job], prefixes={"a": ticket})
                self.assertEqual(engine.pending, 0)
                self.assertEqual(bank.snapshot().references, 0)
                engine.audit()

    def test_adapted_namespace_cannot_be_selected_as_plain_text(self):
        with decoder() as model, AdapterBank(model.config) as bank:
            bank.publish("x", make_adapter(model.config))
            with PrefillWorker(model, pages=4, adapters=bank) as worker:
                ticket = issue(worker, request(adapter="x"), self.file)
            with model.engine(pages=8, receiver=Receiver(model)) as engine:
                with self.assertRaises(InvalidArchive):
                    engine.submit(request(namespace=ticket.namespace), prefix=ticket)
                self.assertEqual(engine.pending, 0)
                engine.audit()
            with PrefillWorker(model, pages=4) as plain:
                unadapted = issue(plain, request(), self.file)
            with model.engine(pages=8, receiver=Receiver(model), adapters=bank) as engine:
                result, = engine.generate([request()], prefixes={"a": unadapted})
                self.assertEqual(result.require_success().usage.cached_tokens, 8)

    def test_reject_incompatible_model_or_limits(self):
        with decoder() as source, decoder(seed=2) as model, PrefillWorker(source, pages=4) as worker:
            job = request()
            item = issue(worker, job, self.file)
            with self.assertRaises(InvalidModel):
                model.engine(pages=8, receiver=Receiver(source))
            with model.engine(pages=8, receiver=Receiver(model)) as engine:
                with self.assertRaises(InvalidModel):
                    engine.submit(job, prefix=item)
                self.assertEqual(engine.pending, 0)
            with source.engine(pages=8) as engine:
                with self.assertRaises(InvalidRequest):
                    engine.submit(job, prefix=item)
            receiver = Receiver(source, limits=TransferLimits(wire_bytes=item.wire_bytes-1))
            with source.engine(pages=8, receiver=receiver) as engine:
                with self.assertRaises(ResourceLimit):
                    engine.submit(job, prefix=item)
                self.assertEqual(engine.pending, 0)
            with source.engine(pages=8, receiver=Receiver(source)) as engine:
                for bad in ({"wrong": item}, {"a": None}, {"a": replace(item, tokens=9)},
                            {"a": replace(item, namespace="unrelated")}):
                    with self.assertRaises(InvalidRequest):
                        engine.submit_many([job], prefixes=bad)
                    engine.audit()

    def test_unavailable_or_mutated_file_at_admission_isolated(self):
        job, second = request(), request("b")
        with decoder() as model, PrefillWorker(model, pages=4) as worker, \
                model.engine(pages=12, receiver=Receiver(model), audit=True) as engine:
            for error in ("replace", "remove", "short", "wrong-count", "wrong-size", "different"):
                ticket = issue(worker, job, self.file)
                if error == "wrong-size":
                    ticket = replace(ticket, wire_bytes=ticket.wire_bytes+1)
                if error == "wrong-count":
                    ticket = replace(ticket, tokens=ticket.tokens-1)
                target = replace(job, prompt=(4,) + job.prompt[1:]) if error == "different" else job
                queued = {job.name: ticket}
                engine.submit_many([target, second], prefixes=queued)
                queued.clear()
                if error == "replace":
                    issue(worker, job, self.file, leave=3)
                if error == "remove":
                    self.file.unlink()
                if error == "short":
                    self.file.write_bytes(self.file.read_bytes()[:-3])
                events = list(engine.stream())
                finished = {event.name: event for event in events if event.done}
                self.assertIsInstance(finished["a"].error, InvalidArchive)
                self.assertEqual(finished["a"].usage.model_tokens, 0)
                self.assertIsNone(finished["b"].error)
                self.assertEqual(engine.cache.pool.available, 12)
                engine.audit()
            self.assertEqual(engine.snapshot()["counters"]["prefix_import_errors"], 6)

    def test_cancel_deferred_before_read(self):
        with decoder() as model, PrefillWorker(model, pages=4) as worker, \
                model.engine(pages=5, receiver=Receiver(model), audit=True) as engine:
            job = request("later", priority=-2)
            ticket = issue(worker, job, self.file)
            engine.submit_many([job, request()], prefixes={"later": ticket})
            self.file.unlink()
            engine.step()
            self.assertEqual(engine.inspect(job.name).phase, "waiting")
            self.assertEqual(engine.cancel(job.name).finish, "cancelled")
            self.assertNotIn("prefix_import_errors", engine.snapshot()["counters"])
            self.assertTrue(all(not e.error for e in engine.stream()))
            engine.audit()
            engine.submit(job, prefix=ticket)
            self.assertEqual(engine.close()[0].finish, "cancelled")
            engine.audit()

    def test_failed_import_counts_time_spent_reading(self):
        t = [0.]
        with decoder() as model, PrefillWorker(model, pages=4) as worker:
            ticket = issue(worker, request(), self.file)
            receiver = Receiver(model)

            def unreadable(*args):
                t[0] += .3
                raise InvalidArchive("failed after reading")

            with model.engine(pages=8, clock=lambda: t[0], receiver=receiver, audit=True) as engine:
                with patch.object(receiver, "restore", side_effect=unreadable):
                    result, = engine.generate([request()], prefixes={"a": ticket})
                self.assertIsInstance(result.error, InvalidArchive)
                self.assertAlmostEqual(result.timing.finished - result.timing.submitted, .3)
                engine.audit()

    def test_disk_time_counts_before_first_decode(self):
        job = request(timeout=.2)
        t = [0.]
        with decoder() as model, PrefillWorker(model, pages=4) as worker:
            ticket = issue(worker, job, self.file)
            receiver = Receiver(model)
            real = receiver.restore

            def slow(*args):
                t[0] += .3
                return real(*args)

            with model.engine(pages=8, clock=lambda: t[0], receiver=receiver, audit=True) as engine:
                with patch.object(receiver, "restore", side_effect=slow), \
                        patch.object(model, "forward", side_effect=AssertionError("expired")):
                    result, = engine.generate([job], prefixes={"a": ticket})
                    self.assertIsInstance(result.error, DeadlineExceeded)
                    self.assertEqual(result.usage.cached_tokens, 8)
                    self.assertEqual(result.usage.model_tokens, 0)
                    self.assertEqual(engine.cache.pool.available, 8)


if __name__ == "__main__":
    unittest.main()
