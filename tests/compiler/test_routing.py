# SPDX-License-Identifier: Apache-2.0
"""Named, per-example projection choices including tied sites and hot replacement."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import itertools
import json
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, adapters as a, routing as r, rv64
from aigpu_cc.ir import dumps, loads
from aigpu_cc.reference import Limits, evaluate
from test_adapters import dense, random_bank, spatial
from test_routing_simx import examples


TOL = rv64.Tolerance(1.e-5, 1.e-6)


def tied():
    builder = Builder("tied")
    x = builder.input("router_a_0", (4, 3))
    w = builder.constant("w", Tensor.from_array(np.eye(3), dtype="fp32"))
    y = builder.op("matmul", x, w, name="router_ids_3")
    z = builder.op("matmul", y, w, name="z")
    plan = a.Plan(builder.finish(y, z), a.Recipe([a.Target("w", 1)]))
    params = plan.layers[0]
    one = plan.bind({k: Tensor.splat(t, 1.) for k, t in plan.parameters.items()})
    neg = plan.bind({k: Tensor.splat(t, -1. if k == params.b else 1.) for k, t in plan.parameters.items()})
    args = {x: Tensor.from_array(np.arange(12).reshape(4, 3), dtype="fp32")}
    return {"one": one, "neg": neg}, args, y, z


class MixedProjection(unittest.TestCase):
    def test_geometry_and_specialization(self):
        for spatial_case in (True, False):
            model, arguments, routes, _ = examples(spatial_case)
            plan = model.plan
            self.assertEqual(plan.labels, ("base", "large", "small"))
            self.assertEqual(plan.slot("small"), 2)
            self.assertEqual(plan.control("y"), plan.controls[0])
            self.assertEqual(plan.tables[0].rank, 2)
            self.assertEqual(plan.table_bytes, sum(t.type.nbytes for t in model.parameters.values()))
            self.assertEqual(sum(t.type.nbytes for t in r.encode(plan, routes).values())+
                             arguments["x"].type.nbytes, plan.request_bytes)
            req = model.request(arguments, routes)
            check = r.check(req).require()
            self.assertTrue(check.selection.exact)
            self.assertEqual(check.cost.evaluations, 3)
            self.assertIsNone(check.module_sha256)
            self.assertEqual(json.loads(json.dumps(check.describe()))["target"], "reference")
            self.assertEqual(req.describe()["counts"]["y"], {"base": 1, "large": 1, "small": 1})
            self.assertEqual(plan.graph, loads(dumps(plan.graph)))
            expected = check.outputs
            self.assertEqual(evaluate(model.specialized(), {**arguments, **req.routes}), expected)
            fixed = req.freeze_indices()
            self.assertEqual(evaluate(fixed, {**arguments, **model.parameters}), expected)
            for row, name in enumerate(routes["y"]):
                direct = (evaluate(plan.original, arguments) if name == "base"
                          else model.banks[name].reference(arguments))
                np.testing.assert_array_equal(expected["y"].array()[row], direct["y"].array()[row])
            rows = plan.accesses[0].rows_per_selection
            self.assertEqual(rows, 4 if spatial_case else 1)
            self.assertEqual(req.describe()["projection_rows"], dict.fromkeys(plan.labels, rows))

    def test_all_modes(self):
        choices = itertools.product((dense, spatial), ("parallel", "materialized", "dora"),
                                    ("row", "batch", "global"), (False, True))
        for factory, mode, granularity, forced in choices:
            with self.subTest(factory=factory.__name__, mode=mode, granularity=granularity, forced=forced):
                bank, inputs = factory(mode=mode)
                policy = r.Policy(granularity, forced)
                model = r.Model.build({"a": bank, "b": random_bank(bank.plan, 73)}, policy=policy)
                table, = model.plan.tables
                self.assertEqual(table.materialized, forced or mode != "parallel")
                route, = model.plan.controls
                labels = list(itertools.islice(itertools.cycle(("a", "base", "b")), route.type.numel))
                req = model.request(inputs, {route.name: labels})
                result = r.check(req, tolerance=TOL).require()
                self.assertEqual(result.cost.evaluations, len(set(labels)))
                self.assertEqual((result.outputs.keys()), {"loss", "y"})
                if not forced or mode != "parallel":
                    same = model.request(inputs, "a")
                    self.assertEqual(r.oracle(same), bank.reference(inputs))

    def test_low_precision_column_and_transposed(self):
        for kind, transposed, mode in itertools.product(("fp16", "bf16"), (True, False),
                                                         ("materialized", "parallel")):
            bank, inputs = dense(dtype=kind, precision="base", layout="column", activation="silu",
                                 transpose_a=transposed, transpose_b=not transposed, mode=mode)
            other = random_bank(bank.plan, seed=34)
            model = r.Model.build({"v1": bank, "v2": other})
            req = model.request(inputs, {"y": ["v2", "base", "v1", "base", "v1"]*2})
            self.assertEqual(req.counts["y"], {"v2": 2, "v1": 4, "base": 4})
            check = r.check(req, tolerance=TOL).require()
            baseline = evaluate(model.plan.original, inputs)
            np.testing.assert_allclose(check.outputs["y"].array()[:, [1, 3]],
                                       baseline["y"].array()[:, [1, 3]], rtol=1.e-5, atol=1.e-6)

    def test_different_slots_in_successive_sites(self):
        banks, args, y, z = tied()
        model = r.Model.build(banks)
        self.assertEqual(len(model.plan.controls), 2)
        req = model.request(args, {y: ["base", "one", "one", "neg"], z: ["one", "base", "neg", "one"]})
        check = r.check(req).require()
        x = args["router_a_0"].array()
        initial = x+np.array([[0], [1], [1], [-1]])*x.sum(axis=-1, keepdims=True)
        final = initial+np.array([[1], [0], [-1], [1]])*initial.sum(axis=-1, keepdims=True)
        np.testing.assert_array_equal(check.outputs[y].array(), initial)
        np.testing.assert_array_equal(check.outputs[z].array(), final)
        self.assertEqual(check.cost.evaluations, 6)
        self.assertEqual(len([n for n in req.graph.nodes if n.kind == "gather"]), 6)

    def test_shared_selector_gathers_once(self):
        banks, args, y, z = tied()
        names = {y: "common", z: "common"}
        model = r.Model.build(banks, groups=names)
        ctl, = model.plan.controls
        self.assertEqual(ctl.sites, (y, z))
        self.assertEqual(model.plan.site_control[y], model.plan.site_control[z])
        self.assertNotEqual(ctl.input, y)
        req = model.request(args, {"common": ["neg", "base", "neg", "one"]})
        self.assertEqual(len([n for n in req.graph.nodes if n.kind == "gather"]), 3)
        self.assertEqual(req.describe()["projection_rows"], {"neg": 4, "base": 2, "one": 2})
        self.assertTrue(r.check(req).passed)

    def test_shared_control_incompatible_shapes(self):
        b = Builder()
        x = b.input("x", (2, 3, 3))
        w = b.constant("w", Tensor.from_array(np.eye(3), dtype="fp32"))
        y = b.op("matmul", x, w)
        z = b.op("matmul", b.op("transpose", x, axes=(1, 0, 2)), w)
        bank = a.Plan(b.finish(y, z), a.Recipe([a.Target("w", 1)])).initialize()
        with self.assertRaisesRegex(InvalidIR, "different index shapes"):
            r.Plan({"A": bank}, groups={y: "shared", z: "shared"})

    def test_reserved_rank_and_zero_extension(self):
        model, inputs, routes, _ = examples()
        plan = r.Plan(model.banks, reserves={"w": 4})
        other = plan.bind(model.banks)
        table, = plan.tables
        self.assertEqual(table.rank, 4)
        self.assertGreater(plan.table_bytes, model.plan.table_bytes)
        for key in (table.first, table.second, table.scales):
            data = other.parameters[key].array()
            self.assertTrue(np.all(data[0] == 0))
            if key == table.first:
                self.assertTrue(np.all(data[2, 1:] == 0))
                self.assertTrue(np.all(data[1, 2:] == 0))
            if key == table.second:
                self.assertTrue(np.all(data[2, :, 1:] == 0))
        self.assertEqual(r.check(other.request(inputs, routes)).require().outputs,
                         model.request(inputs, routes).reference())
        bank = model.banks["small"]
        larger = a.Plan(bank.plan.source, a.Recipe([a.Target("w", 4, precision="base")])).initialize()
        updated = other.replace({"small": larger})
        self.assertIs(updated.plan, plan)
        with self.assertRaisesRegex(InvalidIR, "incompatible"):
            model.replace({"small": larger})

    def test_precision_and_policy_compatibility(self):
        low, _ = dense(dtype="bf16", precision="base")
        high, _ = dense(dtype="bf16", precision="fp32")
        dora, inputs = dense(dtype="bf16", mode="dora")
        with self.assertRaisesRegex(InvalidIR, "incompatible precision"):
            r.Plan({"low": low, "high": high})
        with self.assertRaisesRegex(InvalidIR, "materialization"):
            r.Plan({"low": low, "dora": dora})
        with self.assertRaisesRegex(InvalidIR, "explicit permission"):
            r.Model.build({"a": dora}).replace({"a": high})
        combined = r.Model.build({"low": low, "high": high, "dora": dora}, policy=r.Policy(materialize=True))
        r.check(combined.request(inputs, {"y": ["dora", "low", "high", "base", "dora"]*2}),
                tolerance=TOL).require()


class Validation(unittest.TestCase):
    def setUp(self):
        self.model, self.args, self.routes, self.replacement = examples()

    def test_control_invalid(self):
        plan = self.model.plan
        control, = plan.controls
        for routes in ([], {}, "unknown", {control.input: "small"}, {"y": 1},
                       {"y": ["small", "large"]}, {"y": [1, 2, 3]},
                       {"y": Tensor.splat(control.type, -1)}, {"y": Tensor.splat(control.type, 3)},
                       {"y": Tensor.splat(control.type.cast("fp32"), 1.)}):
            with self.subTest(routes=routes), self.assertRaises(InvalidIR):
                self.model.request(self.args, routes)
        for fn in (plan.control, plan.slot):
            with self.assertRaises(InvalidIR):
                fn("missing")
        with self.assertRaises(InvalidIR):
            self.model.request({}, self.routes)
        encoded = r.encode(plan, self.routes)
        self.assertEqual(self.model.request(self.args, self.routes),
                         self.model.request(self.args, {"y": encoded[control.input]}))

    def test_slot_invalid(self):
        bank = self.replacement
        different, _ = dense()
        other = r.Model.build({"new": bank})
        for args in ({}, {"base": bank}, {"v": 1}, {"": bank}, {"a": bank, "b": different}):
            with self.assertRaises(InvalidIR):
                r.Plan(args)
        for updates in ({}, {"a": bank}, {"base": bank}, {"small": different}, {"small": None}):
            with self.assertRaises(InvalidIR):
                self.model.replace(updates)
        with self.assertRaises(InvalidIR):
            other.plan.bind(self.model.banks)
        with self.assertRaises(InvalidIR):
            other.plan.bind({"new": different})

    def test_bad_options(self):
        for args in ({"granularity": []}, {"materialize": 1}, {"max_slots": False},
                     {"limits": 0}, {"max_pack_work": 0}, {"max_table_bytes": -1},
                     {"max_nodes": 1 << 17}, {"max_indices": 0}):
            with self.assertRaises(InvalidIR):
                r.Policy(**args)
        for option in ({"reserves": {"w": 5}}, {"reserves": {"w": 1}}, {"reserves": {"missing": 3}},
                       {"groups": {"unused": "slot"}}, {"groups": {"y": 1}},
                       {"policy": r.Policy(materialize=True), "reserves": {"w": 2}}):
            with self.assertRaises(InvalidIR):
                r.Plan(self.model.banks, **option)

    def test_admission(self):
        plan = self.model.plan
        for policy in (r.Policy(max_table_bytes=plan.table_bytes-1), r.Policy(max_nodes=2),
                       r.Policy(max_slots=1), r.Policy(max_indices=2), r.Policy(limits=Limits(max_elements=1)),
                       r.Policy(max_pack_work=self.model.packing_work-1)):
            with self.subTest(policy=policy), self.assertRaises(InvalidIR):
                r.Model.build(self.model.banks, policy=policy)
        req = self.model.request(self.args, self.routes)
        cost = r.estimate(req)
        exact = r.Budget(cost.evaluations, cost.work)
        self.assertEqual(r.estimate(req, budget=exact), cost)
        for budget in (replace(exact, max_evaluations=2), replace(exact, max_work=cost.work-1)):
            with self.assertRaises(InvalidIR):
                r.check(req, budget=budget)
        with self.assertRaises(InvalidIR):
            r.check(req, tolerance=rv64.Tolerance(equal_nan=True))
        with self.assertRaises(InvalidIR):
            r.execute(req, None, None, None)
        with self.assertRaises(InvalidIR):
            r.replay(req, None, None, expected_sha256="0"*64)

    def test_nonfinite(self):
        data = Tensor.splat(self.args["x"].type, float("nan"))
        with self.assertRaisesRegex(InvalidIR, "finite"):
            r.check(self.model.request({"x": data}, "small"))

    def test_strict_comparison(self):
        check = r.check(self.model.request(self.args, self.routes))
        first, = check.selection.outputs
        changed = replace(first, unacceptable=1, first_mismatch=(0, 2))
        bad = replace(check, selection=replace(check.selection, outputs=(changed,)))
        self.assertFalse(bad.passed)
        with self.assertRaisesRegex(ArithmeticError, "0, 2"):
            bad.require()

    def test_atomic_revision(self):
        registry = r.Registry(self.model)
        first = registry.read()
        pending = first.model.request(self.args, self.routes)
        before = pending.reference()
        with self.assertRaises(InvalidIR):
            registry.replace(first, {"new": self.replacement})
        self.assertIs(first, registry.read())
        with self.assertRaises(InvalidIR):
            registry.publish(first, r.Model.build(self.model.banks))
        current = registry.replace(first, {"small": self.replacement})
        restored = registry.publish(current, first.model)
        self.assertEqual(restored.generation, 2)
        self.assertEqual(restored.model.digest, first.model.digest)
        self.assertEqual(pending.reference(), before)
        with self.assertRaises(r.StaleRevision):
            registry.replace(first, {"small": self.replacement})
        with self.assertRaises(r.StaleRevision):
            registry.publish(r.Revision(2, first.model), current.model)

    def test_competing_writers(self):
        registry = r.Registry(self.model)
        first = registry.read()

        def commit(slot):
            try:
                return registry.replace(first, {slot: self.replacement})
            except r.StaleRevision:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(commit, ["small", "large"]))
        self.assertEqual(results.count(None), 1)
        self.assertIn(registry.read(), results)
        self.assertEqual(registry.read().generation, 1)
        with self.assertRaises(TypeError):
            registry.read().model.parameters["wrong"] = 1
        with self.assertRaises(TypeError):
            registry.read().model.banks["large"] = self.replacement
