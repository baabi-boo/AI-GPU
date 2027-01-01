# SPDX-License-Identifier: Apache-2.0
"""Graph composition, typed projection geometry and exact request isolation."""

from dataclasses import replace
import itertools
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, TensorType, adapters as a, decode as d, kv, routing, rv64
from aigpu_cc.ir import dumps, loads
from aigpu_cc.reference import Limits
from test_decode_simx import POLICY, chain, draw, example, proposal


def constant_slots(graph, names, *, granularity="batch", mode="parallel"):
    recipe = a.Recipe([a.Target(name, 1, mode=mode, precision="base") for name in names])
    transform = a.Plan(graph, recipe)
    bank = transform.bind({key: Tensor.splat(t, .25) for key, t in transform.parameters.items()})
    return routing.Model.build({"gain": bank}, policy=routing.Policy(granularity=granularity))


def simple(layout="row", dtype="fp32"):
    return kv.Spec(3, 4, 2, 2, 1, 3, 3, dtype=dtype, layout=layout, slopes=(.125, .25, .5, .75))


def values(shape, start=0, dtype="fp32"):
    return Tensor.from_array(((np.arange(np.prod(shape))+start) % 11-5).reshape(shape)/8., dtype=dtype)


class Composition(unittest.TestCase):
    def test_channel_order(self):
        rows = values((3, 3))
        for grouped, order in itertools.product((False, True), itertools.permutations(("query", "key", "value"))):
            with self.subTest(grouped=grouped, order=order):
                spec = simple()
                w = values((14, 3))
                b = values((14,), start=2)
                original = d.linear(spec, w, b)
                model = constant_slots(original, ["qkv_weight"])
                layer = d.Plan(model.plan, kv.Plan(spec), d.Packing(order=order, grouped=grouped))
                requests = [d.Request("a", "base", rows, "start"), d.Request("b", "gain", rows, "start")]
                response = d.check(d.Step(layer.empty(), d.Turn(model, requests)))
                planes = response.attention.step.chunk.features
                x = rows.array()
                for lane, delta in enumerate((0., .25**2)):
                    full = x @ (w.array()+delta).T+b.array()
                    index = 0
                    for group in range(2 if grouped else 1):
                        for key in order:
                            heads, width = {"query": (4, 2), "key": (2, 2), "value": (2, 1)}[key]
                            size = heads//2 if grouped else heads
                            block = full[:, index:index+size*width].reshape(3, size, width)
                            index += size*width
                            expected = block.transpose(1, 0, 2)
                            actual = planes[key].array()[lane, group*size:(group+1)*size]
                            np.testing.assert_array_equal(actual, expected)
                    self.assertEqual(index, 14)
                # With no history the first query at each head sees the corresponding value head.
                first = np.repeat(planes["value"].array()[1, :, 0], 2, axis=0)
                np.testing.assert_array_equal(response.lane("b")[:, 0], first)
                self.assertEqual(loads(dumps(layer.graph)), layer.graph)

    def test_separate_with_bias_and_column(self):
        for dtype, mode in itertools.product(("fp32", "fp16", "bf16"), ("parallel", "materialized")):
            with self.subTest(dtype=dtype, mode=mode):
                spec = simple("column", dtype)
                shapes = d.channels(spec)
                self.assertEqual(shapes, dict(query=8, key=4, value=2))
                weights = {k: values((n, 3), i, dtype) for i, (k, n) in enumerate(shapes.items())}
                original = d.linear(spec, weights, {"key": values((4,), 4)})
                model = constant_slots(original, ["key_weight", "value_weight"], mode=mode)
                layer = d.Plan(model.plan, kv.Plan(spec))
                rows = values((3, 3), dtype=dtype)
                reqs = [d.Request("s", "gain", rows, "start"), d.Request("t", "base", rows, "start")]
                policy = d.Policy(rv64.Tolerance(.02, .005))
                result = d.check(d.Step(layer.empty(), d.Turn(model, reqs)), policy=policy)
                qkv = result.attention.step.chunk.features
                kvs = qkv["key"].array()
                self.assertFalse(np.array_equal(kvs[0], kvs[1]))
                np.testing.assert_array_equal(qkv["query"].array()[0], qkv["query"].array()[1])
                self.assertEqual(qkv["key"].type, spec.features["key"])
                self.assertEqual(result.after.lane("s").position, 3)
                self.assertEqual(len(layer.router.controls), 2)
                for k, port in layer.ports.items():
                    self.assertEqual(layer.graph.types[port], layer.router.graph.types[k])
                self.assertEqual(d.audit(result).describe()["queries"], 6)

    def test_column_source_and_noncanonical_output_names(self):
        b = Builder("manual")
        x = b.input("active", TensorType((3, 3, 3), "fp32", "column"))
        weights = values((3, 14))
        w = b.constant("past_key", weights)
        product = b.op("matmul", x, w, name="query")
        y = b.op("rms_norm", product, axis=2, name="accept")
        model = constant_slots(b.finish(y), ["past_key"])
        spec = simple()
        layer = d.Plan(model.plan, kv.Plan(spec))
        req = d.Request("past_key", "base", values((2, 3)), "start")
        step = d.Step(layer.empty(), d.Turn(model, [req]))
        old = step.inputs[layer.ports["active"]]
        np.testing.assert_array_equal(old.array()[0, :2], req.tokens.array())
        self.assertEqual(old.type.layout.value, "column")
        check = d.check(step)
        self.assertEqual(check.contexts()["past_key"].type.shape, (4, 2, 1))

    def test_projection_rejects_wrong_roles_and_shapes(self):
        spec = simple()
        valid = values((14, 3))
        for order in [(), ("key", "value", "value"), ("value", "Q", "key"), ["query", "key", None]]:
            with self.assertRaises(InvalidIR):
                d.Packing(order)
        with self.assertRaises(InvalidIR):
            d.Packing(grouped=1)
        with self.assertRaises(InvalidIR):
            d.channels(None)
        for w, b in ((valid, values((14,), dtype="fp16")), (values((13, 3)), None),
                     ({"query": valid}, None), ({}, 2),
                     ({"query": values((8, 3)), "key": values((4, 2)), "value": values((2, 3))}, None)):
            with self.assertRaises(InvalidIR):
                d.linear(spec, w, b)
        weights = {k: values((n, 3)) for k, n in d.channels(spec).items()}
        with self.assertRaises(InvalidIR):
            d.linear(spec, weights, {"unexpected": valid})
        graph = d.linear(spec, weights)
        model = constant_slots(graph, ["key_weight"])
        with self.assertRaisesRegex(InvalidIR, "grouped channels"):
            d.Plan(model.plan, kv.Plan(spec), d.Packing(grouped=True))
        with self.assertRaisesRegex(InvalidIR, "projection with 2 channels"):
            d.Plan(model.plan, kv.Plan(spec), d.Packing(order=("value", "key", "query")))
        with self.assertRaisesRegex(InvalidIR, "per-batch"):
            d.Plan(constant_slots(graph, ["key_weight"], granularity="row").plan, kv.Plan(spec))

    def test_independence_rejects_future_row_and_cross_client_dependencies(self):
        for operation, attrs in (("reverse", {"axes": (1,)}), ("reverse", {"axes": (0,)}),
                                 ("softmax", {"axis": 1}), ("layer_norm", {"axis": 1})):
            b = Builder("mix")
            x = b.input("x", (3, 3, 2))
            w = b.constant("w", values((2, 14)))
            y = b.op("matmul", x, w)
            z = b.op(operation, y, **attrs)
            model = constant_slots(b.finish(z), ["w"])
            with self.assertRaises(InvalidIR):
                d.Plan(model.plan, kv.Plan(simple()))

    def test_reject_rank_and_static_cost_overflow(self):
        plan, model, _ = example()
        with self.assertRaisesRegex(InvalidIR, "projection input"):
            d.Plan(model.plan, kv.Plan(replace(plan.spec, batch=1)))
        with self.assertRaises(InvalidIR):
            replace(plan, limits=Limits(max_work=1))
        with self.assertRaises(InvalidIR):
            d.Plan(None, plan.layer)
        with self.assertRaises(InvalidIR):
            plan.check_model(None)
        with self.assertRaises(InvalidIR):
            d.Policy(context=rv64.Tolerance(equal_nan=True))


class Verification(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schedule = chain()
        cls.results = cls.schedule.verify()

    def test_complete_chain(self):
        s = self.schedule
        self.assertEqual(s.cost.evictions, 1)
        self.assertEqual(s.cost.visible_scores, 124)
        self.assertEqual(s.cost.padded_tokens+s.cost.loads, 24)
        self.assertEqual(s.cost.accepted, 14)
        self.assertEqual(self.results.describe()["target"], "reference")
        self.assertEqual(self.results.final.cache.position, (2, 24, 3))
        self.assertEqual(self.results.final.cache.evicted, (0, 1, 0))
        self.assertEqual(self.results.steps[2].step.placement.parents, (None, None, 0))
        self.assertEqual(self.results.steps[1].step.placement.parents, (1, 0, 0))
        self.assertEqual(self.results.steps[0].lane("alice", accepted_only=True).shape, (4, 1, 2))
        self.assertNotIn("alice", self.results.steps[-1].contexts())
        self.assertEqual(self.results.steps[-1].trace("bob", 2, 0).position, 22)
        self.assertEqual(self.results.steps[-1].trace("bob", 0, 1).first, 20)
        self.assertEqual(self.results.steps[2].contexts(accepted_only=True).keys(), {"alice", "carol"})
        self.assertEqual(self.results.steps[-1].after.retain(()), self.schedule.plan.empty())
        with self.assertRaises(InvalidIR):
            self.results.steps[2].contexts(accepted_only=1)
        with self.assertRaisesRegex(InvalidIR, "continue this sequence"):
            d.Results(self.schedule, tuple(reversed(self.results.steps)))
        json.dumps(self.results.describe(), allow_nan=False)

    def test_isolate_physical_steps(self):
        audit = d.audit(self.results)
        self.assertEqual(audit.describe()["isolated_invocations"], 11)
        self.assertEqual(audit.visible_scores, 124)
        self.assertEqual(audit.describe()["resets"], 2)
        self.assertEqual(audit.describe()["forks"], 1)
        self.assertEqual(audit.describe()["reference"], "host")
        carol = audit.for_key("carol")
        self.assertEqual(carol[0].predecessor, "alice")
        self.assertIsNone(carol[1].predecessor)
        self.assertEqual([(w.position, w.action) for w in carol], [(1, "fork"), (0, "reset")])
        other = d.audit(self.results, keys=("carol",))
        self.assertEqual(other.for_key("carol"), carol)
        self.assertNotEqual(other.digest, audit.digest)
        with self.assertRaises(InvalidIR):
            other.for_key("eve")
        for wrong in ([], ["bob", "bob"], ["bob", "carol", "dan"], "alice"):
            with self.assertRaises(InvalidIR):
                d.audit(self.results, keys=wrong)
        with self.assertRaises(InvalidIR):
            d.audit(self.results, module=False)
        with self.assertRaises(InvalidIR):
            d.audit(None)

    def test_isolation_and_chain_limits_before_execution(self):
        cost = self.schedule.cost
        for key, bound in (("max_turns", cost.calls), ("max_lanes", 12),
                           ("max_transfer_bytes", cost.input_bytes+cost.output_bytes),
                           ("max_work", cost.graph_work), ("max_selection_work", cost.selection_work),
                           ("max_visible_scores", cost.visible_scores)):
            tighter = d.Limits(**{key: bound-1})
            with self.assertRaises(InvalidIR):
                replace(self.schedule, limits=tighter)
            self.assertEqual(replace(self.schedule, limits=d.Limits(**{key: bound})).cost, cost)
        with patch("aigpu_cc.decode.isolation.check", side_effect=AssertionError("premature execution")):
            for limit in (d.Limits(max_turns=10), d.Limits(max_visible_scores=123),
                          d.Limits(max_selection_work=2)):
                with self.assertRaises(InvalidIR):
                    d.audit(self.results, limits=limit)
        for budget in (kv.Budget(max_rows=1), kv.Budget(max_pairs=1), kv.Budget(max_products=1)):
            with self.assertRaises(InvalidIR):
                replace(self.schedule, policy=d.Policy(attention=budget))
        with self.assertRaises(InvalidIR):
            replace(self.schedule, policy=d.Policy(selection=routing.Budget(max_evaluations=1)))

    def test_wrong_slot_and_cache_are_never_tolerated(self):
        first = self.results.steps[0]
        old = first.step
        outputs = old.reference()
        permissive = d.Policy(rv64.Tolerance(1.e20, 1.e20))
        for name in ("query", "key", "value", "next_key", "next_value"):
            with self.subTest(name=name):
                replacement = Tensor.splat(outputs[name].type, 1.)
                with self.assertRaises(rv64.Mismatch):
                    d.validate(old, {**outputs, name: replacement}, policy=permissive)
        f = outputs["context"]
        bad = f.array().copy()
        bad[0, 0, 0, 0] += .125
        changed = d.validate(old, {**outputs, "context": Tensor.from_array(bad, f.type)}, policy=permissive)
        with self.assertRaisesRegex(rv64.Mismatch, "context"):
            d.audit(changed)
        bad[2, 0, 0, 0] = 1.
        with self.assertRaisesRegex(InvalidIR, "inactive"):
            d.validate(old, {**outputs, "context": Tensor.from_array(bad, f.type)}, policy=permissive)
        self.assertEqual(d.validate(old, outputs, policy=first.policy), first)
        with self.assertRaises(InvalidIR):
            d.Checked()
        with self.assertRaises(InvalidIR):
            d.validate(old, {})
        with self.assertRaises(InvalidIR):
            d.execute(old, None, None, Path("unused"))
        with TemporaryDirectory() as dest:
            with self.assertRaises(InvalidIR):
                self.schedule.run(None, None, Path(dest)/"empty")

    def test_rejected_suffix_scoring_and_prefix_commitment(self):
        prompt = proposal(self.results.final, self.schedule.turns[-1].model)
        complete = prompt.verify()
        self.assertEqual(prompt.durable_calls, 1)
        self.assertEqual(prompt.temporary_calls, 3)
        self.assertEqual(complete.trace("alice", 3, 6).position, 9)
        self.assertEqual(complete.trace("alice", 3, 6).first, 6)
        self.assertEqual(complete.after.cache.evicted[0], 0)
        self.assertEqual(complete.results.final.cache.evicted[0], 4)
        self.assertEqual(complete.after.lane("alice").position, 4)
        self.assertEqual(complete.contexts.keys(), {"alice"})
        self.assertEqual(complete.accepted()["alice"].type.shape, (4, 1, 2))
        all_scores = replace(prompt, requests=(replace(prompt.requests[0], accept=7), prompt.requests[1]))
        all_results = all_scores.verify()
        self.assertEqual(all_results.contexts, complete.contexts)
        self.assertEqual(complete.results.final, all_results.after)
        self.assertNotEqual(complete.digest, all_results.digest)
        self.assertEqual(d.audit(complete, keys=("alice",)).describe()["queries"], 7)
        with self.assertRaises(InvalidIR):
            complete.trace("bob", 0, 0)
        with self.assertRaises(InvalidIR):
            d.Completion(prompt, all_results.results)
        with self.assertRaises(InvalidIR):
            replace(prompt, limits=d.Limits(max_turns=3))

    def test_all_prefix_decisions(self):
        model = self.schedule.turns[0].model
        before = self.schedule.initial
        original = draw(9, (6, 4))
        baseline = d.Prompt(before, model, [d.Request("a", "blue", original, "start")], policy=POLICY).verify()
        for count in range(7):
            a = d.Request("a", "blue", original, "start", accept=count)
            b = d.Request("b", "red", draw(3, (3, 4)), "start", accept=1)
            job = d.Prompt(before, model, [a, b], policy=POLICY)
            done = job.verify()
            self.assertEqual(done.contexts["a"], baseline.contexts["a"])
            self.assertEqual(done.after.lane("a").position, count)
            self.assertEqual(done.after.lane("b").position, 1)
            short = Tensor.from_array(original.array()[:count], dtype="fp16") if count else None
            trimmed = d.Prompt(before, model, [d.Request("a", "blue", short, "start")], policy=POLICY)
            direct = trimmed.verify()
            self.assertEqual(direct.after, done.after.retain(("a",)))
            self.assertEqual(direct.contexts.get("a"), done.accepted().get("a"))
