# SPDX-License-Identifier: Apache-2.0
"""Adapter lowering, typed storage, trainable roles and deployment checks."""

from dataclasses import replace
import itertools
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, adapters as a, autodiff as ad, rv64, training as tr
from aigpu_cc.ir import dumps, loads
from aigpu_cc.reference import Limits, evaluate
from test_adapters_simx import example


def dense(*, mode="parallel", dtype="fp32", precision="fp32", activation="none",
          dynamic=True, layout="row", transpose_a=False, transpose_b=True, rank=2,
          dropout=0., alpha=3., floor=None):
    b = Builder("dense")
    rng = np.random.default_rng(414)
    shape = (3, 4) if transpose_b else (4, 3)
    weight = Tensor.from_array(rng.normal(0., .25, shape), dtype=dtype, layout=layout)
    w = b.input("head.weight", weight.type) if dynamic else b.constant("head.weight", weight)
    x = b.input("x", (2, 4, 5) if transpose_a else (2, 5, 4), dtype, layout)
    bias = b.input("b", (3,))
    y = b.op("matmul", x, w, bias, transpose_a=transpose_a, transpose_b=transpose_b,
             activation=activation, name="y")
    loss = b.op("mean", b.op("square", y), name="loss")
    recipe = a.Recipe([a.Target(w, rank, alpha=alpha, precision=precision, mode=mode,
                                dropout=dropout, floor=floor)])
    plan = a.Plan(b.finish(y, loss), recipe, {w: weight} if dynamic else {})
    bank = random_bank(plan)
    inputs = {key: Tensor.from_array(rng.normal(size=t.shape), t) for key, t in plan.arguments.items()}
    return bank, inputs


def random_bank(plan, seed=71):
    rng = np.random.default_rng(seed)
    data = {key: Tensor.from_array(rng.normal(0., .25, t.shape), t)
            for key, t in plan.parameters.items()}
    return plan.bind(data)


def spatial(*, mode="parallel", dtype="fp32", precision="fp32", alpha=2., layout="column"):
    b = Builder("spatial")
    rng = np.random.default_rng(815)
    w = b.constant("blocks.0.weight", Tensor.from_array(rng.normal(0., .25, (6, 2, 2, 3)),
                                                       dtype=dtype, layout=layout))
    x = b.input("x", (2, 4, 4, 6), dtype, layout)
    bias = b.input("b", (6,))
    y = b.op("conv2d", x, w, bias, stride=(2, 1), padding=(1, 2, 1, 0), dilation=(2, 1), groups=2,
             name="y")
    loss = b.op("mean", b.op("square", y), name="loss")
    spec = a.Target(w, 2, alpha=alpha, precision=precision, mode=mode)
    plan = a.Plan(b.finish(y, loss), a.Recipe([spec]))
    inputs = {key: Tensor.from_array(rng.normal(size=t.shape), t) for key, t in plan.arguments.items()}
    return random_bank(plan), inputs


def matrix(bank):
    p, = bank.plan.layers
    g = p.geometry
    old = g.canonical(bank.plan.base[g.weight]).astype(np.float64)
    a0, b0 = (bank.values[k].array().astype(np.float64) for k in (p.a, p.b))
    updated = old+p.target.scale*(b0@a0)
    if p.magnitude is None:
        return updated
    norm = np.maximum(np.linalg.norm(updated, axis=-1), p.target.floor)
    return updated*(bank.values[p.magnitude].array()/norm)[..., None]


class Decisions(unittest.TestCase):
    def test_recipe_canonical(self):
        targets = [a.Target("z", 2, alpha=1., rank_stabilized=True),
                   a.Target("a", 4, mode="dora", floor=.5)]
        recipe = a.Recipe(targets)
        self.assertEqual(recipe, a.Recipe(list(reversed(targets))))
        self.assertAlmostEqual(targets[0].scale, 1/math.sqrt(2))
        self.assertEqual(a.Recipe.loads(recipe.dumps(pretty=True)), recipe)
        self.assertEqual(recipe.dumps(), a.Recipe.loads(recipe.dumps()).dumps())
        with self.assertRaises(InvalidIR):
            a.Recipe(targets*2)
        for invalid in (
                {"rank": 0}, {"alpha": 0}, {"alpha": float("inf")}, {"mode": "normal"},
                {"precision": "fp16"}, {"floor": 1.}, {"mode": "dora", "floor": 0.},
                {"mode": "materialized", "dropout": .25}, {"rank_stabilized": 1},
                {"dropout": 1.-2.**-35}, {"rank": 4096, "alpha": 2.**-149}):
            with self.subTest(invalid=invalid), self.assertRaises(InvalidIR):
                replace(targets[0], **invalid)
        for key in ("targets", "policy", "format"):
            record = json.loads(recipe.dumps())
            record[key] = {}
            with self.assertRaises(InvalidIR):
                a.Recipe.loads(json.dumps(record))

    def test_geometry_discovery(self):
        b = Builder()
        x = b.input("x", (3, 3))
        w = b.input("w", (3, 3))
        y = b.op("matmul", x, w)
        u = b.op("matmul", y, w)
        v = b.op("matmul", y, w, transpose_b=True)
        graph = b.finish(y)
        self.assertEqual(a.discover(graph), ())
        with self.assertRaisesRegex(InvalidIR, "inconsistent"):
            a.Plan(graph, a.Recipe([a.Target(w, 1)]))
        tied = graph.slice((u,))
        self.assertEqual(a.discover(tied)[0].sites, (y, u))
        for name in (x, u):
            with self.assertRaises(InvalidIR):
                a.Plan(tied, a.Recipe([a.Target(name, 1)]))
        self.assertFalse(a.discover(graph.slice((y, w))))
        bad = b.op("mul", w, x)
        self.assertFalse(a.discover(b.finish(y, bad).slice((y, bad))))
        with self.assertRaisesRegex(InvalidIR, "rank exceeds"):
            a.Plan(tied, a.Recipe([a.Target(w, 4)]))
        with self.assertRaises(InvalidIR):
            a.Plan(graph.slice((v,)), a.Recipe([a.Target(w, 1)]))

    def test_reserved_names_and_ties(self):
        b = Builder()
        x = b.input("adapter_0_a", (4, 4))
        w = b.constant("adapter_0_merged", Tensor.from_array(np.eye(4), dtype="fp32"))
        d = b.op("matmul", x, w, name="adapter_0_b")
        y = b.op("matmul", d, w, name="adapter_expr_0")
        source = b.finish(d, y)
        plan = a.Plan(source, a.Recipe([a.Target(w, 2, mode="materialized")]))
        self.assertFalse(set(plan.parameters).intersection(source.values))
        first = plan.inference.values[d]
        self.assertEqual(first.inputs[1], plan.inference.values[y].inputs[1])
        self.assertEqual(first.inputs[1], plan.layer(w).merged)
        self.assertEqual(len(a.discover(source)), 1)
        self.assertIs(plan.inference, plan.training)
        self.assertEqual(plan.inference, loads(dumps(plan.inference)))

    def test_capacity(self):
        bank, _ = dense(dynamic=False, dropout=.5)
        old = bank.plan
        limits = old.recipe.policy
        for k, v in (("max_parameter_bytes", old.parameter_bytes-1),
                     ("max_mask_bytes", old.keep[0].type.nbytes-1),
                     ("max_nodes", len(old.training.nodes)-1),
                     ("limits", Limits(max_elements=3)), ("limits", Limits(max_work=2))):
            recipe = replace(old.recipe, policy=replace(limits, **{k: v}))
            with self.subTest(k=k), self.assertRaises(InvalidIR):
                a.Plan(old.source, recipe)
        self.assertEqual(old.parameter_bytes, 56)
        self.assertEqual(old.describe()["mask_bytes"], 40)

    def test_unbound_and_nonfinite(self):
        bank, _ = dense()
        plan = bank.plan
        with self.assertRaises(InvalidIR):
            a.Plan(plan.source, plan.recipe)
        with self.assertRaises(InvalidIR):
            a.Plan(plan.source, plan.recipe, {k: Tensor.splat(t.type, np.inf) for k, t in plan.base.items()})
        for bad in ({}, {**bank.values, "x": next(iter(plan.base.values()))},
                    {k: Tensor.splat(t, np.nan) for k, t in plan.parameters.items()}):
            with self.assertRaises(InvalidIR):
                plan.bind(bad)
        with self.assertRaises(InvalidIR):
            plan.complete_merge({k: Tensor.splat(t, np.inf) for k, t in plan.merged_types.items()})


class Numeric(unittest.TestCase):
    def test_batched_dense(self):
        for ta, tb, mode, layout in itertools.product(
                (False, True), (False, True), ("parallel", "materialized", "dora"), ("row", "column")):
            with self.subTest(ta=ta, tb=tb, mode=mode, layout=layout):
                bank, data = dense(transpose_a=ta, transpose_b=tb, mode=mode, layout=layout)
                x = data["x"].array().astype(np.float64)
                if ta:
                    x = x.swapaxes(-1, -2)
                expected = x@matrix(bank).T+data["b"].array()
                np.testing.assert_allclose(bank.reference(data)["y"].array(), expected,
                                           atol=5.e-7, rtol=5.e-7)
                merged = bank.merge_reference()
                self.assertEqual(merged.types["head.weight"], bank.plan.base["head.weight"].type)
                np.testing.assert_allclose(evaluate(merged, data)["y"].array(), expected, atol=5.e-7, rtol=5.e-7)

    def test_grouped_spatial(self):
        for mode in ("parallel", "materialized", "dora"):
            bank, data = spatial(mode=mode)
            original = bank.plan.original
            layer, = bank.plan.layers
            self.assertEqual(layer.geometry.matrix_shape, (2, 3, 12))
            self.assertEqual(layer.geometry.rank_limit, 3)
            x = np.pad(data["x"].array().astype(float), ((0, 0), (0, 0), (1, 1), (2, 0)))
            w = matrix(bank).reshape(6, 2, 2, 3)
            expected = np.empty(original.types["y"].shape)
            for i, j, h, k in np.ndindex(expected.shape):
                c = (j//3)*2
                window = x[i, c:c+2, h*2:h*2+4:2, k:k+3]
                expected[i, j, h, k] = (w[j]*window).sum()+data["b"].array()[j]
            np.testing.assert_allclose(bank.reference(data)["y"].array(), expected,
                                       atol=8.e-7, rtol=8.e-7)
            self.assertTrue(a.audit(bank, [data], tolerance=rv64.Tolerance(1.e-5, 2.e-6)).passed)

    def test_activations_and_zero_start(self):
        for act, dtype in itertools.product(("relu", "gelu", "silu"), ("fp16", "bf16", "fp32")):
            bank, inputs = dense(activation=act, dtype=dtype, precision="base")
            plan = bank.plan
            start = plan.initialize(seed=971)
            self.assertEqual(start, plan.initialize(seed=971))
            self.assertNotEqual(start.digest, plan.initialize(seed=972).digest)
            self.assertEqual(start.reference(inputs), evaluate(plan.original, inputs))
            self.assertTrue(a.audit(start, [inputs]).exact)
            self.assertEqual(bank.reference(inputs), evaluate(bank.inference_graph(), inputs))

    def test_direction_large_and_zero(self):
        b = Builder()
        x = b.input("x", (1, 2))
        w = b.constant("w", Tensor.from_array([[1.e30, -2.e30], [0., 0.]], dtype="fp32"))
        plan = a.Plan(b.finish(b.op("matmul", x, w, transpose_b=True)),
                      a.Recipe([a.Target(w, 1, mode="dora", floor=.125)]))
        bank = plan.initialize()
        merged = bank.merge_reference().values[w].value
        np.testing.assert_allclose(merged.array(), plan.base[w].array(), rtol=2.e-7)
        self.assertEqual(bank.values[plan.layer(w).magnitude].array()[1], .125)

    def test_identical_storage_after_merge(self):
        for dtype, build, mode in itertools.product(
                ("fp16", "bf16"), (dense, spatial), ("materialized", "dora")):
            bank, inputs = build(mode=mode, dtype=dtype, precision="base")
            self.assertTrue(a.audit(bank, [inputs]).exact)

    def test_gradients(self):
        for build, mode in itertools.product((dense, spatial), ("parallel", "materialized", "dora")):
            bank, inputs = build(mode=mode)
            pb = ad.grad(bank.plan.training, tuple(bank.values), loss="loss")
            for seed in (3, 17):
                tangent = ad.directions(pb.gradient_types, seed=seed)
                checked = ad.finite_difference(pb, bank.training_inputs(inputs), tangent, atol=.00025)
                with self.subTest(case=build.__name__, mode=mode, seed=seed):
                    self.assertTrue(checked.passed, checked)

    def test_deployment_drift(self):
        plan, bank, inputs, program = example()
        state = bank.initial(program)
        for _ in range(2):
            state = program.run(state, inputs).state
        tuned = a.Bank.from_state(plan, program, state)
        audit = a.audit(tuned, [inputs, inputs])
        self.assertFalse(audit.passed)
        self.assertFalse(audit.exact)
        self.assertEqual(audit.worst, 0)
        self.assertGreater(audit.describe()["max_absolute"], 0.)
        with self.assertRaisesRegex(ArithmeticError, "case 0"):
            audit.require()
        close = a.audit(tuned, [inputs], tolerance=rv64.Tolerance(atol=1.e-4))
        self.assertTrue(close.require().passed)
        self.assertFalse(close.exact)
        self.assertEqual(close.merged, tuned.merge_reference())
        for budget in (a.AuditBudget(max_bytes=1), a.AuditBudget(max_cases=1),
                       a.AuditBudget(max_work=audit.work-1), a.AuditBudget(max_outputs=3)):
            with self.assertRaises(InvalidIR):
                a.audit(tuned, [inputs, inputs], budget=budget)
        bad = {**inputs, "x": Tensor.splat(plan.arguments["x"], np.nan)}
        with self.assertRaisesRegex(InvalidIR, "finite"):
            a.audit(bank, [bad])


class Training(unittest.TestCase):
    def test_dropout(self):
        bank, inputs = dense(dropout=.5)
        plan = bank.plan
        p, = plan.layers
        seed = 770
        sampled = plan.sample(seed=seed)
        self.assertEqual(plan.batch(inputs, seed=seed), plan.batch(inputs, keep=sampled))
        self.assertNotEqual(sampled, plan.sample(seed=seed, attempt=1))
        with self.assertRaises(InvalidIR):
            plan.batch(inputs)
        with self.assertRaises(InvalidIR):
            plan.batch(inputs, keep=sampled, seed=seed)
        with self.assertRaises(InvalidIR):
            plan.batch(inputs, keep=sampled, attempt=3)
        keep = p.masks[0]
        mask = {keep.name: Tensor.splat(keep.type, False)}
        silent = evaluate(plan.training, bank.training_inputs(inputs, keep=mask))
        self.assertEqual(silent, evaluate(plan.original, inputs))
        observed = evaluate(plan.training, bank.training_inputs(inputs, keep=sampled))
        base = plan.base[p.geometry.weight].array().astype(float)
        x = inputs["x"].array().astype(float)
        update = matrix(bank)-base
        expected = x@base.T+inputs["b"].array()+(2*x*sampled[keep.name].array())@update.T
        np.testing.assert_allclose(observed["y"].array(), expected, rtol=1.e-6, atol=4.e-7)
        self.assertEqual(set(bank.inference_inputs(inputs)), set(plan.arguments) | set(plan.parameters))

    def test_dropout_tied(self):
        b = Builder()
        x = b.input("x", (2, 4, 4))
        w = b.constant("w", Tensor.from_array(np.eye(4), dtype="fp32"))
        y = b.op("matmul", x, w)
        z = b.op("matmul", y, w)
        plan = a.Plan(b.finish(z), a.Recipe([a.Target(w, 1, dropout=.25)]))
        self.assertEqual([m.site for m in plan.keep], [y, z])
        first, second = plan.sample().values()
        self.assertNotEqual(first, second)
        mask = {m.name: Tensor.splat(m.type, True) for m in plan.keep}
        args = plan.batch({x: Tensor.splat(b.type(x), 1.)}, keep=mask)
        self.assertEqual(set(args), {"x", *mask})

    def test_freezing(self):
        bank, inputs = dense(dropout=.5)
        plan = bank.plan
        recipe = a.optimizer(plan, "loss", tr.Schedule(.1), freeze_a=True, accumulation=2)
        tune = a.FineTune(bank, recipe)
        p, = plan.layers
        self.assertEqual(tune.fixed, {p.a: bank.values[p.a]})
        self.assertEqual(tuple(tune.program.parameter_types), (p.b,))
        state = tune.initial()
        batches = tune.batches(state, [inputs]*3, seed=512)
        step = tune.program.run(state, batches[0])
        self.assertEqual(step.state.clock.pending, 1)
        self.assertEqual(tune.extract(step.state), bank)
        self.assertEqual(tune.batches(step.state, [inputs]*2, seed=512), batches[1:])
        step = tune.program.run(step.state, batches[1])
        changed = tune.extract(step.state)
        self.assertEqual(changed.values[p.a], bank.values[p.a])
        self.assertNotEqual(changed.values[p.b], bank.values[p.b])
        self.assertEqual(tune.describe()["fixed_bytes"], bank.values[p.a].type.nbytes)
        with self.assertRaises(InvalidIR):
            tune.batches(state, [inputs])
        with self.assertRaises(InvalidIR):
            tune.batches(state, [inputs], seed=2, budget=tr.RunBudget(max_batch_bytes=8))
        with self.assertRaises(InvalidIR):
            plan.program(recipe)
        alternate = a.FineTune(random_bank(plan, 413), recipe)
        with self.assertRaises(InvalidIR):
            alternate.extract(step.state)

    def test_groups_and_resume(self):
        bank, inputs = dense(mode="dora", dtype="bf16", precision="base")
        plan = bank.plan
        recipe = a.optimizer(plan, "loss", tr.Schedule(.01), weight_decay=.5, method=tr.SGD(.125),
                             output_schedule=tr.Schedule(.05), magnitude_schedule=tr.Schedule(.02))
        tune = a.FineTune(bank, recipe)
        self.assertEqual([g.weight_decay for g in recipe.groups], [.5, .5, 0.])
        self.assertEqual(tune.program, plan.program(recipe))
        state = tune.initial()
        self.assertEqual(state, bank.initial(tune.program))
        batch, = tune.batches(state, [inputs])
        updated = tune.program.run(state, batch)
        np.testing.assert_allclose(updated.rates, [.01, .05, .02])
        self.assertEqual(tune.extract(updated.state), a.Bank.from_state(plan, tune.program, updated.state))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "prepared"
            record = tune.write(path, max_shard_bytes=128)
            self.assertEqual(state.digest, record["initial_sha256"])
            self.assertEqual(tune.program.read(path / "initial"), state)
            self.assertEqual(tune.program.graph, loads((path / "step.json").read_bytes()))
            self.assertEqual(tune.program.source, loads((path / "forward.json").read_bytes()))
            self.assertEqual(tr.Recipe.loads((path / "optimizer.json").read_bytes()), recipe)

    def test_unsafe_groups(self):
        plan, bank, data, program = example()
        group = tr.Group(("x",), tr.Schedule(.125))
        with self.assertRaisesRegex(InvalidIR, "adapter"):
            a.FineTune(bank, tr.Recipe("loss", [group]))
        for opts in (dict(freeze_a=True, output_schedule=tr.Schedule(.2)),
                     dict(magnitude_schedule=tr.Schedule(.25))):
            with self.assertRaises(InvalidIR):
                a.optimizer(plan, "loss", tr.Schedule(.1), **opts)
        with self.assertRaises(InvalidIR):
            a.FineTune(bank, program.recipe, max_state_bytes=1)
        with self.assertRaises(InvalidIR):
            a.FineTune(bank, program.recipe).batches(bank.initial(program), [data], seed=1)


class Persistence(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_checkpoint(self):
        from aigpu_cc.frontend import write_checkpoint
        bank, _ = dense()
        plan = bank.plan
        write_checkpoint(self.root / "base", plan.base)
        restored = a.Plan.from_checkpoint(plan.source, plan.recipe, self.root / "base")
        self.assertEqual(plan, restored)
        receipt = bank.write(self.root / "factors", max_shard_bytes=32)
        self.assertEqual(len(receipt.shards), 2)
        self.assertEqual(plan.read(self.root / "factors", expected_sha256=bank.digest), bank)
        with self.assertRaises(InvalidIR):
            plan.read(self.root / "factors", expected_sha256="missing")
        changed = a.Plan(plan.source, plan.recipe, {k: Tensor.splat(v.type, 0.) for k, v in plan.base.items()})
        with self.assertRaisesRegex(InvalidIR, "another"):
            changed.read(self.root / "factors")

    def test_package_integrity(self):
        bank, _ = dense(dtype="bf16", layout="column")
        package = a.Package(bank)
        folder = self.root / "portable"
        package.write(folder)
        self.assertEqual(package, a.Package.read(folder, expected_sha256=package.digest))
        self.assertEqual(set(package.describe()["frozen"]), {"head.weight"})
        with self.assertRaises(InvalidIR):
            a.Package.read(folder, expected_sha256="other")
        with self.assertRaises(FileExistsError):
            package.write(folder)
        member = folder / "factors.bin"
        raw = member.read_bytes()
        member.write_bytes(bytes([raw[0] ^ 1])+raw[1:])
        with self.assertRaisesRegex(InvalidIR, "payload digest"):
            a.Package.read(folder)
        member.write_bytes(raw)
        index = folder / "package.json"
        metadata = json.loads(index.read_bytes())
        metadata["content"]["frozen"]["head.weight"]["offset"] = 8
        index.write_text(json.dumps(metadata))
        with self.assertRaisesRegex(InvalidIR, "canonical"):
            a.Package.read(folder)
        (folder / "extra.dat").touch()
        with self.assertRaisesRegex(InvalidIR, "unexpected"):
            a.Package.read(folder)

    def test_named_convolution(self):
        from aigpu_sdk.weights import open_weights
        bank, _ = spatial(mode="dora", dtype="bf16", precision="base")
        table = a.NameMap.modules(bank.plan, prefix="encoder.")
        self.assertEqual(a.NameMap.loads(table.dumps(pretty=True)), table)
        folder = self.root / "named"
        receipt = table.export(bank, folder, max_shard_bytes=96)
        self.assertEqual(len(receipt.shards), 2)
        with open_weights(folder) as store:
            self.assertEqual(store.info("encoder.blocks.0.lora_A.weight").shape, (4, 2, 2, 3))
            self.assertEqual(store.info("encoder.blocks.0.lora_B.weight").shape, (6, 2, 1, 1))
            self.assertEqual(store.info("encoder.blocks.0.lora_magnitude_vector").shape, (6,))
        self.assertEqual(table.read(bank.plan, folder), bank)
        self.assertEqual(table.read(bank.plan, folder, foreign=True, expected_sha256=bank.digest), bank)
        with self.assertRaises(InvalidIR):
            a.NameMap.modules(bank.plan).read(bank.plan, folder)

    def test_foreign(self):
        from aigpu_cc.frontend import write_checkpoint
        bank, _ = dense()
        plan = bank.plan
        p, = plan.layers
        names = a.NameMap([a.Binding(p.geometry.weight, "left", "right")])
        values = {"left": bank.values[p.a], "right": bank.values[p.b], "extra": bank.values[p.b]}
        folder = self.root / "third"
        write_checkpoint(folder, values)
        with self.assertRaises(InvalidIR):
            names.read(plan, folder)
        with self.assertRaises(InvalidIR):
            names.read(plan, folder, allow_extra=True)
        with self.assertRaises(InvalidIR):
            names.read(plan, folder, foreign=True)
        self.assertEqual(names.read(plan, folder, foreign=True, allow_extra=True), bank)
        with self.assertRaises(InvalidIR):
            names.read(plan, folder, foreign=True, allow_extra=True, expected_sha256="other")
        with self.assertRaises(InvalidIR):
            a.NameMap([a.Binding("head.weight", "a", "a")])
