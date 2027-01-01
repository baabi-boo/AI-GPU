# SPDX-License-Identifier: Apache-2.0
"""Reference recurrence, exact pairing and persistent chunk derivative sweeps."""

from dataclasses import replace
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Tensor
import aigpu_triton as gpu
from aigpu_triton import sequence as seq


TARGET = gpu.Reference()


def draw(plan, seed=54):
    rng = np.random.default_rng(seed)

    def real(t):
        return (rng.normal(size=t.shape)*.65).astype("f4")

    a, b, initial = real(plan.series), real(plan.series), real(plan.edge)
    reset = rng.random(size=plan.resets.shape) < .18
    g, terminal = real(plan.series), real(plan.edge)
    ds, db, delta = real(plan.series), real(plan.series), real(plan.edge)
    return (a, b, initial, reset), (ds, db, delta), (g, terminal)


def serial(primal, delta, grad):
    a, b, first, reset = primal
    ds, db, dfirst = delta
    dy, dlast = grad
    y, dy0 = first.astype("f8"), dfirst.astype("f8")
    states = np.empty_like(a, dtype="f8")
    tangents = np.empty_like(states)
    saved = np.empty_like(states)
    for t in range(a.shape[1]):
        prev = np.where(reset[:, t, None], 0., y)
        dprev = np.where(reset[:, t, None], 0., dy0)
        saved[:, t] = prev
        y = prev*a[:, t]+b[:, t]
        dy0 = prev*ds[:, t]+a[:, t]*dprev+db[:, t]
        states[:, t] = y
        tangents[:, t] = dy0
    scale = np.empty_like(states)
    shift = np.empty_like(states)
    carry = dlast.astype("f8")
    for t in reversed(range(a.shape[1])):
        direction = dy[:, t]+carry
        scale[:, t] = direction*saved[:, t]
        shift[:, t] = direction
        carry = np.where(reset[:, t, None], 0., direction*a[:, t])
    return states, tangents, scale, shift, carry


def assert_fp32(actual, expected):
    np.testing.assert_allclose(actual, expected, rtol=8.e-6, atol=1.e-6)


class Sequence(unittest.TestCase):
    def test_steps(self):
        for steps, tile, scheme in ((1, 1, "tree"), (2, 7, "tree"), (8, 4, "doubling"),
                                    (11, 3, "tree"), (12, 7, "doubling")):
            p = seq.Plan(4, steps, 3, tile, scheme)
            primal, delta, grad = draw(p)
            primal[-1][0, :] = True
            primal[-1][1, :] = False
            expected = serial(primal, delta, grad)
            out = p.forward(*primal, launch=TARGET)
            direction = out.tape.jvp(*delta, launch=TARGET)
            derivative = out.tape.vjp(*grad, launch=TARGET)
            for value, reference in zip((out.states, direction.states, derivative.scale,
                                         derivative.shift, derivative.initial), expected, strict=True):
                assert_fp32(value.array(), reference)
            self.assertEqual(p.blocks, len(p.networks))
            self.assertEqual(sum(p.lengths), steps)
            self.assertEqual(p.tape_bytes, sum(v.type.nbytes for v in out.tape.arguments().values()))
            self.assertEqual(out.final, Tensor.from_array(out.states.array()[:, -1]))
            self.assertEqual(direction.final, Tensor.from_array(direction.states.array()[:, -1]))
            check = seq.check(direction, derivative)
            self.assertEqual(check.failures(rtol=1.e-6), ())
            self.assertEqual(check.describe()["batch"], 4)

    def test_snapshot_and_terminal(self):
        p = seq.Plan(2, 7, 3, 3)
        primal, delta, grad = draw(p)
        grad[0][:] = 0
        expected = serial(primal, delta, grad)
        out = p.forward(*primal, launch=TARGET)
        for arg in primal:
            arg[:] = 0
        v = out.tape.jvp(*delta, launch=TARGET)
        g = out.tape.vjp(*grad, launch=TARGET)
        assert_fp32(g.initial.array(), expected[-1])
        assert_fp32(v.states.array(), expected[1])
        zero = out.tape.vjp(grad[0], launch=TARGET)
        np.testing.assert_array_equal(zero.scale.array(), 0.)
        np.testing.assert_array_equal(zero.shift.array(), 0.)
        np.testing.assert_array_equal(zero.initial.array(), 0.)
        second = p.forward(*primal, launch=TARGET)
        with self.assertRaisesRegex(gpu.LanguageError, "different primal"):
            seq.check(v, second.tape.vjp(*grad, launch=TARGET))
        with self.assertRaisesRegex(gpu.ResourceError, "product"):
            seq.check(v, g, max_products=seq.check(v, g).products-1)
        with self.assertRaisesRegex(gpu.LanguageError, "shapes"):
            seq.check(replace(v, scale=v.initial), g)
        with self.assertRaisesRegex(gpu.LanguageError, "tolerance"):
            seq.check(v, g).failures(rtol=float("nan"))

    def test_subnormal_derivative_discrepancy(self):
        p = seq.Plan(2, 1, 2, 1)
        a = np.zeros(p.series.shape, "f4")
        b = np.zeros_like(a)
        flags = np.zeros(p.resets.shape, bool)
        zeros = np.zeros(p.edge.shape, "f4")
        out = p.forward(a, b, zeros, flags, launch=TARGET)
        huge = 2.**110
        tiny = 2.**-149
        pair = np.array([[[huge, tiny]], [[huge, -tiny]]], dtype="f4")
        v = out.tape.jvp(a, pair, zeros, launch=TARGET)
        g = out.tape.vjp(np.abs(pair), launch=TARGET)
        self.assertFalse(seq.check(v, g).failures(rtol=0.))
        missing = pair.copy()
        missing[:, 0, 1] = 0.
        partial = replace(v, shift=Tensor.from_array(missing))
        found = seq.check(partial, g)
        self.assertEqual(found.failures(rtol=0.), (0, 1))
        self.assertEqual([row.residual for row in found.rows], [2.**-298, -(2.**-298)])
        self.assertTrue(all(row.input_dot == row.output_dot for row in found.rows))
        self.assertGreater(found.worst.relative, 0.)

    def test_admission(self):
        for shape in ((0, 1, 1, 1), (1, 17, 1, 1), (1, 512, 512, 512), (4096, 4096, 1, 4096)):
            with self.assertRaises(ValueError):
                seq.Plan(*shape)
        p = seq.Plan(1, 5, 3, 2)
        primal, _, _ = draw(p)
        with self.assertRaisesRegex(ValueError, "forward"):
            p.compile("unknown")
        for bad in (gpu.Reference(writeback=True), None, object()):
            with self.assertRaisesRegex(gpu.LanguageError, "Reference"):
                p.forward(*primal, launch=bad)
        a, b, x, mask = primal
        for bad in (a.astype("f8"), a[:, 1:], a.transpose(0, 2, 1)):
            with self.assertRaises(gpu.LanguageError):
                p.forward(bad, b, x, mask, launch=TARGET)
        for val in (float("nan"), float("inf")):
            b[0, 4, 2] = val
            with self.assertRaisesRegex(ArithmeticError, r"shift at \(0, 4, 2\)"):
                p.forward(a, b, x, mask, launch=TARGET)
        with self.assertRaisesRegex(ArithmeticError, "nonfinite"):
            p.forward(np.full_like(a, 1.e30), np.ones_like(a), x, np.zeros_like(mask), launch=TARGET)


def split(array, lengths):
    ends = np.cumsum(lengths)
    return tuple(np.ascontiguousarray(array[:, end-n:end]) for end, n in zip(ends, lengths, strict=True))


def chunk_outputs(products, field):
    return np.concatenate([getattr(v, field).array() for v in products], axis=1)


class PersistentRecordings(unittest.TestCase):
    def test_ragged_history(self):
        lengths = (2, 5, 1, 7)
        p = seq.Plan(2, sum(lengths), 5, 4)
        primal, delta, grad = draw(p, 819)
        a, b, initial, flags = primal
        flags[0, 2] = True
        flags[1, 1] = True
        expected = serial(primal, delta, grad)
        recording = seq.Recording(initial, tile=p.tile)
        chunks = []
        for scale, shift, mask in zip(*(split(x, lengths) for x in (a,b,flags)), strict=True):
            update = recording.append(scale, shift, mask, launch=TARGET)
            self.assertEqual(update.start, recording.steps)
            self.assertEqual(update.tape.initial, recording.final)
            self.assertEqual(update.report.target, "reference")
            recording = update.recording
            chunks.append(update)
        self.assertEqual(recording.boundaries, (0, 2, 7, 8, 15))
        self.assertEqual(recording.describe()["chunks"], len(chunks))
        self.assertEqual(recording.nbytes, p.edge.nbytes+sum(t.plan.tape_bytes for t in recording.tapes))
        self.assertEqual(recording.after(0), Tensor.from_array(initial))
        self.assertEqual(recording.after(p.steps), chunks[-1].final)
        for time in range(p.steps):
            assert_fp32(recording.after(time+1).array(), expected[0][:, time])
        tangents = recording.jvp(split(delta[0], lengths), split(delta[1], lengths), delta[2],
                                  launch=[TARGET]*len(chunks))
        gradients = recording.vjp(split(grad[0], lengths), grad[1], launch=TARGET)
        for value, reference in zip((chunk_outputs(chunks, "states"), chunk_outputs(tangents, "states"),
                                     chunk_outputs(gradients, "scale"), chunk_outputs(gradients, "shift"),
                                     gradients[0].initial.array()), expected, strict=True):
            assert_fp32(value, reference)
        found = seq.check_recording(tangents, gradients)
        self.assertEqual(found.products, 3*p.series.numel+2*p.edge.numel)
        self.assertFalse(found.failures())
        broken = replace(tangents[1], initial=Tensor.splat(p.edge, 1.))
        with self.assertRaisesRegex(gpu.LanguageError, "disconnected derivative"):
            seq.check_recording((tangents[0], broken), gradients[:2])
        fresh = recording.detach()
        self.assertEqual(fresh.chunks, 0)
        self.assertEqual(fresh.nbytes, p.edge.nbytes)
        self.assertEqual(fresh.final, recording.final)
        tail = split(grad[0], lengths)[-1]
        with self.assertRaisesRegex(gpu.LanguageError, "empty"):
            fresh.vjp([tail], launch=TARGET)

    def test_branch(self):
        p = seq.Plan(2, 3, 2, 2, "doubling")
        initial = np.ones(p.edge.shape, dtype="f4")
        scale = np.ones(p.series.shape, dtype="f4")
        reset = np.zeros(p.resets.shape, dtype=bool)
        start = seq.Recording(initial, tile=p.tile, strategy=p.strategy)
        initial[:] = 222.
        tip = start.append(scale, scale, reset, launch=TARGET).recording
        left = tip.append(scale, -scale, reset, launch=TARGET).recording
        right = tip.append(scale, scale, reset, launch=TARGET).recording
        np.testing.assert_array_equal(left.final.array(), 1.)
        np.testing.assert_array_equal(tip.final.array(), 4.)
        np.testing.assert_array_equal(right.final.array(), 7.)
        self.assertIs(left.tapes[0], right.tapes[0])
        with self.assertRaisesRegex(gpu.LanguageError, "one array"):
            right.vjp([], launch=TARGET)
        with self.assertRaisesRegex(gpu.LanguageError, "chunk 1"):
            right.vjp([scale, scale.astype("f2")], launch=TARGET)
        with self.assertRaisesRegex(gpu.LanguageError, "one launch"):
            right.vjp([scale, scale], launch=(TARGET,))
        with self.assertRaises(ValueError):
            right.after(7)

    def test_quotas_before_conversion(self):
        p = seq.Plan(1, 4, 4, 3)
        (a, b, x, mask), _, _ = draw(p)
        bound = p.edge.nbytes+p.tape_bytes
        record = seq.Recording(x, tile=p.tile, retention=seq.Retention(bound, 2))
        record = record.append(a, b, mask, launch=TARGET).recording
        self.assertEqual(record.nbytes, bound)
        with patch.object(Tensor, "from_array", side_effect=AssertionError):
            with self.assertRaisesRegex(gpu.ResourceError, "bytes"):
                record.append(a, b, mask, launch=TARGET)
            with self.assertRaisesRegex(gpu.ResourceError, "bytes"):
                seq.Recording(x, tile=p.tile, retention=seq.Retention(p.edge.nbytes-1, 1))
        start = seq.Recording(x, tile=p.tile, retention=seq.Retention(max_chunks=1))
        with self.assertRaisesRegex(gpu.ResourceError, "chunks"):
            start.append(a, b, mask, launch=TARGET).recording.plan(1)


if __name__ == "__main__":
    unittest.main()
