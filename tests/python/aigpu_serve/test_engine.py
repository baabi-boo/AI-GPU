# SPDX-License-Identifier: Apache-2.0
import json
import math
import random
import unittest

import numpy as np

from aigpu_serve.decoding import TokenGraph
from aigpu_serve.distribution import Filters
from aigpu_serve.engine import Engine
from aigpu_serve.errors import (Closed, Conflict, InvalidRequest, NotFound, NumericalError,
                                 ResourceLimit, StateError)
from aigpu_serve.geometry import Geometry
from aigpu_serve.metrics import Histogram
from aigpu_serve.requests import Collector, Request
from aigpu_serve.sampling import Sampling
from aigpu_serve.scheduler import Demand, Limits, Scheduler
from aigpu_serve.speculative import ModelDraft, Offer


def request(name, ids, length=5, *, timeout=None, priority=0, namespace="default", **kwargs):
    opts = Sampling(max_tokens=length, filters=Filters(temperature=0.), **kwargs)
    return Request(name, ids, opts, timeout=timeout, priority=priority, namespace=namespace)


class Clock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value

    def advance(self, amount=.025):
        self.value += amount


class Toy:
    """Check actual key reads while advancing a causal checksum prediction."""

    vocab = 13
    geometry = Geometry(2, 1, 1, 1, 3, "f32")
    context = 48

    def __init__(self, *, clock=None, fault=None, successor=False):
        self.clock = clock
        self.fault = fault
        self.successor = successor
        self.calls = []
        self.materialized = []

    def forward(self, batch):
        if self.clock is not None:
            self.clock.advance()
        self.calls.append(tuple((s.work.name, s.work.prefill, s.work.ids) for s in batch.spans))
        self.materialized.append((batch.count, batch.rows))
        values = batch.token_ids[:, None, None].astype("f4")
        positions = batch.positions[:, None, None].astype("f4")
        batch.kv.write_batch(0, values, positions)
        if self.fault == "incomplete":
            return np.zeros((batch.rows, self.vocab))
        if self.fault == "backend":
            raise RuntimeError("hardware interrupted")
        if self.fault == "shape":
            return np.zeros((batch.rows + 1, self.vocab))
        batch.kv.write_batch(1, values + 1000, positions + 1000)
        logits = np.zeros((batch.count, self.vocab))
        for span in batch.spans:
            name = span.work.name
            view = batch.kv.view(name)
            dense = view.materialize(0)
            np.testing.assert_array_equal(np.arange(view.length), dense.values.ravel())
            np.testing.assert_array_equal(view.materialize(1).keys, dense.keys + 1000)
            total = int(dense.keys[:span.position].sum())
            for i, token in zip(range(span.start, span.stop), span.work.ids):
                total += token
                next_id = (token + 1 if self.successor else total + int(batch.positions[i])) % self.vocab
                logits[i, next_id] = 2.
            if self.fault == "nan" and name == "bad":
                logits[span.token_slice, 0] = np.nan
        return batch.select(logits)


def expected(prompt, length):
    seq = list(prompt)
    for _ in range(length):
        seq.append((sum(seq) + len(seq) - 1) % Toy.vocab)
    return tuple(seq[len(prompt):])


class QueueTests(unittest.TestCase):
    def test_large_barrier(self):
        schedule = Scheduler(Limits(max_bypass=1), 8, 100)
        schedule.submit("a", 5)
        schedule.submit("b", 7)
        schedule.submit("c", 1)
        schedule.submit("d", 2)
        self.assertEqual(schedule.admit(), ("a", "c"))
        self.assertEqual(schedule.admit(), ())
        schedule.submit("e", 1, priority=16)
        self.assertEqual(schedule.admit(), ())
        schedule.remove("a")
        self.assertEqual(schedule.admit(), ("b",))
        self.assertEqual(schedule.available, 0)
        schedule.remove("b")
        self.assertEqual(schedule.admit(), ("e", "d"))
        schedule.audit()

    def test_budget(self):
        schedule = Scheduler(Limits(token_budget=6, prefill_chunk=4, max_batch=5,
                                    logit_bytes=8 * 12 * 2, speculation=4), 20, 12)
        for i in range(6):
            schedule.submit(str(i), 3)
        schedule.admit()
        demands = {"0": Demand(lookahead=5), "1": Demand(), "2": Demand(1),
                   "3": Demand(18), "4": Demand(2), "5": Demand(3)}
        seen = set()
        for _ in range(12):
            plan = schedule.plan(demands)
            self.assertLessEqual(plan.tokens, 6)
            self.assertLessEqual(plan.rows, 2)
            self.assertLessEqual(len(plan.names), 5)
            self.assertGreaterEqual(min(g.tokens for g in plan.chunks), 1)
            seen.update(plan.names)
            schedule.advance(plan)
            with self.assertRaises(StateError):
                schedule.advance(plan)
        self.assertEqual(seen, set(demands))
        schedule.audit()

    def test_liveness(self):
        schedule = Scheduler(Limits(token_budget=1, max_batch=1, decode_bonus=8), 2, 24)
        schedule.submit("a", 1, priority=16)
        schedule.submit("b", 1, priority=-16)
        schedule.admit()
        for _ in range(45):
            plan = schedule.plan({"a": Demand(), "b": Demand(10)})
            schedule.advance(plan)
        self.assertGreater(schedule.active["b"].chunks, 0)
        self.assertGreater(schedule.active["a"].chunks, 1)
        schedule.audit()


class EngineTests(unittest.TestCase):
    def test_mixed(self):
        model = Toy()
        limits = Limits(token_budget=5, prefill_chunk=3, max_batch=3, max_sequences=3)
        with Engine(model, pages=18, limits=limits, audit=True) as engine:
            engine.submit(request("a", [1, 2, 3, 4, 5], 7))
            self.assertEqual(engine.inspect("a").phase, "waiting")
            self.assertFalse(engine.step())
            self.assertEqual(engine.inspect("a").remaining_prompt, 2)
            engine.submit(request("b", [3, 1, 9], 4))
            collector = Collector()
            collector.extend(engine.step())
            self.assertEqual(engine.inspect("a").phase, "decode")
            engine.submit(request("c", range(10), 2))
            collector.extend(engine.stream())
            self.assertFalse(engine.pending)
            for name, prompt, length in (("a", [1, 2, 3, 4, 5], 7), ("b", [3, 1, 9], 4), ("c", range(10), 2)):
                result = collector.results[name].require_success()
                self.assertEqual(result.tokens, expected(prompt, length))
                self.assertEqual(result.usage.model_tokens, len(prompt) + length - 1)
            self.assertTrue(any(len({job[1] for job in batch}) == 2 for batch in model.calls))
            self.assertTrue(all(n <= 5 for n, _ in model.materialized))
            self.assertIn((3, 0), model.materialized)
            snapshot = engine.snapshot(trace=True)
            self.assertEqual(snapshot["counters"]["selected_tokens"], 13)
            self.assertEqual(snapshot["counters"]["published_tokens"], 13)
            self.assertEqual(snapshot["finish_reasons"], {"length": 3})
            self.assertTrue(json.dumps(snapshot, allow_nan=False))

    def test_group_admission(self):
        with Engine(Toy(), pages=2, limits=Limits(max_waiting=2), queue_tokens=4) as engine:
            a = request("a", [2, 3], 3)
            for bad, error in ((request("a", [1]), Conflict), (request("b", [15]), InvalidRequest),
                               (request("b", [2], 8), ResourceLimit),
                               (request("b", [1, 2, 3], 2), ResourceLimit)):
                with self.assertRaises(error):
                    engine.submit_many([a, bad])
                self.assertFalse(engine.pending)
            engine.submit_many([a, request("b", [4], 4)])
            with self.assertRaises(ResourceLimit):
                engine.submit(request("c", [2]))
            self.assertEqual(len(engine.step()), 1)
            self.assertEqual(engine.inspect("b").phase, "waiting")
            self.assertEqual(engine.cancel("a").finish, "cancelled")
            self.assertEqual(engine.step()[0].name, "b")
            with self.assertRaises(NotFound):
                engine.cancel("a")
            with self.assertRaises(Conflict):
                engine.generate([])
        self.assertEqual(engine.cache.pool.available, 2)
        with self.assertRaises(Closed):
            engine.step()

    def test_prefix(self):
        prompt = [1, 2, 3, 4, 5, 6]
        with Engine(Toy(), pages=5, prefix_pages=4, audit=True) as engine:
            a, = engine.generate([request("a", prompt, 5)])
            b, = engine.generate([request("b", prompt, 5)])
            c, = engine.generate([request("c", prompt + [7], 5)])
            d, = engine.generate([request("d", prompt, 1, namespace="other")])
            self.assertEqual(a.tokens, b.tokens)
            self.assertEqual(c.tokens, expected(prompt + [7], 5))
            self.assertEqual([x.usage.cached_tokens for x in (a, b, c, d)], [0, 3, 6, 0])
            self.assertEqual(b.usage.model_tokens, len(prompt) + 4 - 3)
            self.assertEqual(c.usage.model_tokens, 5)
            self.assertEqual(engine.snapshot()["counters"]["cached_tokens"], 9)

    def test_failure_splits(self):
        good = Request("good", [1, 3, 4], Sampling(max_tokens=7, seed=999))
        bad = request("bad", [4, 2, 4])
        with Engine(Toy(fault="nan"), pages=8, audit=True) as engine:
            ok, failed = engine.generate([good, bad])
            self.assertIsInstance(failed.error, NumericalError)
            with self.assertRaises(NumericalError):
                failed.require_success()
            self.assertFalse(failed.tokens)
            again, = engine.generate([good])
            self.assertEqual(ok.choices, again.choices)
            self.assertEqual(engine.snapshot()["counters"]["split_retries"], 1)
            self.assertEqual(engine.cache.pool.available, 8)
            self.assertEqual(engine.cache.stats().rollbacks, 2)

    def test_model_errors(self):
        for reason, code in (("backend", "backend_failure"), ("shape", "invalid_model"),
                             ("incomplete", "invalid_state")):
            with self.subTest(reason=reason), Engine(Toy(fault=reason), pages=6, audit=True) as engine:
                result, = engine.generate([request("a", [1, 2], 6)])
                self.assertEqual(result.error.code, code)
                self.assertEqual(result.usage.completion_tokens, 0)
                self.assertEqual(engine.snapshot()["counters"]["failed_forwards"], 1)
                engine.model.fault = None
                result, = engine.generate([request("a", [1, 2], 6)])
                self.assertEqual(result.tokens, expected([1, 2], 6))

    def test_deadline(self):
        clock = Clock()
        with Engine(Toy(clock=clock), pages=8, clock=clock, audit=True,
                    limits=Limits(max_sequences=1), metric_history=2) as engine:
            results = engine.generate([request("fast", [1], 3, timeout=.01),
                                       request("waiting", [2], 3, timeout=.02),
                                       request("live", [1], 4)])
            a, b, c = results
            self.assertEqual((a.finish, b.finish, c.finish), ("timeout", "timeout", "length"))
            self.assertEqual(a.tokens, ())
            self.assertIsNone(b.timing.admitted)
            self.assertAlmostEqual(c.timing.queued, .025)
            self.assertAlmostEqual(c.timing.ttft, .05)
            self.assertAlmostEqual(c.timing.time_per_output(4), .025)
            self.assertEqual(len(engine.snapshot(trace=True)["iterations"]), 2)

    def test_stop_events(self):
        with Engine(Toy(successor=True), pages=8, audit=True) as engine:
            req = request("a", [1], 9, stop=[[3, 4, 5]])
            engine.submit(req)
            events = list(engine.stream())
            self.assertEqual(len(events), 2)
            self.assertEqual(events[0].tokens, (2,))
            self.assertEqual(events[1].matched, (3, 4, 5))
            self.assertEqual(events[1].tokens, ())
            self.assertEqual(events[1].usage.completion_tokens, 4)
            self.assertEqual(events[1].usage.visible_tokens, 1)
            collector = Collector()
            collector.push(events[0])
            with self.assertRaises(StateError):
                collector.push(events[0])
            self.assertEqual(collector.push(events[1]).tokens, (2,))

    def test_deterministic_cohort(self):
        rng = random.Random(37)
        group = [Request(f"request-{i}", [rng.randrange(13) for _ in range(rng.randrange(1, 12))],
                         Sampling(max_tokens=rng.randrange(1, 9), seed=rng.randrange(10000),
                                  filters=Filters(.8, top_k=5), frequency_penalty=.1))
                 for i in range(40)]
        with Engine(Toy(), pages=18, prefix_pages=6, audit=True,
                    limits=Limits(token_budget=5, max_batch=3, prefill_chunk=3)) as engine:
            cohort = engine.generate(group)
            serial = [engine.generate([req])[0] for req in group]
            self.assertEqual([x.tokens for x in cohort], [x.tokens for x in serial])
            self.assertTrue(all(x.finish == "length" for x in cohort))
            self.assertEqual(engine.scheduler.completed, 80)


class SpeculativeEngineTests(unittest.TestCase):
    def test_draft_agreement(self):
        def logits(history):
            pred = (sum(history) + len(history) - 1) % Toy.vocab
            return np.eye(Toy.vocab)[pred] * 2
        req = request("a", [1, 2, 1], 13)
        with Engine(Toy(), pages=5, limits=Limits(speculation=3),
                    drafter=ModelDraft(logits), audit=True) as engine:
            result, = engine.generate([req])
            self.assertEqual(result.tokens, expected(req.prompt, 13))
            self.assertEqual(result.usage.proposed, 9)
            self.assertEqual(result.usage.accepted, 9)
            self.assertEqual(result.usage.model_tokens, 15)
            self.assertEqual(engine.snapshot()["counters"]["iterations"], 4)

    def test_wrong_speculation(self):
        class Wrong:
            def propose(self, sampler, count):
                history = sampler.processor.history.sequence
                wrong = (sum(history) + len(history)) % Toy.vocab
                return [Offer(wrong)] * count
        with Engine(Toy(), pages=20, limits=Limits(speculation=5), drafter=Wrong(), audit=True) as engine:
            a, b = engine.generate([request("a", range(9), 27), request("b", [0, 4, 8], 15)])
            self.assertEqual(a.tokens, expected(range(9), 27))
            self.assertEqual(b.tokens, expected([0, 4, 8], 15))
            self.assertEqual(a.usage.accepted, 0)
            self.assertGreater(a.usage.model_tokens, 35)
            self.assertGreater(engine.snapshot()["speculation"]["rejections"], 30)

    def test_draft_isolation(self):
        class Alternate:
            def propose(self, sampler, count):
                sampler.processor.bias.fill(0)
                sampler.processor.bias_tokens.fill(3)
                sampler.processor.graph.rows[0].pop(1, None)
                sampler.processor.history.forbidden._states[0].edges.clear()
                sampler.stop.patterns._states[0].edges.clear()
                return ()

        graph = TokenGraph([{1: 0, 2: 0, 3: 0}], [0], Toy.vocab)
        params = Sampling(max_tokens=4, filters=Filters(0), bias={1: 10}, forbidden=[[2]], stop=[[1, 1, 1]])
        req = Request("a", [0], params, grammar=graph)
        with Engine(Toy(), pages=4, limits=Limits(speculation=1), drafter=Alternate(), audit=True) as engine:
            result, = engine.generate([req])
            self.assertEqual(result.matched, (1, 1, 1))
            self.assertEqual(result.usage.completion_tokens, 3)
            self.assertFalse(result.tokens)
            self.assertEqual(graph.allowed(0), (1, 2, 3))

    def test_broken_provider(self):
        class Broken:
            def propose(self, sampler, count):
                return [Offer(Toy.vocab)]
        with Engine(Toy(), pages=8, limits=Limits(speculation=3), drafter=Broken(), audit=True) as engine:
            result, = engine.generate([request("a", [1, 2], 5)])
            self.assertEqual(result.finish, "error")
            self.assertEqual(result.usage.visible_tokens, 1)
            self.assertEqual(engine.cache.pool.available, 8)


class HistogramTest(unittest.TestCase):
    def test_buckets(self):
        hist = Histogram([1, 2, 4])
        self.assertIsNone(hist.percentile(.5))
        for value in (.1, 1., 1.1, 1.8, 2., 4., 9.):
            hist.observe(value)
        self.assertEqual(list(hist.cumulative()), [(1, 2), (2, 5), (4, 6), (math.inf, 7)])
        self.assertEqual(hist.percentile(.5), 2)
        self.assertEqual(hist.percentile(.95), 9.)
