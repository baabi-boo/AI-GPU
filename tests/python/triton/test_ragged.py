# SPDX-License-Identifier: Apache-2.0
"""Compressed row execution, oracle errors, precision and physical schedules."""

from dataclasses import replace
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, InvalidIR, Tensor, TensorType, reference, rv64
import aigpu_triton as gpu
from aigpu_triton import ragged as r, tuning as t
from aigpu_triton.ragged.result import Assembly
from test_ragged_simx import fixture, OPERATIONS, SHAPE, TOLERANCE


class Workloads(unittest.TestCase):
    def compare(self, call, *, tolerance=TOLERANCE):
        result = r.execute(call, launch=gpu.Reference())
        scheduled = r.simulate(call)
        explanation = r.explain(call.program)
        self.assertEqual(result.target, "reference")
        self.assertEqual(scheduled.target, "scheduled")
        self.assertIsNone(scheduled.peak_tile_cycles)
        self.assertIsNone(result.instructions)
        self.assertEqual(len(explanation["groups"]), len(call.program.layout.signatures))
        self.assertEqual(explanation["launches"], len(result.receipts))
        self.assertGreater(explanation["issued_scalar_slots"], 0)
        self.assertLessEqual(explanation["live_scalar_slots"], explanation["issued_scalar_slots"])
        for a, b in zip(result.receipts, scheduled.receipts, strict=True):
            self.assertEqual((a.specialization, a.graph_sha256), (b.specialization, b.graph_sha256))
            self.assertIsNone(a.rows)
            self.assertTrue(b.rows.stages)
        for value in (result, scheduled):
            check = r.check(call, value, tolerance=tolerance)
            self.assertTrue(check.passed, check.witnesses)
            self.assertEqual(check.result_sha256, value.digest())
            self.assertEqual(check.describe()["witnesses"], [])
            self.assertEqual(set(value.outputs), set(call.program.outputs))
            self.assertEqual(sum(t.type.nbytes for t in value.outputs.values()), call.program.output_bytes)
        return scheduled

    def test_all_kernels_and_compact_order(self):
        shape = r.Shape((1, 17, 3, 0, 8, 0, 5))
        for op, dtype in OPERATIONS:
            with self.subTest(op=op.kind):
                call = fixture(op, dtype, shape, limits=r.Limits(programs=3), penalty=0)
                self.assertEqual(len(call.program.layout.tiles), 3)
                self.compare(call)

    def test_stable_extrema(self):
        p = r.Program(r.Shape([0, 6, 1, 2]), r.Operation("moments"))
        answer = self.compare(p.bind(np.array([1., -9., -9., 7., 7., 2., -3., 2., 2.], dtype="f4")))
        self.assertEqual(answer.row("totals", 0), 0)
        np.testing.assert_array_equal(answer.outputs["imin"].array(), [-1, 1, 0, 0])
        np.testing.assert_array_equal(answer.outputs["imax"].array(), [-1, 3, 0, 0])
        self.assertEqual(answer.row("variances", 2), 0.)
        self.assertEqual(answer.row("minima", 2), -3.)

    def test_lowest_and_highest(self):
        for high in (False, True):
            p = r.Program(r.Shape([3, 1, 0]), r.Operation("ranking", 4, high), "fp16")
            x = np.array([2, -1, 2, 0], "f2")
            answer = self.compare(p.bind(x), tolerance=rv64.Tolerance())
            ids = [0, 2, 1, -1] if high else [1, 0, 2, -1]
            np.testing.assert_array_equal(answer.row("ids", 0), ids)
            np.testing.assert_array_equal(answer.row("ids", 1), [0, -1, -1, -1])
            np.testing.assert_array_equal(answer.row("ids", 2), -1)
            np.testing.assert_array_equal(answer.row("scores", 2), 0)

    def test_dominant_logit(self):
        x = np.array([0., -40., 1., 1.], "f4")
        shape = r.Shape([2, 0, 2])
        policy = rv64.Tolerance(rtol=2.e-6)
        p = r.Program(shape, r.Operation("softmax"))
        result = self.compare(p.bind(x), tolerance=policy)
        self.assertEqual(result.row("probabilities", 0)[0], 1.)
        self.assertGreater(result.row("log_partition", 0), 4.e-18)
        self.assertEqual(result.row("log_partition", 1), 0.)
        self.assertEqual(result.row("probabilities", 1).size, 0)
        p = r.Program(shape, r.Operation("derivative"))
        call = p.bind(x, gradients=np.array([2., 4., 3., 1.], "f4"))
        grad = self.compare(call, tolerance=policy)
        left, right = grad.row("dx", 0)
        self.assertLess(left, -8.e-18)
        self.assertEqual(left, -right)

    def test_all_numeric_prefixes(self):
        for dtype in ("i8", "u8", "i32", "fp16", "bf16", "fp32"):
            p = r.Program(r.Shape((0, 5, 1)), r.Operation("prefix"), dtype)
            data = Tensor.from_array([1, 3, 5, 0, 1, 2], p.inputs["data"])
            seeds = Tensor.from_array([3, 5, 2], p.inputs["seeds"])
            flags = np.array([0, 0, 1, 1, 0, 1], dtype=bool)
            call = p.bind(data, seeds=seeds, resets=flags)
            result = self.compare(call)
            np.testing.assert_array_equal(result.row("inclusive", 1), [6, 9, 5, 0, 1])
            np.testing.assert_array_equal(result.row("exclusive", 1), [5, 6, 0, 0, 0])
            self.assertEqual(result.row("inclusive", 2)[0], 2.)

    def test_exact_cdf_intervals(self):
        p = r.Program(r.Shape([0, 3, 4, 2, 4]), r.Operation("inverse_cdf"), "i32")
        mass = np.array([7, 2, 0, 0, 1, 0, 5, 0, 0, 2**31-5, 0, 4, 0], "i4")
        call = p.bind(mass, tickets=np.array([-1, 7, 1, -1, 2**31-2], "i4"))
        self.assertEqual(call.total_mass, 15+2**31-1)
        result = self.compare(call, tolerance=rv64.Tolerance())
        np.testing.assert_array_equal(result.outputs["selected"].array(), [-1, 1, 3, -1, 2])
        np.testing.assert_array_equal(result.outputs["starts"].array(), [0, 7, 1, 0, 2**31-5])
        np.testing.assert_array_equal(result.outputs["stops"].array(), [0, 9, 6, 0, 2**31-1])
        np.testing.assert_array_equal(result.row("cumulative", 2), [0, 1, 1, 6])

    def test_input_immutability(self):
        p = r.Program(SHAPE, r.Operation("softmax"), "bf16")
        values = np.arange(SHAPE.elements, dtype="<u2")+0x3e80
        tensor = Tensor(p.inputs["data"], values.tobytes())
        call = p.bind(tensor)
        args = call.arguments(0)
        self.assertIs(type(args["peak"]), TensorType)
        raw = np.frombuffer(args["data"].data, "<u2").reshape(p.tile(0).geometry)
        for i, row in enumerate(p.tile(0).rows):
            n = SHAPE.lengths[row]
            np.testing.assert_array_equal(raw[i, :n], values[SHAPE.row(row)])
            np.testing.assert_array_equal(raw[i, n:], 0)
        p = r.Program(SHAPE, r.Operation("softmax"))
        x = np.arange(SHAPE.elements, dtype="f4")
        call = p.bind(x)
        before = call.digest()
        x.fill(np.inf)
        self.assertEqual(before, call.digest())
        with self.assertRaises(TypeError):
            call.inputs["data"] = tensor

    def test_compact_witness(self):
        call = fixture(r.Operation("ranking", 3), "fp16")
        expected = r.execute(call, launch=gpu.Reference())
        altered = expected.outputs["ids"].array().copy()
        altered[3, 1] = -1
        error = replace(expected, outputs={**expected.outputs, "ids": Tensor.from_array(altered)})
        status = r.check(call, error, tolerance=rv64.Tolerance(atol=1000))
        self.assertFalse(status.exact)
        self.assertFalse(status.passed)
        item, = status.witnesses
        self.assertEqual((item.row, item.index, item.actual), (3, 1, -1))
        with self.assertRaises(rv64.Mismatch):
            status.raise_for_error()
        call = fixture(r.Operation("prefix"), "fp32")
        result = r.simulate(call)
        wrong = result.outputs["inclusive"].array().copy()
        wrong[7] += 1.
        failed = replace(result, outputs={**result.outputs, "inclusive": Tensor.from_array(wrong)})
        item, = r.check(call, failed).witnesses
        self.assertEqual((item.row, item.index), SHAPE.locate(7))
        self.assertEqual((item.tile, item.program), call.program.layout.placement[item.row])


class Rejections(unittest.TestCase):
    def test_controls(self):
        for settings in (dict(kind="invalid"), dict(kind="ranking"), dict(kind="ranking", k=0),
                         dict(kind="ranking", k=1, largest=0), dict(kind="prefix", reverse=0),
                         dict(kind="moments", reverse=True), dict(kind="softmax", k=3)):
            with self.assertRaises(InvalidIR):
                r.Operation(**settings)
        for op, dtype in (("moments", "i32"), ("inverse_cdf", "fp16"), ("prefix", "bool")):
            with self.assertRaises(InvalidIR):
                r.Program(SHAPE, r.Operation(op), dtype)
        with self.assertRaises(gpu.ResourceError):
            r.Program(SHAPE, r.Operation("ranking", 12), limits=r.Limits(widths=(4, 8)))

    def test_tickets(self):
        p = r.Program(r.Shape((1, 2)), r.Operation("inverse_cdf"), "i32")
        for x, draw in (([1, -1, 4], [0, 1]), ([0, 1, 1], [-1, 2]), ([0, 1, 1], [0, 1]),
                        ([1, 0, 0], [-1, -1]), ([0, 2**31-1, 1], [-1, 0])):
            with self.assertRaises(gpu.LanguageError):
                p.bind(np.asarray(x, "i4"), tickets=np.asarray(draw, "i4"))

    def test_nonfinite_and_contract(self):
        p = r.Program(SHAPE, r.Operation("softmax"))
        x = np.ones(SHAPE.elements, dtype="f4")
        for bad in (x[:-1], x[::-1], x.astype("f8"), [1.], x*x.size*np.inf):
            with self.assertRaises(InvalidIR):
                p.bind(bad)
        with self.assertRaises(gpu.LanguageError):
            p.bind(x, extra=x)
        p = r.Program(SHAPE, r.Operation("softmax"), "bf16")
        for word in (0x7fff, 0xff80):
            invalid = Tensor(p.inputs["data"], word.to_bytes(2, "little")*x.size)
            with self.assertRaisesRegex(InvalidIR, "nonfinite"):
                p.bind(invalid)

    def test_bytes_and_limits(self):
        base = r.Program(SHAPE, r.Operation("ranking", 4))
        row = base.signature.staging.bytes_per_program(8)
        for key, value in (("input_bytes", base.input_bytes), ("result_bytes", base.output_bytes),
                           ("staging_bytes", row)):
            with self.assertRaises(gpu.ResourceError):
                r.Program(SHAPE, base.operation, limits=r.Limits(**{key: value-1}))
            p = r.Program(SHAPE, base.operation, limits=r.Limits(**{key: value}))
            if key == "staging_bytes":
                self.assertEqual(p.peak_staging_bytes, value)
                self.assertEqual(len(p.layout.tiles), SHAPE.rows)
        call = base.bind(np.ones(SHAPE.elements, "f4"))
        with self.assertRaises(InvalidIR):
            r.execute(call, launch=gpu.Reference(limits=reference.Limits(max_elements=8)))

    def test_reserved_execution(self):
        call = fixture(*OPERATIONS[0])
        search = r.Search(t.Space([call.program.config()]))
        for backend in (gpu.Reference(writeback=True), None):
            with self.assertRaises(InvalidIR):
                r.execute(call, launch=backend)
        with self.assertRaises(InvalidIR):
            r.execute(call, launch=gpu.Reference(), search=search)
        with self.assertRaises(InvalidIR):
            r.simulate(call, config=t.Config())
        with self.assertRaises(InvalidIR):
            r.lower(call.program, 0, config=t.Config({"WIDTH": 8}))
        with self.assertRaises(InvalidIR):
            r.check(call, r.simulate(fixture(*OPERATIONS[0], step=3)))

    def test_fail_closed_publication(self):
        call = fixture(*OPERATIONS[-1])
        actual = r.execute(call, launch=gpu.Reference())
        builder = Assembly(call)
        with self.assertRaisesRegex(InvalidIR, "incomplete"):
            builder.finish("reference")
        reported = call.bind(0).run(gpu.Reference())
        payload = dict(reported.outputs)
        starts = payload["starts"].array().copy()
        starts[-1] += 1
        payload["starts"] = Tensor.from_array(starts)
        with self.assertRaisesRegex(InvalidIR, "ticket"):
            builder.add(payload, actual.receipts[0])
        builder.add(reported.outputs, actual.receipts[0])
        with self.assertRaisesRegex(InvalidIR, "twice"):
            builder.add(reported.outputs, actual.receipts[0])
        self.assertEqual(builder.finish("reference").digest(), actual.digest())

    def test_i32_overflow_and_nonfinite_value(self):
        p = r.Program(r.Shape([2]), r.Operation("prefix"), "i32")
        call = p.bind(np.array([2**31-1, 1], "i4"), seeds=np.zeros(1, "i4"), resets=np.zeros(2, bool))
        for method in (r.oracle, r.simulate):
            with self.assertRaises(ArithmeticFault):
                method(call)
        p = r.Program(r.Shape([2]), r.Operation("moments"))
        call = p.bind(np.array([2.**100, 1], "f4"))
        for method in (r.oracle, r.simulate):
            with self.assertRaisesRegex(InvalidIR, "nonfinite"):
                method(call)
