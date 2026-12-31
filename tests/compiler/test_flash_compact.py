# SPDX-License-Identifier: Apache-2.0
"""Score chain recognition, replicated head compaction and exact mask proofs."""

import itertools
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, flash, reference, rv64
from aigpu_cc.ir import dumps, loads
from test_flash import arguments, chain


def grouped(mode="broadcast", *, separate=False, visible=False, repeated=False, both=True):
    b = Builder("repeated")
    q = b.input("query", (1, 6, 3, 4))
    k = b.input("key", (1, 2, 4, 4))
    v = b.input("value", (1, 2 if both else 6, 4, 5))

    def expand(name):
        spec = b.type(name)
        if mode == "repeat":
            return b.op("repeat", name, count=3, axis=1)
        if mode == "wrong":
            item = b.op("unsqueeze", name, axis=1)
            result = b.op("broadcast", item, shape=(1, 3, *spec.shape[1:]))
        else:
            item = b.op("unsqueeze", name, axis=2)
            if repeated:
                result = b.op("repeat", item, axis=2, count=3)
            else:
                result = b.op("broadcast", item, shape=(1, 2, 3, *spec.shape[2:]))
        return b.op("reshape", result, shape=(1, 6, *spec.shape[2:]))

    key, value = expand(k), expand(v) if both else v
    if separate:
        scores = b.op("matmul", q, key, transpose_b=True)
        softmax = b.op("softmax", scores)
        result = b.op("matmul", softmax, value)
    else:
        result = b.op("attention", q, key, value)
    graph = b.finish(result, key) if visible else b.finish(result)
    return graph, arguments(graph)


def short(batch=(2,), *, order="column", broadcast=False, repeat=2):
    b = Builder("short_stack")
    prefix = () if broadcast else batch
    q = b.input("flash_0", batch+(3, 5), "fp32", order)
    k = b.input("k", prefix+(4, 5), "fp32", order)
    v = b.input("v", prefix+(4, 7))
    outputs = []
    for _ in range(repeat):
        probs = b.op("softmax", b.op("matmul", q, k, transpose_b=True))
        outputs.append(b.op("matmul", probs, v))
    graph = b.finish(*outputs)
    return graph, arguments(graph)


def constant_mask(data, q=3, k=5, *, causal=False, window_left=-1, window_right=-1, layout="row",
                  multiple=False):
    b = Builder("mask")
    query = b.input("q", (2, 4, q, 3))
    key = b.input("k", (2, 1, k, 3))
    value = b.input("v", (2, 1, k, 2))
    mask = b.constant("mask", Tensor.from_array(data, layout=layout))
    outputs = []
    for i in range(1+multiple):
        outputs.append(b.op("attention", query, key, value, mask, causal=causal, scale=1.+i,
                            window_left=window_left, window_right=window_right))
    return b.finish(*outputs)


class Fusion(unittest.TestCase):
    def test_batch_rank_promotion_preserves_outputs(self):
        for batch, broadcast in (((), False), ((2,), True), ((2,), False), ((1, 2), True)):
            graph, inputs = short(batch, broadcast=broadcast)
            fused = flash.fuse(graph)
            self.assertEqual(len(fused.matches), 2)
            self.assertEqual(fused.graph.inputs, graph.inputs)
            self.assertEqual(fused.graph.outputs, graph.outputs)
            cores = [n for n in fused.graph.nodes if n.kind == "attention"]
            self.assertEqual(cores[0].inputs, cores[1].inputs)
            self.assertEqual([n.name for n in cores], [m.attention for m in fused.matches])
            expected = reference.evaluate(graph, inputs)
            actual = reference.evaluate(fused.graph, inputs)
            for name in expected:
                self.assertEqual(actual[name].type, expected[name].type)
                np.testing.assert_allclose(actual[name].array(), expected[name].array(),
                                           rtol=1e-6, atol=1e-7)
            options = rv64.Options(flash=flash.Policy(keys=2, heads=1, registers=1))
            result = rv64.replay_flash(rv64.lower(graph, options), inputs)
            np.testing.assert_allclose(result.outputs[graph.outputs[0]].array(),
                                       expected[graph.outputs[0]].array(), rtol=1e-5, atol=3e-7)

    def test_illegal_promotions_are_atomic(self):
        for batch, broadcast in (((1, 2, 3), False), ((2, 3), True)):
            graph, _ = short(batch, broadcast=broadcast)
            failed = flash.fuse(graph)
            self.assertEqual(failed.graph, graph)
            self.assertEqual(len(failed.rejected), 2)
        graph, _ = short()
        for ceiling, limit in (("MAX_USES", 10), ("MAX_VALUES", 9)):
            with patch("aigpu_cc.flash.fusion."+ceiling, limit):
                failed = flash.fuse(graph)
            self.assertEqual(failed.graph, graph)
            self.assertTrue(all("limits" in r.reason for r in failed.rejected))

    def test_legal_chains(self):
        for shape in ({}, dict(mask=None), dict(mask="fp32"), dict(mask=None, bias=True, inherited=True)):
            graph, inputs = chain(**shape)
            fused = flash.fuse(graph)
            self.assertEqual(len(fused.matches), 1)
            self.assertFalse(fused.rejected)
            self.assertEqual(fused.describe()["eliminated_score_bytes"], 4*5*6*4)
            self.assertEqual(fused.graph.inputs, graph.inputs)
            self.assertEqual(fused.graph.outputs, graph.outputs)
            self.assertEqual(loads(dumps(fused.graph)), fused.graph)
            self.assertEqual(len(fused.graph.nodes), 1)
            problem = flash.Problem.from_graph(fused.graph, "result")
            self.assertFalse(problem.allow_empty)
            expected = reference.evaluate(graph, inputs)["result"]
            actual = reference.evaluate(fused.graph, inputs)["result"]
            np.testing.assert_allclose(actual.array(), expected.array(), rtol=1e-6, atol=1e-7, equal_nan=True)
            plan = rv64.lower(graph, rv64.Options(flash=flash.Policy()))
            self.assertEqual(plan.graph.nodes[0].kind, "attention")
            self.assertIn("fuse_attention", [change.transform for change in plan.optimized.changes])
            self.assertNotIn("scores", plan.scheduled.plan.storage)
            if problem.mask_kind == "boolean":
                self.assertTrue(np.isnan(expected.array()[:, :, 0, :]).all())
                self.assertTrue(np.isnan(actual.array()[:, :, 0, :]).all())

    def test_unsafe_changes_blocked(self):
        for changes in (dict(output_probs=True), dict(branch=True), dict(activation="relu"), dict(bias=True),
                        dict(kind="fp16"), dict(value_transpose=True)):
            graph, _ = chain(**changes)
            result = flash.fuse(graph)
            self.assertFalse(result.matches)
            self.assertTrue(result.rejected)
            self.assertEqual(result.graph, graph)
        graph, _ = chain()
        with self.assertRaisesRegex(InvalidIR, "live attention"):
            rv64.lower(graph, rv64.Options(flash=flash.Policy(fusion=False)))

    def test_repeated_kv_groups(self):
        for mode, repeated in (("repeat", False), ("broadcast", False), ("broadcast", True)):
            for separate, visible in itertools.product((True, False), repeat=2):
                source, inputs = grouped(mode, visible=visible, repeated=repeated, separate=separate)
                fused = flash.fuse(source)
                report = flash.compact(fused.graph)
                info = report.decisions[0]
                self.assertEqual(info.heads.old_heads, 6)
                self.assertEqual(info.heads.new_heads, 2)
                self.assertEqual(info.describe()["heads"]["replicas"], 3)
                self.assertEqual(info.heads.step_bytes, 4*4*(4+5)*4)
                self.assertGreater(report.removed_bytes, 0)
                self.assertFalse(flash.compact(report.graph).changed)
                expected = reference.evaluate(source, inputs)
                got = reference.evaluate(report.graph, inputs)
                self.assertEqual(set(expected), set(got))
                for name in expected:
                    np.testing.assert_allclose(expected[name].array(), got[name].array(), atol=1e-6)
                plan = rv64.lower(source, rv64.Options(flash=flash.Policy()))
                self.assertEqual(next(s.flash.problem.kv_heads for s in plan.stages if s.flash), 2)
        for fixture in (grouped("wrong"), grouped(both=False)):
            self.assertFalse(flash.compact(fixture[0]).changed)


class Masks(unittest.TestCase):
    def test_windows(self):
        for q, k in ((3, 5), (1, 2), (7, 3), (4, 4)):
            distance = np.arange(k)[None, :] - (np.arange(q)[:, None]+k-q)
            for low, high in itertools.product((0, 1, k+2), (0, 1, q+2)):
                allowed = (distance >= -low) & (distance <= high)
                graph = constant_mask(allowed, q, k, layout="column")
                result = flash.compact(graph)
                self.assertTrue(result.changed)
                self.assertEqual(result.examined, q*k)
                self.assertNotIn("mask", result.graph.values)
                node = result.graph.nodes[-1]
                p = flash.Problem.from_graph(result.graph, node.name)
                for i in range(q):
                    self.assertEqual(allowed[i].tolist(), [j in p.interval(i) for j in range(k)])
                inputs = arguments(graph)
                self.assertEqual(reference.evaluate(graph, inputs), reference.evaluate(result.graph, inputs))

    def test_nonwindows_and_broadcast(self):
        mask = np.tri(3, 5, 2, dtype=bool)
        full = np.broadcast_to(mask, (2, 4, 3, 5)).copy()
        self.assertTrue(flash.compact(constant_mask(full)).changed)
        full[0, 1, 1, 1] = False
        result = flash.compact(constant_mask(full))
        self.assertEqual(result.decisions[0].mask_status, "not_a_window")
        self.assertFalse(result.changed)
        restricted = flash.compact(constant_mask(full, window_left=0))
        self.assertTrue(restricted.changed)
        for data, status in ((np.zeros((), dtype=bool), "fully_masked"),
                             (np.ones((), dtype=bool), "folded"),
                             (mask.astype("f4"), "additive")):
            report = flash.compact(constant_mask(data))
            self.assertEqual(report.decisions[0].mask_status, status)
        graph = constant_mask(mask, multiple=True)
        report = flash.compact(graph, max_mask_entries=29)
        self.assertEqual([x.mask_status for x in report.decisions], ["folded", "budget"])
        self.assertIn("mask", report.graph.values)
        self.assertEqual(report.examined, 15)
        with self.assertRaises(InvalidIR):
            flash.compact(graph, max_mask_entries=-1)

    def test_all_binary_patterns(self):
        representable = set()
        for left, right in itertools.product(range(3), range(2)):
            flags = tuple(-left <= j-(i+1) <= right for i in range(2) for j in range(3))
            representable.add(flags)
        for bits in itertools.product((False, True), repeat=6):
            graph = constant_mask(np.array(bits).reshape(2, 3), 2, 3)
            result = flash.compact(graph)
            self.assertEqual(result.changed, bits in representable)
