# SPDX-License-Identifier: Apache-2.0
"""Public differentiation, admission, graph splitting and precision diagnostics."""

from dataclasses import replace
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, TensorType, autodiff as ad
from aigpu_cc.ir.codec import encode_json
from test_autodiff_simx import classifier, decoder, sample


def example():
    b = Builder("poly")
    x = b.input("x", (2,), "fp32")
    w = b.input("w", (), "fp32")
    square = b.op("square", x, name="squared")
    weighted = b.op("mul", square, w, name="response")
    loss = b.op("sum", weighted, name="loss")
    data = {x: Tensor.from_array([2., 3.], b.type(x)), w: Tensor.splat(b.type(w), 4.)}
    return b.finish(loss, weighted), data


class Gradient(unittest.TestCase):
    def test_scalar_loss(self):
        graph, args = example()
        pb = ad.grad(graph, ("x", "w"), "loss")
        self.assertEqual(pb.gradient_types, {k: graph.types[k] for k in ("x", "w")})
        self.assertEqual(pb.seeds, {})
        result = pb.run(args)
        np.testing.assert_array_equal(result.gradients["x"].array(), [16., 24.])
        self.assertEqual(result.gradients["w"].array().item(), 13.)
        self.assertEqual(result.forward["loss"].array().item(), 52.)
        np.testing.assert_array_equal(result.forward["response"].array(), [16., 36.])
        pb = ad.grad(graph, "x", "loss", retain=False)
        self.assertFalse(pb.run(args).forward)
        self.assertNotIn("loss", pb.graph.values)

    def test_multiple_roots_and_intermediate_targets(self):
        graph, args = example()
        pb = ad.vjp(graph, ["x", "squared", "response"], outputs=("loss", "squared", "response"))
        seeds = {k: Tensor.splat(t, .5) for k, t in pb.seed_types.items()}
        result = pb.run(args, seeds)
        np.testing.assert_array_equal(result.gradients["response"].array(), [1., 1.])
        np.testing.assert_array_equal(result.gradients["squared"].array(), [4.5, 4.5])
        np.testing.assert_array_equal(result.gradients["x"].array(), [18., 27.])
        self.assertEqual(pb.activity.uses["squared"], 2)
        self.assertEqual(pb.activity.uses["response"], 2)
        with self.assertRaisesRegex(InvalidIR, "input variables"):
            ad.finite_difference(pb, args, ad.directions(pb.gradient_types), seeds)

    def test_constant_target_and_implicit_seed(self):
        graph, args = example()
        w = args.pop("w")
        graph = graph.specialize({"w": w})
        request = ad.Request("w", seed="ones")
        result = ad.differentiate(graph, request).run(args)
        self.assertEqual(result.gradients["w"].array().item(), 26.)
        with self.assertRaisesRegex(InvalidIR, "input variables"):
            ad.hvp(graph, "w", "loss")

    def test_discrete_and_detach(self):
        b = Builder()
        x = b.input("x", (3,))
        y = b.input("y", (3,))
        mask = b.op("gt", x, y)
        z = b.op("where", mask, y, y)
        q = b.op("square", y)
        r = b.op("add", z, q)
        loss = b.op("sum", r)
        data = {x: Tensor.splat(b.type(x), .75), y: Tensor.splat(b.type(y), .5)}
        graph = b.finish(loss, mask)
        with self.assertRaisesRegex(InvalidIR, "no floating path"):
            ad.grad(graph, (x, y), loss)
        pb = ad.grad(graph, (x, y), loss, stop=q, allow_unused=True)
        self.assertEqual(pb.activity.disconnected, (x,))
        result = pb.run(data)
        np.testing.assert_array_equal(result.gradients[x].array(), np.zeros(3))
        np.testing.assert_array_equal(result.gradients[y].array(), np.ones(3))
        direction = {x: Tensor.splat(b.type(x), 1.), y: Tensor.splat(b.type(y), 1.)}
        check = ad.finite_difference(pb, data, direction)
        self.assertEqual(check.evaluations, 4)
        self.assertEqual(check.require().measured, 3.)
        other = ad.grad(graph, (y, q), loss, stop=q)
        self.assertEqual(other.activity.stopped, (q,))
        np.testing.assert_array_equal(other.run(data).gradients[q].array(), np.ones(3))

    def test_aliases_and_names(self):
        b = Builder()
        x = b.input("ad_seed_0", (2, 1))
        y = b.input("y", (2, 1))
        out = b.op("add", x, y)
        pb = ad.vjp(b.finish(out), (x, y))
        self.assertNotIn(x, pb.seeds.values())
        self.assertEqual(len(set(pb.gradients.values())), 2)
        data = {v: Tensor.splat(b.type(v), 1.) for v in (x, y)}
        seed = {out: Tensor.splat(b.type(out), 3.)}
        dx = pb.run(data, seed).gradients
        self.assertEqual(dx[x], dx[y])
        self.assertEqual(dx[x], seed[out])
        b = Builder()
        x = b.input("x", ())
        same = ad.grad(b.finish(x), x)
        self.assertEqual(same.run({x: Tensor.splat(b.type(x), 5.)}).gradients[x].array().item(), 1.)

    def test_accumulation_order(self):
        b = Builder()
        x = b.input("x", ())
        coefficients = [1., -2.**32, 2.**32, 1.]
        roots = [b.op("mul", x, b.constant(f"c{i}", Tensor.splat(b.type(x), a)))
                 for i, a in enumerate(coefficients)]
        graph = b.finish(*roots)
        outputs = {}
        for policy in ("pairwise", "linear"):
            request = ad.Request(x, seed="ones", policy=ad.Policy(accumulation=policy))
            pb = ad.differentiate(graph, request)
            y = pb.run({x: Tensor.splat(b.type(x), 1.)})
            outputs[policy] = y.gradients[x].array().item()
        self.assertEqual(outputs, {"pairwise": 0., "linear": 1.})

    def test_manifest(self):
        graph, _ = example()
        pb = ad.vjp(graph, "x")
        raw = encode_json(pb.describe())
        other = ad.Pullback.restore(graph, raw)
        self.assertEqual(other.digest, pb.digest)
        self.assertEqual(other.graph, pb.graph)
        with self.assertRaisesRegex(InvalidIR, "different policy"):
            ad.Pullback.restore(graph, raw, policy=ad.Policy(max_work=500))
        with self.assertRaisesRegex(InvalidIR, "source mismatch"):
            ad.Pullback.restore(replace(graph, name="rebound"), raw)
        bad = pb.describe()
        bad["gradients"][0]["port"] = "x"
        with self.assertRaisesRegex(InvalidIR, "manifest mismatch"):
            ad.Pullback.restore(graph, bad)
        bad = pb.describe()
        bad["request"]["allow_unused"] = 1
        with self.assertRaisesRegex(InvalidIR, "boolean"):
            ad.Pullback.restore(graph, bad)
        with self.assertRaisesRegex(InvalidIR, "manifest"):
            pb.verify({"bad": object()})

    def test_unsupported_requests(self):
        graph, args = example()
        bad = (
            lambda: ad.grad(graph, "x"),
            lambda: ad.grad(graph, "x", "response"),
            lambda: ad.vjp(graph, "x", "missing"),
            lambda: ad.vjp(graph, ("x", "x")),
            lambda: ad.vjp(graph, ("x",), policy={}),
            lambda: ad.Request([], seed="ones"),
            lambda: ad.Request("x", seed="implicit"),
            lambda: ad.Request("x", retain=1),
            lambda: ad.Request.parse({"wrt": ["x"]}),
            lambda: ad.Policy(accumulation="sum"),
            lambda: ad.Policy(low_precision_products=1),
        )
        for fn in bad:
            with self.assertRaises(InvalidIR):
                fn()
        pb = ad.vjp(graph, "x", outputs="loss")
        with self.assertRaisesRegex(InvalidIR, "cotangent"):
            pb.feed(args)
        with self.assertRaisesRegex(InvalidIR, "cotangent"):
            pb.feed(args, {"loss": args["x"]})
        with self.assertRaisesRegex(InvalidIR, "output"):
            pb.split(args)
        with self.assertRaisesRegex(InvalidIR, "forward input"):
            pb.feed({})
        b = Builder()
        x = b.input("x", (2,), "i8")
        with self.assertRaisesRegex(InvalidIR, "floating"):
            ad.vjp(b.finish(x), x)

    def test_budgets(self):
        graph, _ = example()
        for key, limit in (("max_nodes", 1), ("max_elements", 1), ("max_work", 1), ("max_uses", 2)):
            with self.assertRaisesRegex(InvalidIR, "limit|budget"):
                ad.vjp(graph, "x", policy=ad.Policy(**{key: limit}))


class Linear(unittest.TestCase):
    def test_pushforward(self):
        graph, data = example()
        x = ad.jvp(graph, ("x", "w"))
        direction = {"x": Tensor.from_array([.5, -.25], graph.types["x"]),
                     "w": Tensor.splat(graph.types["w"], 2.)}
        result = x.run(data, direction)
        self.assertFalse(result.first)
        np.testing.assert_array_equal(result.products["response"].array(), [16., 12.])
        self.assertEqual(result.products["loss"].array().item(), 28.)
        self.assertEqual(x.describe()["operation"], "jvp")
        self.assertTrue(set(x.directions.values()).issubset(i.name for i in x.graph.inputs))
        self.assertTrue(set(x.pullback.seeds.values()).isdisjoint(i.name for i in x.graph.inputs))

    def test_hessian(self):
        graph, data = example()
        x = ad.hvp(graph, ("x", "w"), "loss")
        matrix = ad.hessian(x.pullback, data)
        expected = np.array([[8., 0., 4.], [0., 8., 6.], [4., 6., 0.]])
        np.testing.assert_array_equal(matrix.values.array(), expected)
        self.assertEqual(matrix.describe()["trace"], 16.)
        self.assertEqual(matrix.describe()["antisymmetric_max"], 0.)
        direction = ad.directions(x.direction_types)
        result = x.run(data, direction)
        self.assertEqual(matrix.multiply(direction), result.products)
        self.assertEqual(result.first, x.pullback.run(data).gradients)

    def test_jacobian(self):
        graph, data = example()
        pullback = ad.vjp(graph, ("x", "w"))
        expected = [[16., 24., 13.], [16., 0., 4.], [0., 24., 9.]]
        rows = ad.jacobian(pullback, data)
        cols = ad.jacobian(pullback, data, strategy="columns")
        self.assertEqual(rows.strategy, "rows")
        self.assertEqual(rows.values, cols.values)
        np.testing.assert_array_equal(rows.values.array(), expected)
        np.testing.assert_array_equal(rows.block("response", "w"), [4., 9.])
        self.assertEqual(rows.block("loss", "w").shape, ())
        self.assertEqual(rows.rows.coordinate(0), ("loss", ()))
        self.assertEqual(rows.columns.coordinate(0), ("x", (0,)))
        seeds = ad.directions(pullback.seed_types)
        self.assertEqual(rows.multiply(seeds, transpose=True), pullback.run(data, seeds).gradients)
        self.assertEqual(rows.describe()["nonzero"], 7)
        for bad in (lambda: ad.jacobian(pullback, data, strategy="mixed"),
                    lambda: ad.hessian(pullback, data),
                    lambda: replace(cols, evaluations=10),
                    lambda: rows.block("loss", "bias"),
                    lambda: rows.rows.coordinate(4),
                    lambda: rows.columns.inflate([1., np.inf, 0.]),
                    lambda: ad.Frame({"i": TensorType((1,), "i32")})):
            with self.assertRaises(InvalidIR):
                bad()

    def test_probe_limits(self):
        graph, data = example()
        pb = ad.vjp(graph, "x")
        for key in ("max_elements", "max_evaluations", "max_work"):
            with self.assertRaisesRegex(InvalidIR, "diagnostic"):
                ad.jacobian(pb, data, budget=ad.Budget(**{key: 1}))
        with self.assertRaisesRegex(InvalidIR, "vanished"):
            ad.finite_difference(pb, data, ad.directions(pb.gradient_types),
                                 ad.directions(pb.seed_types), step=2.**-100)
        with self.assertRaisesRegex(InvalidIR, "tolerance"):
            ad.pairing(pb, data, {}, {}, rtol=-1.)
        with self.assertRaisesRegex(InvalidIR, "matching"):
            ad.inner(data, {"x": data["x"]})

    def test_storage_rounding(self):
        b = Builder()
        x = b.input("x", (3,), "bf16")
        y = b.op("sum", x)
        pb = ad.grad(b.finish(y), x)
        inputs = {x: Tensor.from_array([1., -2., 1024.], b.type(x))}
        directions = {x: Tensor.splat(pb.gradient_types[x], 1.)}
        report = ad.finite_difference(pb, inputs, directions, step=.03125, atol=0., rtol=0.)
        self.assertEqual(report.require().predicted, 2.)
        self.assertEqual(report.changed_elements, 2)
        with self.assertRaises(ArithmeticError):
            replace(report, absolute_error=1.).require()


class Rematerialize(unittest.TestCase):
    def test_phases(self):
        for fn in classifier, decoder:
            program, _ = fn()
            data, seeds = sample(program)
            expected = program.run(data, seeds)
            for size in (0, 32, 65536):
                phase = ad.Checkpoint(program, max_saved_bytes=size)
                self.assertLessEqual(phase.cost.saved_bytes, size)
                self.assertEqual(phase.cost.total_work, phase.cost.joint_work+phase.cost.recomputed_work)
                self.assertEqual(phase.run(data).run(seeds), expected)
                self.assertEqual(phase.describe()["captures"], phase.captures)
            self.assertEqual(phase.cost.recomputed_work, 0)
            manual = ad.Checkpoint(program, saved=phase.saved)
            self.assertEqual(manual.forward, phase.forward)
            self.assertEqual(manual.backward, phase.backward)
            self.assertEqual(manual.run(data).run(seeds), expected)

    def test_public_alias_and_detached_inputs(self):
        graph, data = example()
        program = ad.vjp(graph, ("x", "w"), outputs="loss")
        phase = ad.Checkpoint(program, saved=("squared",))
        tape = phase.run(data)
        first = tape.run({"loss": Tensor.splat(graph.types["loss"], 1.)})
        data.clear()
        second = tape.run({"loss": Tensor.splat(graph.types["loss"], 2.)})
        self.assertEqual(first.forward, second.forward)
        for name in first.gradients:
            np.testing.assert_array_equal(first.gradients[name].array()*2, second.gradients[name].array())
        self.assertIn("squared", phase.captures)
        self.assertEqual(set(tape.feed({"loss": first.forward["loss"]})),
                         {i.name for i in phase.backward.inputs})
        with self.assertRaises(InvalidIR):
            phase.prepare({}, {})
        with self.assertRaises(InvalidIR):
            tape.run()

    def test_bad_cuts(self):
        program, _ = classifier()
        with self.assertRaisesRegex(InvalidIR, "redundant"):
            ad.Checkpoint(program, saved=("cast_1", "reshape_2"))
        with self.assertRaisesRegex(InvalidIR, "not shared"):
            ad.Checkpoint(program, saved=("images",))
        with self.assertRaisesRegex(InvalidIR, "explicit"):
            ad.Checkpoint(program, saved=(), max_saved_bytes=12)
        graph, _ = example()
        with self.assertRaisesRegex(InvalidIR, "retained"):
            ad.Checkpoint(ad.grad(graph, "x", "loss", retain=False))


class NormalProducts(unittest.TestCase):
    def test_weighted_both_directions(self):
        graph, args = example()
        pb = ad.vjp(graph, ("x", "w"))
        matrix = ad.jacobian(pb, args).values.array()
        for side in ("input", "output"):
            op = ad.NormalMap(pb, side=side, weighted=True, keep_inner=True, shift=.25)
            domain = ad.Frame(op.direction_types)
            middle = ad.Frame(op.weight_types)
            d = np.array([1., -1., 2.])
            w = np.array([.25, .5, .75])
            got = op.run(args, domain.inflate(d), middle.inflate(w))
            jac = matrix if side == "input" else matrix.T
            np.testing.assert_array_equal(middle.flatten(got.inner), jac@d)
            np.testing.assert_array_equal(domain.flatten(got.products), jac.T@(w*(jac@d))+.25*d)
            self.assertEqual(op.describe()["side"], side)
            with self.assertRaisesRegex(InvalidIR, "normal weight"):
                op.run(args, domain.inflate(d))

    def test_iteration(self):
        b = Builder()
        x = b.input("x", (3,))
        w = b.input("w", (3,))
        y = b.op("mul", x, w)
        pb = ad.vjp(b.finish(y), x)
        op = ad.NormalMap(pb, shift=1.)
        args = {x: Tensor.splat(b.type(x), 1.), w: Tensor.from_array([1., 2., 3.], b.type(w))}
        rhs = {x: Tensor.from_array([4., 10., -10.], b.type(x))}
        result = ad.solve(op, args, rhs)
        self.assertTrue(result.converged, result.describe())
        actual = result.values[x].array()
        np.testing.assert_allclose(actual, [2., 2., -1.], atol=2.e-5)
        residual = op.run(args, result.values).products[x].array()-rhs[x].array()
        self.assertAlmostEqual(result.history[-1].norm, np.linalg.norm(residual))
        self.assertEqual(result.evaluations, 1+2*(len(result.history)-1))
        spectrum = ad.spectrum(op, args, steps=40)
        self.assertEqual(spectrum.describe()["status"], "stationary")
        self.assertAlmostEqual(spectrum.quotient, 10., places=6)
        self.assertFalse(ad.solve(op, args, rhs, steps=1).converged)
        zero = {x: Tensor.splat(b.type(x), 0.)}
        self.assertTrue(ad.solve(op, args, zero).converged)
        with self.assertRaisesRegex(InvalidIR, "nonzero"):
            ad.spectrum(op, args, start=zero)
        with self.assertRaisesRegex(InvalidIR, "positive diagonal"):
            ad.solve(ad.NormalMap(pb), args, rhs)
        with self.assertRaisesRegex(InvalidIR, "evaluation limit"):
            ad.solve(op, args, rhs, budget=ad.Budget(max_evaluations=2))
        weighted = ad.NormalMap(pb, weighted=True)
        weights = {y: Tensor.splat(b.type(y), -1.)}
        with self.assertRaisesRegex(InvalidIR, "nonnegative"):
            ad.spectrum(weighted, args, weights=weights)
        null_args = {x: args[x], w: zero[x]}
        self.assertEqual(ad.spectrum(ad.NormalMap(pb), null_args).status, "null_direction")

    def test_composite(self):
        pb, _ = decoder()
        args, _ = sample(pb)
        v = ad.vjp(pb.source, ("queries", "keys"), outputs=pb.source.outputs[-1])
        m = ad.NormalMap(v)
        direction = ad.directions(m.direction_types)
        got = m.run(args, direction)
        pushed = ad.LinearMap(v).run(args, direction).products
        expected = v.run(args, pushed)
        self.assertEqual(got.products, expected.gradients)
        self.assertEqual(got.forward, expected.forward)
        for kwargs in (dict(shift=-1.), dict(shift=1.e-100), dict(side="both"), dict(weighted=1)):
            with self.assertRaises(InvalidIR):
                ad.NormalMap(v, **kwargs)
        with self.assertRaises(InvalidIR):
            ad.NormalMap(pb)
