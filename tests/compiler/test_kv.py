# SPDX-License-Identifier: Apache-2.0
"""Streaming cache semantics, scalar chronologies, independent checks and prefill continuity."""

from dataclasses import replace
import itertools
import json
import unittest

import numpy as np

from aigpu_cc import InvalidIR, Tensor, kv, rv64
from aigpu_cc.ir import dumps, loads
from aigpu_cc.reference import Limits
from test_kv_simx import example, proposal


def layer(**changes):
    base = dict(batch=2, heads=4, kv_heads=2, width=5, values=3, chunk=3, capacity=4)
    return kv.Spec(**{**base, **changes})


class Geometry(unittest.TestCase):
    def test_roundtrip(self):
        for low in (False, True):
            stream = example(low)
            spec = stream.plan.spec
            self.assertEqual(spec, kv.Spec.loads(spec.dumps(pretty=True)))
            self.assertEqual(spec.digest, kv.Spec.loads(spec.dumps()).digest)
            self.assertEqual(stream.plan.graph, loads(dumps(kv.lower(spec))))
            self.assertEqual(stream.plan.describe()["io_bytes"], stream.plan.io_bytes)
            self.assertEqual(stream.plan.graph.types["context"], spec.context)
            self.assertEqual(spec.group_size, 2)
            self.assertEqual(spec.mask.shape, (2, 1 if low else 2, 3, 7))
            self.assertEqual(len([n for n in stream.plan.graph.nodes if n.kind == "gather"]), 2)
            self.assertEqual(len([n for n in stream.plan.graph.nodes if n.kind == "attention"]), 1)

    def test_bad_spec(self):
        for changes in ({"batch": 0}, {"kv_heads": 3}, {"dtype": "i8"}, {"layout": "batch"},
                        {"width": 0}, {"chunk": -1}, {"history": 5}, {"values": False},
                        {"scale": 0.}, {"scale": float("inf")}, {"rotary": kv.Rotary(6)},
                        {"slopes": [.3]}, {"slopes": [-1.]*4}, {"capacity": 1 << 20},
                        {"capacity": 20000, "chunk": 4000}, {"heads": 65537}):
            with self.subTest(changes=changes), self.assertRaises(InvalidIR):
                layer(**changes)
        for args in (dict(width=3), dict(width=4, theta=0.), dict(width=4, interleaved=1)):
            with self.assertRaises(InvalidIR):
                kv.Rotary(**args)
        spec = layer()
        for raw in ("[]", '{"format":"invalid","spec":{}}', json.dumps(spec.describe())):
            with self.assertRaises(InvalidIR):
                kv.Spec.loads(raw)
        with self.assertRaisesRegex(InvalidIR, "limit"):
            kv.Plan(spec, Limits(max_work=1))

    def test_rotary_spacing(self):
        r = kv.Rotary(8, theta=16, stretch=2.)
        self.assertEqual([r.frequency(i) for i in range(4)], [.5, .25, .125, .0625])
        with self.assertRaises(InvalidIR):
            r.frequency(4)
        s = layer(width=8, rotary=r)
        p = kv.Plan(s)
        state = p.empty(position=(2**30, 2**31))
        x = p.step(state, proposal(s, 3))
        cos = x.inputs["cosine"].array()
        self.assertNotEqual(cos[0, 0, 0, 0], cos[0, 0, 1, 0])
        y = kv.check(x)
        self.assertEqual(y.state.position, (2**30+3, 2**31+3))
        last = p.empty(position=(kv.MAX_POSITION-2, 5))
        with self.assertRaisesRegex(InvalidIR, "absolute token limit"):
            p.step(last, x.chunk)

    def test_boundaries_analytic(self):
        s = layer(history=2)
        plan = kv.Plan(s)
        for initial in (0, 1, 4):
            for active in range(s.chunk+1):
                state = kv.State(s, plan.empty().buffers, (initial, 0))
                chunk = proposal(s, 4, (active, 0))
                step = plan.step(state, chunk)
                count = 0
                for row in range(s.chunk):
                    span = step.visible(0, row)
                    if row < active:
                        self.assertEqual(span, (max(0, initial+row-2), initial+row+1))
                        count += span[1]-span[0]
                    else:
                        self.assertIsNone(span)
                self.assertEqual(step.scores, count*s.heads)
                self.assertIsNone(step.visible(1, 0))
                self.assertEqual(step.scores, kv.Stream(plan, state, [chunk]).progress[0].visible)


class State(unittest.TestCase):
    def test_exact_suffix_and_rejected_tokens(self):
        spec = layer(capacity=2, history=1)
        p = kv.Plan(spec)
        old = p.empty()
        first = proposal(spec, 1, (3, 2), (2, 1))
        result = kv.check(p.step(old, first))
        self.assertEqual(result.state.interval(0), (0, 2))
        self.assertEqual(result.state.interval(1), (0, 1))
        for i, n in enumerate(first.accept):
            np.testing.assert_array_equal(result.state.view(i, "past_key"), first.features["key"].array()[i, :, :n])
        more = proposal(spec, 2, (2, 3), (0, 3))
        second = kv.check(p.step(result.state, more))
        np.testing.assert_array_equal(second.state.view(0, "past_key"), result.state.view(0, "past_key"))
        np.testing.assert_array_equal(second.state.view(1, "past_value"), more.features["value"].array()[1, :, 1:])
        self.assertEqual(second.state.evicted, (0, 2))
        self.assertEqual(second.state.interval(1), (2, 4))
        self.assertEqual(second.lane(0).shape, (4, 2, 3))
        self.assertEqual(second.lane(0, accepted_only=True).shape, (4, 0, 3))

    def test_fork_reset_and_rewind(self):
        s = layer()
        p = kv.Plan(s)
        initial = p.empty(position=(3, 8))
        accepted = kv.check(p.step(initial, proposal(s, 8))).state
        self.assertEqual(accepted.rewind([3, 3]), initial)
        fork = accepted.remap((1, 1))
        self.assertEqual(fork.position, (11, 11))
        self.assertEqual(fork.origin, (8, 8))
        np.testing.assert_array_equal(fork.view(0, "past_value"), fork.view(1, "past_value"))
        reset = fork.remap((None, 0))
        self.assertEqual(reset.position, (0, 11))
        self.assertEqual(reset.valid, (0, 3))
        self.assertEqual(reset.view(0, "past_key").shape, (2, 0, 5))
        evicted = kv.check(p.step(fork, proposal(s, 1))).state
        self.assertEqual(evicted.evicted, (2, 2))
        with self.assertRaisesRegex(InvalidIR, "evicted"):
            evicted.rewind((0, 1))
        for parents in ([], [0, -1], [True, None], [0, 2]):
            with self.assertRaises(InvalidIR):
                accepted.remap(parents)

    def test_invalid_buffers(self):
        s = layer()
        empty = kv.State.empty(s)
        for value in (-0., 1., float("nan"), float("inf")):
            data = {**empty.buffers, "past_key": Tensor.splat(s.cache["past_key"], value)}
            with self.assertRaises(InvalidIR):
                kv.State(s, data, [0, 0])
        for position in ([1], [0, -1], [0, True], [0, kv.MAX_POSITION+1]):
            with self.assertRaises(InvalidIR):
                kv.State(s, empty.buffers, position)
        with self.assertRaises(InvalidIR):
            kv.State(s, empty.buffers, [2, 0], origin=[3, 0])

    def test_ragged_feature_packing(self):
        for dtype, layout in itertools.product(("fp32", "bf16", "fp16"), ("row", "column")):
            s = layer(dtype=dtype, layout=layout)
            chunk = proposal(s, 18, (2, 0), (1, 0))
            lanes = [chunk.unpack(i) for i in range(2)]
            self.assertIsNone(lanes[1])
            packed = kv.Chunk.pack(s, lanes, accept=chunk.accept)
            self.assertEqual(packed.unpack(0), lanes[0])
            self.assertEqual(packed.active, chunk.active)
            p = kv.Plan(s)
            compare = rv64.Tolerance(rtol=.02, atol=.005)
            a = kv.check(p.step(p.empty(), chunk), tolerance=compare)
            b = kv.check(p.step(p.empty(), packed), tolerance=compare)
            self.assertEqual(a.state, b.state)
            self.assertEqual(a.context, b.context)

    def test_invalid_chunk(self):
        s = layer()
        chunk = proposal(s, 1, (3, 1))
        with self.assertRaisesRegex(InvalidIR, "more"):
            chunk.commit((2, 2))
        with self.assertRaises(InvalidIR):
            kv.Chunk.pack(s, [None])
        with self.assertRaises(InvalidIR):
            kv.Chunk.pack(s, [None, chunk.features])
        bad = {**chunk.features, "query": Tensor.splat(s.features["query"], float("nan"))}
        with self.assertRaisesRegex(InvalidIR, "finite"):
            kv.Chunk(s, bad)
        with self.assertRaises(TypeError):
            chunk.features["value"] = bad["value"]
        p = kv.Plan(s)
        with self.assertRaises(InvalidIR):
            p.step(p.empty(), proposal(layer(values=5), 3))


class Semantics(unittest.TestCase):
    def test_accepted_and_proposed(self):
        s = layer(rotary=kv.Rotary(4), slopes=(.01, .04, .08, .1))
        plan = kv.Plan(s)
        initial = plan.empty(position=(2, 20))
        chunk = proposal(s, 93, (3, 2))
        partial = chunk.commit((0, 1))
        a = kv.check(plan.step(initial, chunk))
        b = kv.check(plan.step(initial, partial))
        self.assertEqual(a.context, b.context)
        self.assertNotEqual(a.state, b.state)
        self.assertEqual(a.state.rewind((3, 1)), b.state)
        np.testing.assert_array_equal(b.lane(0), a.lane(0))

    def test_relative_bias(self):
        s = kv.Spec(1, 2, 1, 1, 1, 3, 2, slopes=(0., 1.))
        p = kv.Plan(s)
        values = {k: Tensor.splat(t, 0.) for k, t in s.features.items()}
        values["value"] = Tensor.from_array(np.arange(3).reshape(1, 1, 3, 1), s.features["value"])
        step = p.step(p.empty(position=[9]), kv.Chunk(s, values))
        first = kv.trace(step, 0, 0, 2)
        second = kv.trace(step, 0, 1, 2)
        self.assertEqual(first.probabilities, (1/3,)*3)
        self.assertEqual(first.peak, 9)
        self.assertEqual(second.peak, 11)
        self.assertEqual(second.scores, (-2., -1., 0.))
        self.assertGreater(first.entropy, second.entropy)
        self.assertEqual(second.describe()["first"], 9)
        values = kv.check(step).lane(0)
        self.assertEqual(values[0, -1, 0], 1.)
        self.assertAlmostEqual(values[1, -1, 0], np.dot(second.probabilities, np.arange(3)), places=5)

    def test_context_and_state_checks(self):
        stream = example()
        step = stream.turns[0].prepare(stream.plan, stream.initial)
        outputs = step.reference()
        for name in ("next_key", "next_value", "next_valid"):
            with self.subTest(name=name), self.assertRaises(rv64.Mismatch):
                fake = Tensor.splat(outputs[name].type, 1)
                kv.validate(step, {**outputs, name: fake}, tolerance=rv64.Tolerance(1.e6, 1.e6))
        with self.assertRaisesRegex(InvalidIR, "inactive"):
            kv.validate(step, {**outputs, "context": Tensor.splat(step.spec.context, .1)},
                        tolerance=rv64.Tolerance(atol=1.))
        with self.assertRaisesRegex(InvalidIR, "occupancy"):
            step.transition({**outputs, "next_valid": Tensor.splat(step.spec.counter, 0)})
        with self.assertRaisesRegex(InvalidIR, "padded"):
            kv.trace(step, 1, 0, 2)
        with self.assertRaises(InvalidIR):
            kv.check(step, tolerance=rv64.Tolerance(equal_nan=True))
        with self.assertRaises(InvalidIR):
            kv.execute(step, None, None, None)
        with self.assertRaises(InvalidIR):
            kv.replay(step, None, None, expected_sha256=None)

    def test_generated_matrix(self):
        for kind, layout, history in itertools.product(("fp16", "bf16", "fp32"), ("row", "column"), (0, 2, 4)):
            spec = layer(dtype=kind, layout=layout, history=history, rotary=kv.Rotary(4, interleaved=True))
            plan = kv.Plan(spec)
            s = plan.empty(position=(7, 981))
            for i, length in enumerate(((3, 2), (3, 0), (1, 3))):
                x = proposal(spec, 123+i, length)
                step = plan.step(s, x)
                ok = kv.check(step, tolerance=rv64.Tolerance(.01, .004))
                self.assertTrue(all(c.passed for c in ok.comparisons))
                if not history:
                    for lane, count in enumerate(length):
                        source = x.features["value"].array()[lane, :, :count]
                        np.testing.assert_array_equal(ok.lane(lane), source.repeat(2, axis=0))
                s = ok.state


class Scheduling(unittest.TestCase):
    def test_progress(self):
        stream = example()
        result = stream.verify()
        stats = result.describe()
        self.assertEqual(stats["target"], "reference")
        self.assertEqual(stats["stream"]["queries"], 17)
        self.assertEqual(stats["stream"]["accepted"], 11)
        self.assertEqual(stats["stream"]["visible_scores"], 102)
        self.assertEqual(stats["stream"]["evictions"], 4)
        self.assertEqual(result.final.position, (18, 1))
        self.assertEqual(result.final.valid, (4, 1))
        self.assertEqual(result.digest, stream.verify().digest)
        self.assertNotEqual(stats["result_sha256"], result.final.digest)
        self.assertEqual(result.steps[0].describe()["target"], "reference")
        with self.assertRaises(InvalidIR):
            kv.Result(stream, result.steps[:1])
        with self.assertRaises(InvalidIR):
            kv.Result(stream, tuple(reversed(result.steps)))

    def test_limits(self):
        stream = example()
        for key in kv.Limits.__slots__:
            with self.subTest(key=key), self.assertRaises(InvalidIR):
                kv.Stream(stream.plan, stream.initial, stream.turns, limits=kv.Limits(**{key: 1}))
        step = stream.turns[0].prepare(stream.plan, stream.initial)
        for key in kv.Budget.__slots__:
            budget = kv.Budget(**{key: 1})
            with self.assertRaises(InvalidIR):
                kv.oracle(step, budget=budget)
            with self.assertRaises(InvalidIR):
                stream.verify(budget=budget)
        with self.assertRaises(InvalidIR):
            kv.Turn(step.chunk, parents=(0, 2))
        with self.assertRaises(InvalidIR):
            kv.Stream(stream.plan, stream.initial, [])
        with self.assertRaises(InvalidIR):
            kv.Stream(stream.plan, stream.initial, [proposal(layer(), 3)])

    def test_rechunk_and_prefill(self):
        spec = layer(chunk=3, capacity=8, history=4, layout="column")
        plan = kv.Plan(spec)
        rng = np.random.default_rng(198)
        arrays = {}
        for name, t in spec.features.items():
            shape = (*t.shape[:2], 11, t.shape[-1])
            arrays[name] = Tensor.from_array(rng.normal(0., .25, shape), replace(t, shape=shape))
        lengths = (9, 4)
        initial = plan.empty(position=(11, 20))
        prompt = kv.Prefill(plan, initial, arrays, lengths)
        self.assertEqual(prompt.describe()["unused_queries"], 9)
        result = prompt.stream.verify()
        self.assertEqual(len(result.steps), 3)
        self.assertEqual(result.final.position, (20, 24))
        context = prompt.assemble(result)
        for row, n in enumerate(lengths):
            self.assertTrue(np.all(context.array()[row, :, n:] == 0))
        other = kv.Plan(replace(spec, chunk=11))
        whole = kv.Prefill(other, kv.transfer(initial, other.spec), arrays, lengths)
        expected = whole.stream.verify()
        self.assertEqual(kv.transfer(expected.final, spec), result.final)
        np.testing.assert_allclose(context.array(), whole.assemble(expected).array(), atol=1.e-6, rtol=1.e-5)
        with self.assertRaises(InvalidIR):
            prompt.assemble(expected)
        decode = kv.Plan(replace(spec, chunk=1, capacity=4, layout="row"))
        state = prompt.decode(result, decode)
        for i in range(2):
            np.testing.assert_array_equal(state.view(i, "past_key"), result.final.view(i, "past_key")[:, -4:])
        self.assertEqual(state.position, result.final.position)
        kv.check(decode.step(state, proposal(decode.spec, 11)))
        for target in (replace(spec, capacity=9), replace(spec, history=1), replace(spec, width=1)):
            with self.assertRaises(InvalidIR):
                kv.transfer(result.final, target)
        with self.assertRaises(InvalidIR):
            kv.Prefill(plan, initial, arrays, [0, 0])
        with self.assertRaises(InvalidIR):
            kv.Prefill(plan, initial, arrays, lengths, limits=kv.Limits(max_bytes=plan.io_bytes*3))

    def test_grow_unevicted(self):
        spec = layer()
        plan = kv.Plan(spec)
        state = kv.check(plan.step(plan.empty(), proposal(spec, 100))).state
        large = kv.transfer(state, replace(spec, capacity=8, chunk=1))
        for lane in (0, 1):
            np.testing.assert_array_equal(large.view(lane, "past_value"), state.view(lane, "past_value"))
        self.assertEqual(kv.transfer(large, spec), state)
