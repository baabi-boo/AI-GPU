# SPDX-License-Identifier: Apache-2.0
"""Differential TFR reductions, lane traces and whole-expression replay."""

from dataclasses import replace
from fractions import Fraction
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, rv64, simt, wgmma as wg
from aigpu_cc.ir import ArithmeticFault
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.reference import evaluate
from aigpu_cc.rv64x import MatrixType, Role, dot
from aigpu_cc.tile.trace import Addresses, Direction, Range
from test_mx import add_product
from test_tile import overflow
from test_wgmma import example, policy, program
from test_wmma import suite


def mixed():
    b = Builder("dense_and_scaled")
    args = {}
    scaled = add_product(b, args, "first", "mxfp4", 3, 7, 19, transpose_b=True)
    t = Tensor.from_array(np.arange(-7, 7).reshape(7, 2), dtype="fp16")
    args["b"] = t
    left = b.op("cast", scaled, dtype="fp16", name="narrow")
    dense = b.op("matmul", left, b.input("b", t.type), name="second")
    return b.finish(dense), args


def rounding():
    return example(1, 1, 17, seed=10, smooth=True)


class DenseDots(unittest.TestCase):
    def test_both_integer_modes(self):
        left = 0xff807f01, 0x04030201
        right = 0x01010101, 0x01010101
        for kind, expected in ((MatrixType.I8, (-1, -128)), (MatrixType.U8, (255, 128))):
            last, second = expected
            result = dot(kind, left, right, 0xffffffff)
            self.assertEqual(result.products, (1, 127, second, last, 1, 2, 3, 4))
            self.assertEqual(result.word, sum(result.products)-1)
        with self.assertRaises(ArithmeticFault):
            dot(MatrixType.I8, (255, 0), right, 0x80000000)
        with self.assertRaises(ArithmeticFault):
            dot(MatrixType.U8, left, right, 0x7fffffff)

    def test_specials(self):
        for kind, one, inf in ((MatrixType.FP16, 0x3c00, 0x7c00), (MatrixType.BF16, 0x3f80, 0x7f80)):
            for a, b, c, expected in (
                (inf, 0, 0, 0x7fc00000), (inf+1, one, 0, 0x7fc00000),
                (inf, one, 0, 0x7f800000), (inf, one|0x8000, 0, 0xff800000),
                (inf, one, 0xff800000, 0x7fc00000), (one, one, 0x7fffffff, 0x7fc00000),
                (one, one, 0x3f800000, 0x40000000),
            ):
                result = dot(kind, (a, 0), (b, 0), c)
                self.assertEqual(result.word, expected)
                self.assertEqual(result.reduction is not None, expected == 0x40000000)
                encode_json(result.describe())
        for args in (((-1, 0), (0, 0)), ([0, 0], (0, 0)), ((0, 0), (0,)), ((True, 0), (1, 0))):
            with self.assertRaises(InvalidIR):
                dot(MatrixType.FP16, *args)

    def test_exact_terms(self):
        graph, args = rounding()
        p = program(graph)
        result = wg.inspect_dot(p, args, {"m": 0, "n": 0})
        summary = result.describe(detailed=True)
        self.assertEqual(summary["first_divergence"], 0)
        self.assertEqual(summary["live_terms"], 17)
        self.assertEqual(result.last.exact_sum, Fraction(42601687, 1 << 27))
        self.assertEqual(result.last.error, Fraction(5, 1 << 27))
        self.assertEqual(result.last.scalar_error, Fraction(-3, 1 << 27))
        self.assertEqual(result.last.issued.word, 0x3ea28337)
        self.assertEqual(sum(item.incremental_error for item in result.reductions), result.last.error)
        self.assertEqual([item.live for item in result.reductions], [4, 4, 4, 4, 1, 0])
        self.assertEqual(result.result, wg.replay(p, args).output.array().item())
        with self.assertRaises(InvalidIR):
            wg.inspect_dot(p, args, {"m": 0, "n": 0}, limit=16)

    def test_nonfinite_accumulator(self):
        graph, args = example(1, 1, 1)
        args["a"] = Tensor(args["a"].type, b"\x00\x7c")
        args["b"] = Tensor.splat(args["b"].type, 0)
        p = program(graph)
        result = wg.inspect_dot(p, args, {"m": 0, "n": 0})
        self.assertTrue(np.isnan(result.result))
        self.assertIsNone(result.condition)
        self.assertIsNone(result.last.error)
        encode_json(result.describe(detailed=True))

    def test_overflow(self):
        graph, inputs = overflow()
        for n in (8, 16):
            p = program(graph, policy(n, "register"))
            with self.assertRaises(ArithmeticFault):
                wg.replay(p, inputs)
            with self.assertRaises(ArithmeticFault):
                wg.inspect_dot(p, inputs, {"m": 4, "n": 2})


class Locality(unittest.TestCase):
    def test_route_and_inversion(self):
        g = example(21, 17, 71, kind="u8", batch=2)[0]
        for left in ("register", "linear", "block"):
            p = program(g, policy(8, left, "linear", 1, 3))
            point = {**p.product.batch_point(1), "m": 11, "n": 16}
            path = wg.explain(p, point)
            self.assertEqual(path.owner.warp, 1)
            self.assertEqual(len(path.terms), 71)
            self.assertEqual(path.terms[7:37], wg.explain(p, point, start=7, count=30).terms)
            for k, term in enumerate(path.terms):
                self.assertEqual(term.describe()["left_byte"], 11*71+k)
                self.assertEqual(term.describe()["right_byte"], (17+16)*71+k)
                for word in (term.left, term.right):
                    if word.local_byte is None:
                        self.assertEqual(word.role, Role.A)
                        self.assertEqual(word.producer.warp, 1)
                        self.assertIsNotNone(word.producer.register)
                        continue
                    local = wg.local(p, word.local_byte+term.element)
                    self.assertEqual(local.element, term.element)
                    self.assertEqual(local.producer, word.producer)
                    self.assertEqual(local.step(term.step//3), term.step)
                    self.assertIn(word.local_byte, word.refill.bytes)
            with self.assertRaises(InvalidIR):
                wg.explain(p, point, limit=70)

    def test_unvisited_slots(self):
        p = program(example(k=3)[0], policy(slots=4))
        empty = wg.local(p, p.storage.local_bytes-1)
        self.assertEqual(empty.slot, 3)
        self.assertEqual(empty.uses, 0)
        self.assertIsNone(empty.describe()["last_step"])
        self.assertEqual(empty.element, 1)
        self.assertEqual(empty.byte_in_element, 1)
        with self.assertRaises(InvalidIR):
            empty.step(0)
        with self.assertRaises(InvalidIR):
            wg.local(p, p.storage.local_bytes)

    def test_compressed_vs_expanded(self):
        for n, a, b in ((8, "linear", "block"), (16, "register", "linear"), (32, "block", "linear")):
            p = program(example(17, 17, 18, batch=2, bias=True)[0], policy(n, a, b, 2, 4))
            balance = wg.balance(p)
            trace = tuple(wg.requests(p))
            self.assertEqual(len(trace), wg.counts(p).global_groups+p.cost.copy_groups)
            for item in balance.warps:
                groups = [request for request in trace if request.warp == item.warp]
                self.assertEqual(len(groups), item.global_groups+item.pack_groups)
                self.assertEqual(item.pack_groups, sum(q.direction == Direction.FILL for q in groups))
            full = wg.analyze(p)
            self.assertTrue(full.complete)
            self.assertEqual(full.descriptor_words, p.cost.descriptor_words)
            partial = wg.analyze(p, local=False, scope=Range(1, 1))
            self.assertFalse(partial.complete)
            self.assertFalse(partial.lanes.local)
            self.assertEqual(partial.descriptor_words*p.grid.tiles, full.descriptor_words)
            self.assertEqual(partial.refills.independent_reads*p.grid.tiles,
                             full.refills.independent_reads)
            with self.assertRaises(InvalidIR):
                wg.requests(p, scope=Range(limit=1))
            addresses = Addresses.dense(p)
            with self.assertRaises(InvalidIR):
                wg.requests(p, bases=replace(addresses, a=1))


class Scheduled(unittest.TestCase):
    def test_matrix_inventory(self):
        graph, inputs = suite()
        reference = evaluate(graph, inputs)
        for options in (policy(8, "block", "linear", 0, 1), policy(16, "register", "block", 2, 4)):
            plan = rv64.lower(graph, options)
            expected = sum(s.wgmma.grid.issues for s in plan.stages)
            limits = wg.ReplayLimits(expected)
            replay = rv64.replay_tfr(plan, inputs, replay_limits=limits)
            self.assertEqual(replay.outputs, reference)
            self.assertEqual(replay.issued, expected)
            self.assertEqual(replay.stored, sum(t.type.numel for t in reference.values()))
            self.assertTrue(all(x.exact for x in rv64.compare_tfr(plan, replay, reference)))
            self.assertTrue(all(x.group for x in replay.matrices))
            for stage in plan.stages:
                p = stage.wgmma
                i = p.grid.depth.count-1
                args = {name: inputs[name] for name in stage.operation.inputs}
                image = wg.capture(p, args, step=i)
                self.assertEqual(image.inputs.execute(image.prior), image.result)
                name = stage.operation.name
                value = wg.inspect_dot(p, args, {"m": 0, "n": 0, **p.product.batch_point(0)})
                self.assertEqual(value.last.issued.word, image.result.word(0, 0))
                self.assertEqual(value.result, reference[name].array().flat[0])
            with self.assertRaises(InvalidIR):
                rv64.replay_tfr(plan, inputs, replay_limits=wg.ReplayLimits(expected-1))
            with self.assertRaises(InvalidIR):
                rv64.replay_mx(plan, inputs)

    def test_mixed_slice(self):
        graph, inputs = mixed()
        options = replace(policy(), mx=simt.WarpPolicy(producers=1, staging="both"))
        plan = rv64.lower(graph, options)
        stage = next(s for s in plan.stages if s.wgmma)
        replay = rv64.replay_tfr(plan, inputs)
        self.assertEqual(replay, rv64.replay_mx(plan, inputs))
        self.assertEqual([s.group for s in replay.matrices], [False, True])
        self.assertEqual(replay.ordinary_nodes, 1)
        upstream = rv64.tfr_operands(plan, inputs, stage)
        self.assertEqual(upstream.issued, replay.matrices[0].issued)
        self.assertEqual(wg.replay(stage.wgmma, upstream.outputs).output, replay.outputs["second"])
        with self.assertRaises(InvalidIR):
            rv64.compare_tfr(plan, upstream, replay.outputs)
        with self.assertRaises(InvalidIR):
            upstream.reserve(wg.ReplayLimits(replay.issued-1), instructions=stage.wgmma.grid.issues,
                             outputs=0)
        with self.assertRaises(InvalidIR):
            rv64.compare_tfr(plan, replace(replay, plan_sha256="bad"), replay.outputs)
        damaged = Tensor.splat(replay.outputs["second"].type, 1)
        with self.assertRaises(rv64.Mismatch):
            rv64.compare_tfr(plan, replay, {"second": damaged})

    def test_capture_bounds(self):
        graph, args = example()
        p = program(graph, policy(left="register"))
        image = wg.capture(p, args, warp=1)
        updates = []
        image.inputs.execute(image.prior, lambda op, lane, value: updates.append((op, lane, value)))
        self.assertEqual(len(updates), 2*p.grid.width*8)
        self.assertEqual(image.prior, wg.Registers.clear(p.instruction))
        self.assertEqual(image.inputs.registers.first, 24)
        with self.assertRaises(InvalidIR):
            replace(image.inputs, registers=None)
        with self.assertRaises(InvalidIR):
            replace(image.inputs, payloads=())
        with self.assertRaises(InvalidIR):
            image.inputs.execute(wg.Registers(0, ((0,)*8,)))
        with self.assertRaises(InvalidIR):
            wg.replay(p, args, limits=wg.ReplayLimits(max_outputs=1))
        with self.assertRaises(InvalidIR):
            wg.capture(p, args, warp=1, limits=wg.ReplayLimits(max_matrix=1))
        with self.assertRaises(InvalidIR):
            wg.capture(p, {**args, "unknown": args["b"]})


if __name__ == "__main__":
    unittest.main()
