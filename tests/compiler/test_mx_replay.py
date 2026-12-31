# SPDX-License-Identifier: Apache-2.0
"""Independent scaled TFR arithmetic and exact scheduled graph replay."""

from fractions import Fraction
import json
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, InvalidIR, Tensor, mx, rv64
from aigpu_cc.reference import Limits, evaluate
from aigpu_cc.rv64x.matrix import Role
from aigpu_cc.simt.replay import ReplayLimits
from test_mx import FORMATS, compiled, direct, example, inventory, policy


def sensitive():
    """The TFR products discard alignment bits and differ from the scalar dot by one ULP."""
    cases = (
        ("mxfp8", (208, 130, 19, 49, 164, 11, 189, 63), (244, 185, 215, 89, 211, 166, 144, 207)),
        ("mxbf8", (206, 129, 19, 48, 164, 11, 187, 62), (241, 184, 213, 87, 209, 165, 144, 205)),
    )
    b = Builder("differences")
    inputs = {}
    outputs = []
    for name, a, w in cases:
        operands = []
        for key, raw in zip(("x", "sa", "w", "sb"), (a, (127,), w, (127,)), strict=True):
            value = Tensor.from_array([raw], dtype="u8")
            label = name+"_"+key
            inputs[label] = value
            operands.append(b.input(label, value.type))
        outputs.append(b.op("dot_scaled", *operands, length=8, transpose_b=True,
                            lhs_format=name, rhs_format=name, name=name))
    return b.finish(*outputs), inputs


def chained():
    """Force a later contraction to consume quantized, replayed output through aliases."""
    b = Builder("cascade")
    x = b.input("x", (2, 17), "fp32")
    w = b.input("w", (17, 3), "fp32")
    v = b.input("v", (3, 5), "fp16")
    inputs = {}
    rng = np.random.default_rng(9)
    for name in (x, w, v):
        spec = b.type(name)
        inputs[name] = Tensor.from_array(rng.standard_normal(spec.shape), spec)

    def packed(value, axis, kind):
        scale = b.op("block_scale", value, format=kind, axis=axis)
        data = b.op("block_quantize", value, scale, format=kind, axis=axis)
        return data, scale

    def product(a, b_value, k, kind, label):
        lhs, rhs = packed(a, -1, kind), packed(b_value, -2, kind)
        return b.op("dot_scaled", *lhs, *rhs, lhs_format=kind, rhs_format=kind, length=k, name=label)

    first = product(x, w, 17, "mxfp4", "first")
    other = b.op("reshape", first, shape=(1, 2, 3), name="alias")
    last = product(other, v, 3, "mxfp8", "last")
    additional = b.op("relu", last, name="positive")
    return b.finish(other, last, additional), inputs


def corrupt(source, name, code, *, offset=0):
    old = source[name]
    data = bytearray(old.data)
    data[offset] = code
    return {**source, name: Tensor(old.type, bytes(data))}


class Arithmetic(unittest.TestCase):
    def test_identity_and_cancellation(self):
        for kind, one in zip(FORMATS, (0x38, 0x3c, 2, 2), strict=True):
            op = mx.Instruction(kind)
            neutral = op.format.scale.neutral
            width = op.format.bits
            word = sum(one << offset for offset in range(0, 32, width))
            negative = sum((one | (1 << (width-1))) << offset for offset in range(0, 32, width))
            for factor in (0, 1):
                result = mx.fedp(op, (word, word), (word, word), neutral, neutral, factor*0x3f800000)
                self.assertEqual(result.rounding.value, 2*op.scalar_slots+factor)
                self.assertFalse(result.rounding.sticky)
                result = mx.fedp(op, (word, negative), (word, word), neutral, neutral, factor*0x3f800000)
                self.assertEqual(result.rounding.value, float(factor))

    def test_rounding_domains(self):
        op = mx.Instruction("mxfp8")
        one = 0x38
        result = mx.fedp(op, (one, 0), (one, 0), 0, 127)
        self.assertEqual(result.rounding.word, 0)
        self.assertTrue(result.rounding.total)
        negative = mx.fedp(op, (one+128, 0), (one, 0), 0, 127)
        self.assertEqual(negative.rounding.word, 1 << 31)
        with self.assertRaisesRegex(ArithmeticFault, "partial sum"):
            mx.fedp(op, (one, 0), (one, 0), 191, 191)
        with self.assertRaisesRegex(ArithmeticFault, "accumulator"):
            mx.fedp(op, (0, 0), (0, 0), 127, 127, 0x7f800000)
        for code in (127, 255):
            with self.assertRaisesRegex(ArithmeticFault, "reserved element"):
                mx.fedp(op, (code, 0), (one, 0), 127, 127)
        with self.assertRaisesRegex(ArithmeticFault, "scaled element"):
            mx.fedp(op, (0x7e, 0), (one, 0), 254, 127)
        with self.assertRaisesRegex(ArithmeticFault, "scale byte"):
            mx.fedp(op, (one, 0), (one, 0), 127, 255)
        with self.assertRaises(InvalidIR):
            mx.fedp(op, (one,), (0, 0), 0, 0)
        with self.assertRaises(InvalidIR):
            mx.fedp(op, (-1, 0), (0, 0), 1, 1)

    def test_zero_and_tiny_nvfp4(self):
        op = mx.Instruction("nvfp4")
        for code in range(1, 8):
            with self.assertRaisesRegex(ArithmeticFault, "subnormal"):
                mx.fedp(op, (0, 0), (0, 0), code, 56)
        result = mx.fedp(op, (0x1234, 0), (0x7777, 0), 56, 0, 0x3f800000)
        self.assertEqual(result.rounding.word, 0x3f800000)
        graph, inputs = example("nvfp4", m=1, k=17)
        inputs = corrupt(inputs, "out_sa", 0)
        program = compiled(graph)
        capture = mx.capture(program, inputs, tile=0, step=0, warp=0)
        self.assertEqual(capture.operands.left.metadata[0], 56)
        dot = mx.inspect_dot(program, inputs, (0, 0))
        self.assertEqual(dot.boundaries[0].a.words, (0, 0))
        self.assertEqual(dot.result, evaluate(graph, inputs)["out"].array()[0, 0])

    def test_hardware_difference(self):
        graph, inputs = sensitive()
        expected = evaluate(graph, inputs)
        plan = rv64.lower(graph, direct())
        replay = rv64.replay_mx(plan, inputs)
        with self.assertRaises(rv64.Mismatch):
            rv64.compare_mx(plan, replay, expected)
        self.assertTrue(all(entry.exact for entry in rv64.compare_mx(plan, replay, replay.outputs)))
        for stage, value in zip(plan.stages, (1533.5308837890625, 245744.546875), strict=True):
            name = stage.operation.name
            operands = rv64.mx_operands(plan, inputs, stage)
            point = mx.inspect_dot(stage.mx, operands.outputs, (0, 0))
            self.assertEqual(point.result, value)
            self.assertEqual(point.scalar_fp32, float(expected[name].array()[0, 0]))
            self.assertEqual(point.result, float(replay.outputs[name].array()[0, 0]))
            self.assertNotEqual(point.result, point.scalar_fp32)
            self.assertEqual(point.error.total, Fraction(value)-point.exact_sum)
            self.assertNotEqual(point.error.alignment, 0)
            self.assertTrue(point.boundaries[0].reduction.rounding.sticky)
            self.assertEqual(len(point.boundaries), 4)
            report = json.loads(json.dumps(point.describe(detailed=True)))
            self.assertEqual(len(report["boundaries"]), 4)
            self.assertEqual(int(report["tfr_word"], 16), point.boundaries[-1].word)
            self.assertEqual(len(report["boundaries"][1]["a"]["values"]), 0)

    def test_full_error_components(self):
        graph, inputs = example("mxbf8", m=1, n=1, k=73)
        a, b = "out_a", "out_b"
        # Extreme exponent gaps in the first product pair.
        for key in (a, b):
            inputs = corrupt(inputs, key, 123)
            inputs = corrupt(inputs, key, 1, offset=1)
        data = mx.inspect_dot(compiled(graph, direct()), inputs, (0, 0))
        self.assertNotEqual(data.error.lanes, 0)
        self.assertEqual(sum((p.error.total for p in data.boundaries), Fraction()), data.error.total)
        self.assertEqual(data.error.total, Fraction(data.result) - data.exact_sum)
        self.assertEqual(data.scalar_fp32, float(evaluate(graph, inputs)["out"].array()[0, 0]))
        self.assertGreaterEqual(data.condition, 1)

    def test_underflow_and_scalar_overflow(self):
        graph, inputs = example("mxfp8", 1, 1, 2)
        program = compiled(graph, direct())
        for i in ("a", "b"):
            inputs["out_"+i] = Tensor(inputs["out_"+i].type, b"\x38\x38")
            inputs = corrupt(inputs, "out_s"+i, 191)
        inputs = corrupt(inputs, "out_b", 0xb8, offset=1)
        dot = mx.inspect_dot(program, inputs, (0, 0))
        self.assertEqual(dot.result, 0)
        self.assertIsNone(dot.scalar_fp32)
        self.assertEqual(dot.scalar_overflow_at, 0)
        self.assertIsNone(dot.condition)
        with self.assertRaises(ArithmeticFault):
            evaluate(graph, inputs)
        inputs = corrupt(inputs, "out_sa", 0)
        inputs = corrupt(inputs, "out_sb", 127)
        inputs = corrupt(inputs, "out_b", 0, offset=1)
        dot = mx.inspect_dot(program, inputs, (0, 0))
        self.assertTrue(dot.boundaries[0].flushed)
        self.assertEqual(dot.result, 0)
        self.assertEqual(dot.exact_sum, Fraction(1, 1 << 127))
        self.assertEqual(dot.scalar_fp32, 2**-127)


class Replay(unittest.TestCase):
    def test_primitive_formats(self):
        for mode, kind in zip(("left", "right", "both", "both"), FORMATS, strict=True):
            graph, inputs = example(kind, k=99)
            program = compiled(graph, policy(mode))
            expected = evaluate(graph, inputs)
            actual = mx.replay(program, inputs)
            self.assertEqual(actual.output, expected["out"])
            self.assertEqual(actual.receipt.matrices, program.grid.issued)
            last = program.grid.depth.count-1
            snap = mx.capture(program, inputs, tile=0, warp=0, step=last)
            point = (2, 4)
            owner = program.grid.owner(point)
            word = snap.result.get(owner.lane, owner.physical)
            self.assertEqual(actual.output.data[owner.output_byte:owner.output_byte+4], word.to_bytes(4, "little"))
            steps = snap.operands.inspect(*point)
            self.assertEqual(steps[-1].word, word)
            self.assertEqual(len(steps), 4)
            for left, right in zip(steps, steps[1:]):
                self.assertEqual(left.word, right.prior)
            self.assertEqual(steps[0].describe()["lane"], owner.lane)
            self.assertEqual(len(snap.describe(3)["result"]), 1)

    def test_multiple_dynamic_producers(self):
        graph, inputs = chained()
        expected = evaluate(graph, inputs)
        plan = rv64.lower(graph, direct())
        physical = rv64.replay_mx(plan, inputs)
        self.assertEqual(physical.outputs, expected)
        self.assertEqual(tuple(item.name for item in physical.matrices), ("first", "last"))
        self.assertEqual(physical.stored, 16)
        self.assertEqual(physical.issued, 2)
        last = next(stage for stage in plan.stages if stage.operation.name == "last")
        prior = rv64.mx_operands(plan, inputs, last)
        self.assertEqual(prior.issued, 1)
        self.assertEqual(set(prior.outputs), set(last.operation.inputs))
        self.assertEqual(mx.replay(last.mx, prior.outputs).output, expected["last"])
        with self.assertRaises(InvalidIR):
            prior.reserve(ReplayLimits(max_matrix=1), instructions=1, outputs=0)
        with self.assertRaises(InvalidIR):
            rv64.compare_mx(rv64.lower(graph, policy()), physical, expected)
        with self.assertRaises(InvalidIR):
            rv64.compare_mx(plan, prior, expected)

    def test_aggregate_admission(self):
        graph, inputs = inventory()
        plan = rv64.lower(graph, policy())
        total = sum(s.mx.cost.issued for s in plan.stages)
        length = sum(s.mx.cost.outputs for s in plan.stages)
        with patch("aigpu_cc.rv64.mx_verify.replay", side_effect=AssertionError("started unexpectedly")):
            with self.assertRaises(InvalidIR):
                rv64.replay_mx(plan, inputs, replay_limits=ReplayLimits(max_outputs=length-1))
            with self.assertRaises(InvalidIR):
                rv64.replay_mx(plan, inputs, replay_limits=ReplayLimits(max_matrix=total-1))
            with self.assertRaises(InvalidIR):
                rv64.replay_mx(plan, inputs, limits=Limits(max_work=20))
        stage = plan.stages[0]
        names = {key: inputs[key] for key in stage.operation.inputs}
        with self.assertRaises(InvalidIR):
            mx.inspect_dot(stage.mx, names, (0, 0, 0, 0), limit=1)
        with self.assertRaises(InvalidIR):
            mx.capture(stage.mx, names, tile=0, warp=1, step=0, limits=ReplayLimits(max_matrix=1))
        with self.assertRaises(InvalidIR):
            mx.replay(stage.mx, inputs)
        with self.assertRaises(InvalidIR):
            rv64.replay_mx(rv64.lower(graph), inputs)
        with self.assertRaises(InvalidIR):
            mx.InputBank(mx.Registers.clear(), bytes(32), 0)
        with self.assertRaises(InvalidIR):
            mx.Registers(Role.A, (0,)*63)

    def test_corrupt_inputs(self):
        graph, inputs = example("nvfp4", m=1, k=35)
        for mode in (direct(), policy()):
            program = compiled(graph, mode)
            for data in (corrupt(inputs, "out_a", 0x10, offset=-1), corrupt(inputs, "out_sa", 7),
                         corrupt(inputs, "out_sb", 127)):
                with self.assertRaises(ArithmeticFault):
                    mx.replay(program, data)
        with self.assertRaises(InvalidIR):
            mx.replay(program, {**inputs, "out_a": inputs["out_b"]})
