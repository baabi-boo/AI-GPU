# SPDX-License-Identifier: Apache-2.0
"""Compare owner-local proposals against independent full-model NumPy references."""

from copy import copy
import importlib.util
import math

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_ccl.replicated as rp
import aigpu_ccl.training as tr
import aigpu_drm as d
from managed_case import equal
from train_case import Train


def f32(value):
    return np.array(value, dtype=np.float32)


def f64(value):
    return np.array(value, dtype=np.float64)


def averages(gradients, scale):
    return {name: f32(np.mean([f64(row[name]) for row in gradients], axis=0) / scale)
            for name in gradients[0]}


def reference_adam(group, step, input_, value, grad):
    p = group.method
    first = f32(f64(input_["first"]) * p.beta1 + grad * (1 - p.beta1))
    second = f32(f64(input_["second"]) * p.beta2 + grad**2 * (1 - p.beta2))
    result = {"first": first, "second": second}
    largest = second
    if getattr(p, "amsgrad", False):
        largest = np.maximum(input_["maximum"], largest)
        result["maximum"] = f32(largest)
    corrected = f64(first) / (1 - p.beta1**step)
    variance = f64(largest) / (1 - p.beta2**step)
    direction = corrected / (np.sqrt(variance) + p.epsilon) + group.decay * value
    trust = None
    if isinstance(p, tr.LAMB):
        a = np.linalg.norm(value)
        b = np.linalg.norm(direction)
        trust = min(p.cap or np.inf, a / b) if a and b else 1
        direction *= trust
    return direction, result, trust


def reference(group, previous, g, step, rate):
    p = group.method
    value = f64(previous["master"])
    result = {}
    trust = None
    if isinstance(p, tr.SGD):
        raw = g + (0 if p.decoupled else group.decay) * value
        if p.momentum:
            m = f64(previous["velocity"])
            stored = raw if step == 1 else p.momentum*m + raw*(1-p.dampening)
            result["velocity"] = f32(stored)
            v = f64(result["velocity"])
            raw = raw + p.momentum*v if p.nesterov else v
        direction = raw + (group.decay if p.decoupled else 0) * value
    elif isinstance(p, tr.Lion):
        v = f64(previous["velocity"])
        direction = np.sign(p.beta1*v + (1-p.beta1)*g) + group.decay*value
        result["velocity"] = f32(p.beta2*v + (1-p.beta2)*g)
    else:
        direction, result, trust = reference_adam(group, step, previous, value, g)
    result["master"] = f32(value - rate * direction)
    result["average"] = f32(.75*f64(previous["average"]) + .25*f64(result["master"]))
    return result, trust


class Dense(Train):
    def test_field_groups(self):
        rng = np.random.default_rng(917)
        methods = {
            "adam": tr.AdamW(.25, .5, 1e-5),
            "ams": tr.AdamW(.5, .25, amsgrad=True),
            "bias": tr.SGD(),
            "conv": tr.SGD(.5, dampening=.25),
            "emb": tr.LAMB(cap=.4),
            "gain": tr.Lion(),
            "head": tr.SGD(.25, nesterov=True, decoupled=True),
            "scalar": tr.LAMB(),
        }
        values = {k: rng.normal(size=(5, 7)).astype("f4") for k in methods}
        values["bias"] = np.arange(1, 3, dtype=np.float32)
        values["emb"] = values["emb"].astype("f2")
        values["scalar"] = f32(0)
        groups = {k: tr.Parameters(method, .1, .05, tr.Schedule(2, 4, .5))
                  for k, method in methods.items()}
        fields = {"scalar": m.Field.owner((), "f4", 3, 2)}
        for name, array in values.items():
            if name != "scalar":
                fields[name] = m.Field.balanced(array.shape, array.dtype, 3,
                                                1 if name in ("conv", "emb") else 0)
        results = self.open(values, groups, placement=m.Placement(fields), clip=1.25, ema=.75,
                            limits=rp.BucketLimits(bytes=90), scale=tr.Scale(8, 2, 32, 2))
        for output in results:
            equal(output.weights.arrays(), values)
        expected = self.inspect(results)
        for step, factor in enumerate((.5, 1, .75, .5, .5), 1):
            scale = results[0].clock.scale
            grads = [{key: f32(rng.normal(size=value.shape) * scale)
                      for key, value in values.items()} for _ in range(3)]
            current = averages(grads, scale)
            norm = math.sqrt(sum(float(np.sum(f64(raw)**2)) for raw in current.values()))
            clip = min(1, 1.25 / norm)
            results = self.step(results, grads)
            state = self.inspect(results)
            event = results[0].observation
            kinds = [s.kind for s in results[0].receipt.stages]
            self.assertEqual(kinds.count("reduce_scatter"), len(self.plan.reduce.buckets))
            self.assertEqual(kinds.count("all_gather"), len(self.plan.gather.buckets))
            self.assertAlmostEqual(event.norm, norm, 11)
            self.assertAlmostEqual(event.clip, clip, 11)
            self.assertEqual(results[0].clock.updates, step)
            self.assertEqual(results[0].clock.scale, min(32, 8 << (step // 2)))
            for name, group in groups.items():
                rate = group.rate * factor
                self.assertAlmostEqual(dict(event.rates)[name], rate)
                expected[name], trust = reference(group, expected[name], f64(current[name])*clip,
                                                  step, rate)
                if trust is not None:
                    self.assertAlmostEqual(dict(event.trust)[name], trust, 7)
                self.assertEqual(expected[name].keys(), state[name].keys())
                for role, value in expected[name].items():
                    np.testing.assert_allclose(state[name][role], value, rtol=2e-6, atol=1e-7)
            for output in results:
                actual = output.weights.arrays()
                for key, spec in values.items():
                    self.assertEqual(actual[key].dtype, spec.dtype)
                    np.testing.assert_allclose(actual[key], expected[key]["master"].astype(spec.dtype),
                                               rtol=2e-6, atol=1e-7)
        for average, role in ((True, "average"), (False, "master")):
            jobs = self.run_ranks(lambda i: self.plan.evaluate(
                self.groups[i], results[i].state, self.leases[i], average=average))
            for rank, result in enumerate(jobs):
                self.receipt(result.receipt, rank, 0)
                raw = {key: state[key][role].astype(value.dtype) for key, value in values.items()}
                equal(result.weights.arrays(), raw)
                with copy(result) as held:
                    result.close()
                    equal(held.weights.arrays(), raw)

    def test_inactive_owners_and_scalar(self):
        arrays = {"a": f32(7)}
        placement = m.Placement({"a": m.Field.owner((), "f4", 3, 2)})
        previous = self.open(arrays, tr.Parameters(tr.SGD(), .5), placement=placement)
        self.assertFalse(self.plan.storage(1).slots)
        self.assertGreater(self.plan.storage(0).slots_storage, 0)
        self.assertGreater(self.plan.storage(1).output_storage, 0)
        current = self.step(previous, [{"a": f32(x)} for x in (1, 2, 3)])
        self.assertEqual(current[0].state.inspect(), {})
        self.assertEqual(current[1].state.inspect(), {})
        self.assertEqual(current[2].state.inspect()["a"]["master"], 6)
        for output in current:
            with copy(output) as held:
                output.close()
                equal(held.weights.arrays(), {"a": f32(6)})
                self.assertFalse(held.state.closed)
            self.assertTrue(held.state.closed)
        for output in previous:
            equal(output.weights.arrays(), arrays)

    def test_immutable_state(self):
        values = {"a": f32([1, 2])}
        start = self.open(values, tr.Parameters(tr.SGD(), 1), size=1)
        result = start[0]
        state = self.own(copy(result.state))
        state.inspect()["a"]["master"].fill(99)
        with result.weights.bundle() as model, model.at("a") as field:
            with self.assertRaises((d.DriverError, ValueError)):
                field.write(f32([7, 7]))
        with result.weights.freeze() as held:
            result.close()
            equal(held.arrays(), values)
        equal({"a": state.inspect()["a"]["master"]}, values)
        with self.assertRaises(RuntimeError):
            result.state.inspect()
        self.assertGreater(self.plan.storage(0).working, self.plan.storage(0).slots)

    def test_raw_bfloat16(self):
        self.start(2)
        plan = tr.Optimizer(m.Placement({"weight": m.Field.balanced((3,), "bfloat16", 2)}),
                            tr.Parameters(tr.SGD(), .5))
        data = {"weight": np.array([0x3f80, 0x4000, 0x4040], dtype="u2")}
        inputs = self.distribute(plan.placement, data, bits=True)
        start = self.run_ranks(lambda i: plan.initialize(self.groups[i], inputs[i], self.leases[i]))

        def step(i):
            with plan.gradient(i).upload(self.leases[i], {"weight": f32([1, 1, 1])}) as gradient:
                return plan.step(self.groups[i], start[i].state, gradient, self.leases[i])
        current = self.run_ranks(step)
        for item in current:
            equal({"weight": np.array([0x3f00, 0x3fc0, 0x4020], "u2")},
                  item.weights.arrays(bits=True))

    def test_fp8(self):
        if importlib.util.find_spec("ml_dtypes") is None:
            self.skipTest("requires optional numeric FP8 dtypes")
        import ml_dtypes
        arrays = {"key": np.array([1, 2, 3], ml_dtypes.float8_e4m3fn),
                  "value": np.array([1, 2, 3], ml_dtypes.float8_e5m2)}
        start = self.open(arrays, tr.Parameters(tr.SGD(), .125), size=2)
        current = self.step(start, [{key: f32([1, 2, 3]) for key in arrays}] * 2)
        for result in current:
            expected = {k: (v.astype("f4")*.875).astype(v.dtype) for k, v in arrays.items()}
            equal(result.weights.arrays(), expected)

    def test_decoupled_full_decay_preserves_direction(self):
        methods = {
            "sgd": tr.SGD(decoupled=True),
            "nesterov": tr.SGD(.5, nesterov=True, decoupled=True),
            "lion": tr.Lion(),
            "adam": tr.AdamW(0, 0, epsilon=1, amsgrad=True),
        }
        initial = {k: f32([2**80, -2**80, 0]) for k in methods}
        settings = {k: tr.Parameters(rule, rate=.25, decay=4) for k, rule in methods.items()}
        first = self.open(initial, settings)
        gradients = {k: f32([1, -1, 1]) for k in methods}
        second = self.step(first, [gradients] * self.size)
        fields = self.inspect(second)
        for name, expected in (("sgd", .25), ("nesterov", .375), ("lion", .25), ("adam", .125)):
            wanted = f32([-expected, expected, -expected])
            np.testing.assert_array_equal(fields[name]["master"], wanted)
            for result in second:
                np.testing.assert_array_equal(result.weights.arrays()[name], wanted)
