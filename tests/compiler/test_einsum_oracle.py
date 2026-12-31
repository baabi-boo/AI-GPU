# SPDX-License-Identifier: Apache-2.0
"""Reduced-precision decoding, direct rounding, address tracing and mixed derivatives."""

from dataclasses import replace
import itertools
import struct
import unittest

import numpy as np

from aigpu_cc import InvalidIR, Tensor, autodiff as ad, rv64
from aigpu_cc.ir import ArithmeticFault
from aigpu_cc.passes import einsum as es
from test_einsum import example, fp, integers


class Trace(unittest.TestCase):
    def test_stride_walk_and_subintervals(self):
        eq = es.Equation("...ijj,kb,...ik->b", [
            fp((2, 3, 3, 3), layout="column"), fp((2, 5), "bf16"), fp((1, 1, 2), "fp16"),
        ])
        routing = es.Routing(eq)
        self.assertEqual(routing.describe()["result_order"], ("b",))
        for offset in range(eq.output.type.numel):
            rows = list(routing.offsets(offset))
            self.assertEqual(len(rows), eq.summands)
            for n, item in enumerate(rows):
                path = routing.trace(offset, n)
                self.assertEqual(path.output, (offset,))
                self.assertEqual(item, tuple(field.element for field in path.factors))
                self.assertEqual(path.factors[1].byte, item[1]*2)
                self.assertEqual(path.factors[0].coordinate[-2], path.factors[0].coordinate[-1])
                self.assertEqual(path.factors[2].coordinate[:2], (0, 0))
            self.assertEqual(list(routing.offsets(offset, start=2, stop=11)), rows[2:11])
        self.assertEqual(list(routing.offsets(0, start=eq.summands)), [])
        with self.assertRaises(InvalidIR):
            routing.trace(5)
        with self.assertRaises(InvalidIR):
            list(routing.offsets(0, start=3, stop=1))

    def test_arbitrary_deep_reductions(self):
        eq = example("ab,cd,ef,gh,ij,kl->", *((65535, 65535),)*6)
        routing = es.Routing(eq)
        self.assertGreater(eq.summands, 1 << 128)
        last, = routing.offsets(0, start=eq.summands-1)
        self.assertEqual(last, (65535**2-1,)*6)
        description = routing.trace(0, eq.summands-1).describe()
        self.assertEqual(description["reduction"], (65534,)*12)
        with self.assertRaises(InvalidIR):
            es.charge(eq).admit(es.Budget())

    def test_broadcast_matrix_addresses(self):
        a = fp((2, 2, 3, 5), "fp16")
        b = fp((1, 2, 4, 5), "fp16", "column")
        plan = es.Plan(es.Equation("bhqd,bhkd->bhqk", [a, b]))
        # Batch 1, head 0, query row 2, key row 2, feature 4.
        trace = es.witness(plan, 34, 4)
        product = trace.visits[-1].product
        self.assertEqual((product.b, product.m, product.n, product.k), (2, 2, 2, 4))
        self.assertEqual(product.left.byte, a.byte_offset((1, 0, 2, 4)))
        self.assertEqual(product.right.byte, b.byte_offset((0, 0, 2, 4)))
        self.assertEqual(product.output.byte, 34*4)
        self.assertEqual(trace.visits[-1].reduced, (("d", 4),))

    def test_collapsed_batch_and_singleton_subtree(self):
        e = example("abcdefgx,abcdefgx->abcdefg", (1, 2, 1, 2, 1, 2, 1, 3),
                    (2, 1, 2, 1, 2, 1, 2, 3))
        item = es.witness(es.Plan(e), 127, 2).visits[-1]
        self.assertEqual(item.product.output.coordinate, (127, 0, 0))
        self.assertEqual(item.product.left.coordinate, (127, 0, 2))
        eq = example("ij,kj,jl->ikl", (3, 1), (4, 1), (7, 5))
        plan = es.Plan(eq, path=((0, 1), 2))
        checked = es.witness(plan, 59, 6)
        local = next(entry for entry in checked.visits if entry.mask == 3)
        self.assertEqual(local.result.coordinate, (2, 3, 0))
        self.assertIsNone(local.product)
        self.assertEqual(checked.visits[-1].product.k, 6)


def scalar(value, dtype="fp32"):
    return Tensor.from_array(value, dtype=dtype)


class Rounding(unittest.TestCase):
    def test_mixed_dyadics(self):
        rng = np.random.default_rng(812)
        for left, right in itertools.product(("fp16", "bf16", "fp32"), repeat=2):
            with self.subTest(types=(left, right)):
                a = Tensor.from_array(rng.normal(size=(4, 3)), dtype=left, layout="column")
                b = Tensor.from_array(rng.normal(size=(3, 5)), dtype=right)
                eq = es.Equation("ij,jk->ik", [a.type, b.type])
                answer = es.oracle(eq, a, b)
                dot = a.array().astype("f8") @ b.array().astype("f8")
                np.testing.assert_equal(answer.output.array(), dot.astype("f4"))

    def test_one_rounding_and_halfway_ties(self):
        for tail, expected_bits in ((0., 0x3f800000), (2.**-100, 0x3f800001), (-2.**-100, 0x3f800000)):
            values = Tensor.from_array([1., 2.**-24, tail], dtype="fp32")
            eq = example("x->", (3,))
            answer = es.point(eq, values, ordinal=0)
            self.assertEqual(answer.word, expected_bits)
            self.assertEqual(answer.describe()["binary_exponent"], -149)
            self.assertEqual(es.oracle(eq, values).output.data, struct.pack("<I", expected_bits))
        # Binary64 rounds away the positive tie breaker before narrowing.
        self.assertEqual(np.float32(1.+2.**-24+2.**-100), 1.)

    def test_subnormal_overflow_and_signed_zero(self):
        multiply = example(",->", (), ())
        tiny = scalar(2.**-149)
        for weight, bits in (
                (.5, 0), (-.5, 1 << 31), (1.5, 2), (2.5, 2), (-3.5, (1 << 31)+4),
                (2.**23, 1 << 23), (2.**24-1, (1 << 24)-1)):
            self.assertEqual(es.point(multiply, tiny, scalar(weight), ordinal=0).word, bits)
        with self.assertRaisesRegex(ArithmeticFault, "finite FP32"):
            es.oracle(multiply, scalar(2.**100), scalar(2.**30))
        for bad in (float("nan"), float("inf"), -float("inf")):
            with self.assertRaisesRegex(ArithmeticFault, "nonfinite"):
                es.oracle(multiply, scalar(bad), tiny)

    def test_half_and_bfloat_extrema(self):
        for dtype, values in (("fp16", [2.**-24, -2.**-14, 65504]),
                              ("bf16", [2.**-133, -2.**-126, (2-2.**-7)*2.**127])):
            data = Tensor.from_array(values, dtype=dtype)
            equation = es.Equation("x->x", [data.type])
            answer = es.oracle(equation, data)
            np.testing.assert_equal(answer.output.array(), np.array(values, dtype="f4"))

    def test_cancellation_witness_and_mismatch(self):
        e = example("ab->a", (3, 3))
        data = Tensor.from_array([[0, 0, 0], [2.**100, 1., -2.**100], [2, 4, -6]], dtype="fp32")
        case = es.Case(e, data)
        self.assertEqual(case.expected.cancellations, 1)
        self.assertEqual(case.expected.worst.ordinal, 2)
        self.assertIsNone(case.expected.worst.lost_bits)
        self.assertEqual(es.point(e, data, ordinal=0).lost_bits, 0)
        self.assertEqual(es.point(e, data, ordinal=1).lost_bits, 101)
        p = es.Program(es.Plan(e))
        outputs = p.interpret(case)
        v = p.check(case, outputs)
        self.assertFalse(v.passed)
        self.assertEqual(v.comparisons[0].first_mismatch, (1,))
        with self.assertRaises(rv64.Mismatch):
            v.require()
        self.assertTrue(p.check(case, outputs, rv64.Tolerance(atol=1.)).passed)


class Reverse(unittest.TestCase):
    def test_zero_products_and_shared_coordinates(self):
        eq = es.Equation("ii,i,j->j", [fp((3, 3), "fp16", "column"), fp((1,), "bf16"), fp((2,))])
        data = Tensor.from_array(np.diag([2., 3., 4.]), eq.terms[0].type)
        scale = Tensor.splat(eq.terms[1].type, 0.)
        y = Tensor.from_array([1., 2.], eq.terms[2].type)
        seed = Tensor.from_array([5., 7.], eq.output.type)
        answer = es.oracle(eq, data, scale, y, seed=seed)
        ddata, dscale, dy = answer.gradients
        self.assertEqual(ddata.type.layout, "column")
        self.assertEqual(np.count_nonzero(ddata.array()), 0)
        self.assertEqual(np.count_nonzero(dy.array()), 0)
        self.assertEqual(dscale.array().item(), 9*19)
        case = es.Case(eq, data, scale, y, seed=seed)
        p = es.Program(es.Plan(eq), gradients=True)
        self.assertEqual(p.public(p.interpret(case))["dx1"], dscale)
        # Off-diagonal coordinates may never receive an update.
        second = es.oracle(eq, data, Tensor.splat(scale.type, 1.), y, seed=seed)
        np.testing.assert_equal(second.gradients[0].array(), np.eye(3)*19)

    def test_logical_budget(self):
        eq = example("a,b,ai->i", (3,), (4,), (3, 5))
        values = integers(eq.terms)
        seed = Tensor.splat(eq.output.type, .5)
        cost = es.charge(eq, gradients=True)
        self.assertEqual(cost.adjoints, 22)
        self.assertEqual(cost.products, 60)
        bound = es.Budget(cost.work, cost.bytes)
        self.assertEqual(es.oracle(eq, *values, seed=seed, budget=bound).charge, cost)
        for key in ("work", "bytes"):
            smaller = replace(bound, **{key: getattr(bound, key)-1})
            with self.assertRaisesRegex(InvalidIR, "oracle"):
                es.oracle(eq, *values, seed=seed, budget=smaller)
        with self.assertRaises(InvalidIR):
            es.oracle(eq, *values, seed=scalar(1))
        with self.assertRaises(InvalidIR):
            es.oracle(eq, *values[1:])
        with self.assertRaises(InvalidIR):
            es.oracle(eq, *reversed(values))
        with self.assertRaises(InvalidIR):
            es.Budget(work=0)

    def test_case_is_not_portable_across_expressions(self):
        eq = example("ij", (2, 2))
        wrong = example("ij->ji", (2, 2))
        args = integers(eq.terms)
        case = es.Case(eq, *args)
        with self.assertRaises(InvalidIR):
            es.Program(es.Plan(wrong)).feed(case)
        with self.assertRaises(InvalidIR):
            es.Program(es.Plan(eq), gradients=True).feed(case)
        with self.assertRaises(InvalidIR):
            es.Program(es.Plan(eq), differentiation=ad.Policy())
        program = es.Program(es.Plan(eq))
        for bad in ({}, {"x0": scalar(1)}, None):
            with self.assertRaises(InvalidIR):
                program.check(case, bad)
