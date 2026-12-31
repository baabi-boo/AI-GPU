# SPDX-License-Identifier: Apache-2.0
"""Stateful training backed by functional TensorIR updates."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
from dataclasses import replace
import itertools
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, autodiff as ad, rv64, training as tr
from aigpu_cc.ir import dumps, loads
from aigpu_cc.reference import Limits, evaluate
from test_training_simx import exercise, fit


def linear(method=tr.SGD(), *, dtype="fp32", layout="row", shape=(2,), rate=.125,
           decay=0., maximize=False, **options):
    b = Builder("linear")
    w = b.input("weight", shape, dtype, layout)
    d = b.input("gradient", shape)
    x = w if dtype == "fp32" else b.op("cast", w, dtype="fp32")
    y = b.op("mul", x, d, name="scaled")
    loss = b.op("sum", y, name="loss") if shape else y
    group = tr.Group([w], tr.Schedule(rate), method, decay, maximize)
    return tr.Program(b.finish(loss), tr.Recipe(loss, [group], **options))


def init(p, values):
    return p.initial({"weight": Tensor.from_array(values, p.parameter_types["weight"])})


def feed(p, values):
    return {"gradient": Tensor.from_array(values, p.batch_types["gradient"])}


class RecipeTest(unittest.TestCase):
    def test_schedule_warmup(self):
        schedule = tr.Schedule(.5, warmup=2, decay=4, final=.25)
        self.assertEqual([schedule.at(i) for i in range(7)],
                         [.25, .5, .4375, .375, .3125, .25, .25])
        for curve, quarter in (("linear", .25), ("quadratic", .0625),
                               ("cosine", .5*(1.-math.sqrt(.5)))):
            schedule = tr.Schedule(1., decay=4, shape=curve)
            self.assertEqual((schedule.at(0), schedule.at(4)), (1., 0.))
            self.assertAlmostEqual(schedule.at(3), quarter)
        tail = tr.Schedule(.125, decay=(1 << 31)-1, shape="cosine")
        self.assertGreater(tail.at(tail.decay-1), 0.)

    def test_bias_correction_long_runs(self):
        for beta in (0., .5, 1.-2.**-24):
            method = tr.AdamW(beta, beta)
            self.assertEqual(method.corrections((1 << 63)-1), (1., 1.))
            self.assertAlmostEqual(method.corrections(1)[0], 1.-beta)
            self.assertAlmostEqual(method.corrections(1)[1], math.sqrt(1.-beta))

    def test_invalid_values(self):
        for operation in (
            lambda: tr.AdamW(1.-1.e-14), lambda: tr.AdamW(amsgrad=1),
            lambda: tr.Lion(beta2=-1.), lambda: tr.SGD(nesterov=True),
            lambda: tr.SGD(momentum=.5, dampening=.1, nesterov=True),
            lambda: tr.Scaling(2.), lambda: tr.Scaling.fixed(3.),
            lambda: tr.Scaling.fixed(2.**-33), lambda: tr.Scaling.fixed(float("nan")),
            lambda: tr.Schedule(1.e-60), lambda: tr.Schedule(.1, final=.1),
            lambda: tr.Schedule(.1, warmup=True), lambda: tr.Schedule(False),
            lambda: tr.Schedule(.1, decay=10, shape="exponential"),
            lambda: tr.Schedule(.1).at(-1),
            lambda: tr.Group(["w", "w"], tr.Schedule(.1)),
            lambda: tr.Group(["w"], tr.Schedule(.1), method="sgd"),
            lambda: tr.Group(["w"], tr.Schedule(1.e30), tr.AdamW(), 1.e10),
            lambda: tr.Recipe("loss", []), lambda: tr.Recipe("?", [tr.Group("w", tr.Schedule(.1))]),
        ):
            with self.subTest(operation=operation), self.assertRaises(InvalidIR):
                operation()

    def test_recipe_round_trip(self):
        schedule = tr.Schedule(.1, 12, 100, .001, "cosine")
        groups = [tr.Group([key], schedule, method)
                  for key, method in zip("abc", [tr.SGD(.9), tr.AdamW(), tr.Lion()], strict=True)]
        recipe = tr.Recipe("loss", groups, 4, tr.Scaling(2., 1., 16., 3), .75,
                           policy=ad.Policy(low_precision_products=True))
        self.assertEqual(recipe.parameters, ("a", "b", "c"))
        encoded = recipe.dumps()
        self.assertEqual(tr.Recipe.loads(encoded), recipe)
        self.assertEqual(tr.Recipe.loads(recipe.dumps(pretty=True)).dumps(), encoded)
        with self.assertRaisesRegex(InvalidIR, "disjoint"):
            replace(recipe, groups=[*groups, groups[0]])
        for path, value in (
            (["format"], "future"),
            (["recipe", "groups", 0, "method", "algorithm"], "my_optimizer"),
            (["recipe", "groups", 1, "method", "options", "untyped"], 0),
            (["recipe", "scaling", "interval"], False),
            (["recipe", "groups", 2, "schedule", "final"], -1.),
            (["recipe", "groups"], {}), (["recipe", "policy"], {}),
        ):
            data = json.loads(encoded)
            node = data
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(InvalidIR):
                tr.Recipe.loads(json.dumps(data))

    def test_clock_history(self):
        p = linear(accumulation=3, scaling=tr.Scaling(2., 1., 8., 2))
        recipe = p.recipe
        reached = {tr.Clock.initial(recipe)}
        for _ in range(11):
            reached = {clock.advance(recipe, accepted)[0] for clock in reached for accepted in (True, False)}
            for clock in reached:
                self.assertEqual(tr.Clock.parse(clock.describe(), recipe), clock)
            for clock in reached:
                for scale, growth in itertools.product((1., 2., 4., 8.), (0, 1)):
                    candidate = replace(clock, scale=scale, growth=growth)
                    if candidate not in reached:
                        with self.assertRaises(InvalidIR):
                            candidate.check(recipe)
        for invalid in (tr.Clock(1, 0, 0, 0, 0, 2.), tr.Clock(1, 0, 1, 0, 0, 4.),
                        tr.Clock(4, 0, 1, 0, 0, 1.), tr.Clock(3, 1, 0, 0, 0, 8.)):
            with self.assertRaises(InvalidIR):
                invalid.check(recipe)


class OptimizerTest(unittest.TestCase):
    def test_against_independent_update_loop(self):
        for method in (tr.SGD(), tr.SGD(.5, dampening=.25),
                       tr.SGD(.75, nesterov=True, decoupled=True),
                       tr.AdamW(.5, .75, .01), tr.AdamW(.25, .875, .125, True), tr.Lion(.5, .25)):
            for maximize in (False, True):
                with self.subTest(method=method, maximize=maximize):
                    self.check_method(method, maximize)

    def check_method(self, method, maximize):
        p = linear(method, decay=.125, maximize=maximize)
        self.assertEqual(loads(dumps(p.graph)), p.graph)
        self.assertEqual(tr.Program(p.source, tr.Recipe.loads(p.recipe.dumps())).digest, p.digest)
        w = np.asarray([.75, -1.])
        state = init(p, w)
        velocity = mean = square = peak = 0.
        rng = np.random.default_rng(42)
        for i in range(1, 11):
            step_input = rng.normal(size=w.shape).astype(np.float32)
            g = step_input.astype(np.float64)*(-1. if maximize else 1.)
            base = w
            if not isinstance(method, tr.SGD) or method.decoupled:
                base = w*(1.-.125*.125)
            else:
                g = g+.125*w
            if isinstance(method, tr.SGD):
                velocity = g if i == 1 else method.momentum*velocity+(1.-method.dampening)*g
                direction = g+method.momentum*velocity if method.nesterov else velocity
            elif isinstance(method, tr.AdamW):
                mean += (1.-method.beta1)*(g-mean)
                square += (1.-method.beta2)*(g*g-square)
                peak = np.maximum(square, peak)
                variance = (peak if method.amsgrad else square)/(1.-method.beta2**i)
                adjusted = mean/(1.-method.beta1**i)
                direction = adjusted/(np.sqrt(variance)+method.epsilon)
            else:
                direction = np.sign(method.beta1*mean+(1.-method.beta1)*g)
                mean += (1.-method.beta2)*(g-mean)
            observation = p.run(state, feed(p, step_input))
            self.assertIs(observation.action, tr.Action.APPLIED)
            self.assertAlmostEqual(observation.loss, w.dot(step_input), places=5)
            state = observation.state
            w = base-.125*direction
            np.testing.assert_allclose(state.parameters["weight"].array(), w, rtol=1.e-5, atol=2.e-6)
            self.assertEqual(state.clock.steps, i)
            self.assertEqual(set(state.slots["weight"]), {"parameter", *method.slots})

    def test_multi_group_global_clipping(self):
        b = Builder()
        x = b.input("x", ())
        y = b.input("y", ())
        a = b.input("a", ())
        c = b.input("c", ())
        loss = b.op("add", b.op("mul", x, a), b.op("mul", y, c))
        recipe = tr.Recipe(loss, [tr.Group(x, tr.Schedule(.25)), tr.Group(y, tr.Schedule(.5))],
                           clip_norm=1.)
        program = tr.Program(b.finish(loss), recipe)
        state = program.initial({k: Tensor.splat(b.type(k), 0.) for k in (x, y)})
        step = program.run(state, {a: Tensor.splat(b.type(a), 2.4e38), c: Tensor.splat(b.type(c), -3.2e38)})
        self.assertEqual(step.rates, (.25, .5))
        self.assertTrue(step.clipped)
        self.assertAlmostEqual(step.norm/1.e38, 4., places=5)
        self.assertAlmostEqual(step.state.parameters[x].array().item(), -.15)
        self.assertAlmostEqual(step.state.parameters[y].array().item(), .4)

    def test_zero_norm_and_scalar(self):
        p = linear(tr.Lion(), shape=(), clip_norm=1.)
        step = p.run(init(p, .25), feed(p, 0.))
        self.assertEqual(step.norm, 0.)
        self.assertFalse(step.clipped)
        self.assertEqual(step.state.parameters["weight"].array().item(), .25)

    def test_overflow_in_update_aborts(self):
        p = linear(tr.AdamW(beta1=.5, beta2=.75))
        state = init(p, [0., 0.])
        good = p.run(state, feed(p, [2.e19, 0.]))
        self.assertIs(good.action, tr.Action.APPLIED)
        self.assertAlmostEqual(good.state.slots["weight"]["square"].array()[0]/1.e38, 1., places=5)
        bad = p.run(good.state, feed(p, [5.e19, 0.]))
        self.assertIs(bad.action, tr.Action.SKIPPED)
        self.assertEqual(good.state.slots, bad.state.slots)

    def test_finite_loss_scaled_gradient_overflow(self):
        p = linear(tr.SGD(.5), scaling=tr.Scaling(32., 2., 64., 1))
        start = init(p, [0., 0.])
        bad = p.run(start, feed(p, [2.e37, 3.]))
        self.assertEqual(bad.loss, 0.)
        self.assertIs(bad.action, tr.Action.SKIPPED)
        self.assertEqual(bad.state.clock.scale, 16.)
        self.assertEqual(bad.state.values, start.values)
        self.assertIsNone(bad.norm)

    def test_mixed_weights_preserve_small_updates(self):
        for dtype in ("bf16", "fp16"):
            p = linear(dtype=dtype, rate=.0001, shape=(2, 2), layout="column")
            state = init(p, np.ones((2, 2)))
            original = state.parameters
            for i in range(50):
                update = p.run(state, feed(p, [[1., -1.], [0., 0.]]))
                state = update.state
                if not i:
                    self.assertEqual(state.parameters, original)
            expected = np.array([[.995, 1.005], [1., 1.]])
            master = state.slots["weight"]["master"]
            np.testing.assert_allclose(master.array(), expected, atol=1.e-6)
            self.assertNotEqual(state.parameters, original)
            with self.assertRaisesRegex(InvalidIR, "narrowed"):
                p.initial(original, masters={"weight": master})

    def test_weight_cast_overflow(self):
        p = linear(dtype="fp16")
        initial = init(p, [1., 2.])
        skipped = p.run(initial, feed(p, [1.e6, 3.]))
        self.assertIs(skipped.action, tr.Action.SKIPPED)
        self.assertEqual(skipped.state.values, initial.values)


class StateTest(unittest.TestCase):
    def test_wrong_clip_bit_is_not_publishable(self):
        for value, cap, expected in ((0., 1., False), (1., 1., False), (2., 1., True),
                                     (1., 2.**-149, True), (2., None, False)):
            with self.subTest(value=value, cap=cap):
                p = linear(shape=(5,), clip_norm=cap)
                trainer = tr.Trainer(p, init(p, np.zeros(5)))
                vec = [value]*5 if cap == 2.**-149 else [value, 0., 0., 0., 0.]
                attempt = trainer.begin(feed(p, vec))
                outputs = evaluate(p.graph, attempt.feed)
                key = p.measures.clipped
                self.assertEqual(outputs[key].array().item(), expected)
                broken = {**outputs, key: Tensor.splat(outputs[key].type, not expected)}
                with self.assertRaises(InvalidIR):
                    trainer.commit(attempt, broken)
                self.assertIs(trainer.state, attempt.before)
                self.assertEqual(trainer.commit(attempt, outputs).clipped, expected)

    def test_complete_training_cycle(self):
        with TemporaryDirectory() as temp:
            program, start, batch = fit()
            state, history = exercise(self, program, start, batch,
                                      lambda trainer, data, index: trainer.train(data, tr.Reference()),
                                      Path(temp))
            self.assertEqual(program.state_bytes, state.nbytes)
            self.assertAlmostEqual(history[3].step.norm, math.sqrt(.5))
            self.assertFalse(history[3].step.clipped)
            self.assertEqual(history[2].step.scale, 4.)
            self.assertEqual(history[1].step.describe()["loss"], None)
            self.assertEqual(len(history[5].inputs_sha256), 64)
            self.assertNotEqual(state.digest, start.digest)

    def test_admission(self):
        p, start, batch = fit()
        with self.assertRaisesRegex(InvalidIR, "state exceed"):
            tr.Program(p.source, p.recipe, max_state_bytes=start.nbytes-1)
        with self.assertRaisesRegex(InvalidIR, "public rank-zero"):
            tr.Program(p.source, replace(p.recipe, loss="prediction"))
        with self.assertRaisesRegex(InvalidIR, "inputs"):
            tr.Program(p.source, replace(p.recipe, groups=[tr.Group("prediction", tr.Schedule(.1))]))
        with self.assertRaisesRegex(InvalidIR, "microbatch"):
            p.prepare(start, {})
        with self.assertRaisesRegex(InvalidIR, "microbatch"):
            p.prepare(start, {**batch, "penalty": False})
        with self.assertRaisesRegex(InvalidIR, "another"):
            linear().prepare(start, batch)
        with self.assertRaisesRegex(InvalidIR, "another"):
            tr.Trainer(p, start).commit(tr.Program(p.source, p.recipe).prepare(start, batch), {})
        with self.assertRaises((ValueError, RuntimeError)):
            p.run(start, batch, limits=Limits(max_elements=1))
        with self.assertRaises(TypeError):
            start.values["weights"] = start.parameters["weights"]

    def test_checkpoint_content_and_program_pin(self):
        p, start, batch = fit()
        state = p.run(start, batch).state
        with TemporaryDirectory() as temp:
            path = Path(temp) / "mid"
            state.write(path, max_shard_bytes=8)
            self.assertEqual(p.read(path).digest, state.digest)
            with self.assertRaises((FileExistsError, ValueError)):
                state.write(path)
            with self.assertRaisesRegex(InvalidIR, "pinned"):
                p.read(path, expected_sha256=start.digest)
            with self.assertRaisesRegex(InvalidIR, "another"):
                tr.Program(p.source, replace(p.recipe, clip_norm=.25)).read(path)
            with self.assertRaisesRegex(InvalidIR, "budget"):
                p.read(path, max_bytes=p.state_bytes-1)
            item = next(path.glob("*.safetensors"))
            raw = bytearray(item.read_bytes())
            raw[-1] ^= 1
            item.write_bytes(raw)
            with self.assertRaises(ValueError):
                p.read(path, expected_sha256=state.digest)

    def test_state_role_validation(self):
        p, state, _ = fit()
        for cell in p.cells:
            with self.subTest(role=cell.role), self.assertRaises(InvalidIR):
                tr.State(p, state.clock, {**state.values, cell.read: Tensor.splat(cell.type, 2.)})
        with self.assertRaisesRegex(InvalidIR, "nonfinite"):
            p.initial({"weights": Tensor.splat(p.parameter_types["weights"], math.inf)})
        later = tr.Clock(2, 1, 0, 0, 1, 8.)
        variance = next(c for c in p.cells if c.role == "square")
        for value in (-1., 1.):
            with self.subTest(value=value), self.assertRaises(InvalidIR):
                tr.State(p, later, {**state.values, variance.read: Tensor.splat(variance.type, value)})

    def test_invalid_results_never_publish(self):
        p, state, batch = fit()
        trainer = tr.Trainer(p, state)
        attempt = trainer.begin(batch)
        outputs = evaluate(p.graph, attempt.feed)
        parameter = next(c.write for c in p.cells if c.role == "parameter")
        for key, value in ((p.measures.applied, True), (p.measures.length, -.5),
                           (p.measures.peak, math.inf), ("loss", math.nan), (parameter, 1.)):
            broken = {**outputs, key: Tensor.splat(outputs[key].type, value)}
            with self.subTest(key=key), self.assertRaises(InvalidIR):
                trainer.commit(attempt, broken)
            self.assertIs(trainer.state, state)
        with self.assertRaisesRegex(InvalidIR, "training output"):
            trainer.commit(attempt, {})
        step = trainer.commit(attempt, outputs)
        self.assertIs(trainer.state, step.state)

    def test_optimistic_concurrent_completion(self):
        p, state, batch = fit()
        trainer = tr.Trainer(p, state)
        prepared = [trainer.begin(batch) for _ in range(4)]
        outputs = evaluate(p.graph, prepared[0].feed)
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(trainer.commit, a, outputs) for a in prepared]
        failures = [f.exception() for f in futures if f.exception()]
        self.assertEqual(len(failures), 3)
        self.assertTrue(all(isinstance(item, tr.StaleState) for item in failures))
        self.assertEqual(trainer.state.clock.attempts, 1)
        for copier in (copy.copy, copy.deepcopy):
            with self.assertRaises(TypeError):
                copier(trainer)

    def test_no_target_fallback(self):
        p, state, batch = fit()
        trainer = tr.Trainer(p, state)
        for bad in (None, "native", "reference", rv64.Options()):
            with self.assertRaisesRegex(InvalidIR, "executor"):
                trainer.train(batch, bad)
        with self.assertRaisesRegex(InvalidIR, "directory"):
            trainer.train(batch, tr.Reference(), directory="launch")
        with self.assertRaisesRegex(InvalidIR, "module"):
            tr.Native(None, None)
        self.assertIs(trainer.state, state)



class FactoredTest(unittest.TestCase):
    def test_storage_geometry(self):
        for shape, expected in (((32, 64), 96), ((3, 32, 64), 288), ((2, 2), 4), ((1, 16), 16),
                                ((2, 3), 5), ((5,), 5), ((), 1)):
            with self.subTest(shape=shape):
                p = linear(tr.Adafactor(), shape=shape)
                self.assertEqual(p.state_bytes, 4*(math.prod(shape)+expected))
                self.assertEqual(tr.Recipe.loads(p.recipe.dumps()), p.recipe)
        dense = linear(tr.Adafactor(min_dimension=8), shape=(3, 5))
        self.assertEqual(dense.state_bytes, 120)

    def test_factored_numerics(self):
        rng = np.random.default_rng(86)
        for shape in ((2, 4, 3), (3, 5), (4,), ()):
            with self.subTest(shape=shape):
                method = tr.Adafactor(momentum=.25, scale_floor=.1, epsilon=.001,
                                      power=.5, clip_threshold=1.)
                p = linear(method, shape=shape, rate=.75, decay=.05)
                w = np.asarray(rng.normal(size=shape), dtype=np.float64)
                state = init(p, w)
                moment = square = rows = columns = 0.
                for t in range(1, 7):
                    g = rng.normal(size=shape)*t
                    blend = 1./math.sqrt(t)
                    raw = g*g+.001
                    if len(shape) >= 2:
                        rows = (1.-blend)*rows+blend*raw.mean(axis=-1, keepdims=True)
                        columns = (1.-blend)*columns+blend*raw.mean(axis=-2, keepdims=True)
                        square = rows*columns/rows.mean(axis=-2, keepdims=True)
                    else:
                        square = (1.-blend)*square+blend*raw
                    update = g/np.sqrt(square)
                    update /= max(1., np.sqrt(np.mean(update**2)))
                    rate = min(.75, 1./math.sqrt(t))*max(.1, np.sqrt(np.mean(w**2)))
                    moment = .25*moment+.75*rate*update
                    w = (1.-.05*rate)*w-moment
                    result = p.run(state, feed(p, g))
                    state = result.state
                    self.assertIs(result.action, tr.Action.APPLIED)
                    np.testing.assert_allclose(state.parameters["weight"].array(), w, rtol=2.e-5, atol=2.e-6)

    def test_zero_and_overflow(self):
        p = linear(tr.Adafactor(scale_parameter=False), shape=(3, 4))
        zero = np.zeros((3, 4))
        before = init(p, zero)
        step = p.run(before, feed(p, zero))
        self.assertIs(step.action, tr.Action.APPLIED)
        self.assertEqual(step.state.parameters, before.parameters)
        large = p.run(step.state, feed(p, np.full((3, 4), 1.e19)))
        self.assertIs(large.action, tr.Action.APPLIED)
        skipped = p.run(large.state, feed(p, np.full((3, 4), 1.e21)))
        self.assertIs(skipped.action, tr.Action.SKIPPED)
        self.assertEqual(large.state.values, skipped.state.values)

    def test_rejected_parameters(self):
        for opts in (dict(power=0), dict(power=2), dict(min_dimension=-1), dict(momentum=1.),
                     dict(epsilon=-.5), dict(clip_threshold=.5), dict(relative_step=1)):
            with self.subTest(options=opts), self.assertRaises(InvalidIR):
                tr.Adafactor(**opts)
