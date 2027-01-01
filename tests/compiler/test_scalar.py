# SPDX-License-Identifier: Apache-2.0
"""Scalar-map semantics, partitioning, physical words, replay, memory and gradients."""

from dataclasses import replace
import random
import struct
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, autodiff as ad, reference, rv64, scalar
from aigpu_cc.ir import TensorType, dumps, loads
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.passes import CapacityError, optimize
from aigpu_cc.regalloc import Block
from aigpu_cc.tile.trace import Direction, Range
from test_regalloc import dag
from test_scalar_simx import expression, wide


def program(rows=43, **changes):
    graph, args = expression(rows, explicit=True)
    policy = scalar.Policy(**{"registers": 2, "algorithm": "linear", "order": "source", **changes})
    plan = rv64.lower(graph, rv64.Options(maps=policy))
    kernel = plan.stages[0].maps
    return kernel, tuple(args[n] for n in kernel.operation.inputs)


def sample(formula, *shapes):
    b = Builder()
    names = [b.input(f"x{i}", s) for i, s in enumerate(shapes)]
    return b.finish(formula.append(b, *names))


class Formula(unittest.TestCase):
    def test_signature(self):
        for code in ([], [()], [("tanh", 0)], [("add", 0)], [("neg", 0, 0)], [("abs", 2)],
                     [("neg", False)], [("div", -1, 0)], [("neg", 0), ("abs", 0)],
                     [("abs", i) for i in range(33)]):
            with self.assertRaises(InvalidIR):
                scalar.Formula.build(1, code)
        with self.assertRaisesRegex(InvalidIR, "unused"):
            scalar.Formula.build(2, [("abs", 0)])
        unary = scalar.Formula.build(1, [("abs", i) for i in range(32)])
        graph = sample(unary, ())
        self.assertEqual(scalar.Formula.from_node(loads(dumps(graph)).nodes[0]), unary)
        self.assertEqual(len(scalar.select(unary).opcodes), 1)
        self.assertEqual(len(scalar.select(unary, peephole=False).opcodes), 32)
        with self.assertRaises(InvalidIR):
            sample(unary, (), ())
        with self.assertRaises(InvalidIR):
            sample(unary, TensorType((2,), "fp16"))
        with self.assertRaises(InvalidIR):
            sample(scalar.Formula.build(2, [("add", 0, 1)]), (2,), (3,))

    def test_bad_attrs(self):
        b = Builder()
        x = b.input("x", ())
        for attrs in ({}, {"s00": (8, 0)}, {"s00": ()}, {"s01": (0, 0)},
                      {"s00": (1, 0), "next": (1, 1)}, {"s00": "abc"}):
            with self.assertRaises(InvalidIR):
                b.op("scalar_map", x, **attrs)
        node = b.finish(b.op("sqrt", x)).nodes[0]
        with self.assertRaises(InvalidIR):
            scalar.Formula.from_node(node)

    def test_fused_equivalence(self):
        separated, values = expression()
        explicit, _ = expression(explicit=True)
        optimized = scalar.optimize(optimize(separated), scalar.Policy())
        self.assertEqual(optimized.graph, explicit)
        self.assertEqual(optimized.changes[-1].transform, "fuse_scalar_maps")
        self.assertEqual(len(optimized.changes[-1].removed), 10)
        self.assertIs(scalar.fuse(explicit), explicit)
        self.assertIs(scalar.fuse(separated, scalar.Policy(fusion=False)), separated)
        self.assertEqual(reference.evaluate(explicit, values), reference.evaluate(separated, values))
        with self.assertRaisesRegex(InvalidIR, "work"):
            reference.evaluate(explicit, values, limits=reference.Limits(max_work=2364))
        with self.assertRaisesRegex(InvalidIR, "element"):
            reference.evaluate(explicit, values, limits=reference.Limits(max_elements=214))

    def test_barriers(self):
        b = Builder()
        x = b.input("x", (7, 3))
        y = b.input("y", (3,))
        first = b.op("abs", y)
        # Do not duplicate a smaller-domain value into seven rows.
        branch = b.op("add", x, first)
        public = b.op("neg", branch)
        other = b.op("square", branch)
        result = b.op("sqrt", other)
        final = b.op("sub", public, result)
        graph = b.finish(final, public)
        merged = scalar.fuse(graph)
        self.assertIn(first, merged.values)
        self.assertIn(public, merged.values)
        self.assertIn(branch, merged.values)
        self.assertEqual(merged.values[final].kind, "scalar_map")
        self.assertEqual(merged.outputs, graph.outputs)
        args = {n.name: Tensor.splat(n.type, .5) for n in graph.inputs}
        self.assertEqual(reference.evaluate(graph, args), reference.evaluate(merged, args))

    def test_capacity(self):
        graph, args = expression()
        for n in (1, 2, 3, 4):
            reduced = scalar.fuse(graph, scalar.Policy(max_ops=3, min_ops=1, max_inputs=n))
            for node in reduced.nodes:
                if node.kind == "scalar_map":
                    self.assertLessEqual(len(node.inputs), n)
                    self.assertLessEqual(len(node.attrs), 3)
            self.assertEqual(reference.evaluate(reduced, args), reference.evaluate(graph, args))
        g, _ = expression(explicit=True)
        for policy in (scalar.Policy(max_ops=10), scalar.Policy(max_inputs=3)):
            with self.assertRaises(CapacityError):
                rv64.lower(g, rv64.Options(maps=policy))
        with self.assertRaisesRegex(InvalidIR, "fusible"):
            rv64.lower(graph, rv64.Options(maps=scalar.Policy(fusion=False)))

    def test_adjoint(self):
        raw, values = expression()
        g, _ = expression(explicit=True)
        cotangent = Tensor.splat(g.types["result"], .375)
        for targets in (("x",), ("y", "v"), ("x", "y", "u", "v")):
            before = ad.vjp(raw, targets)
            after = ad.vjp(g, targets)
            self.assertEqual(before.run(values, {"result": cotangent}),
                             after.run(values, {"result": cotangent}))
        with self.assertRaisesRegex(InvalidIR, "generated node"):
            ad.vjp(g, "x", policy=ad.Policy(max_nodes=3))

    def test_repeated_operands(self):
        b = Builder()
        x = b.input("x", (3,))
        f = scalar.Formula.build(2, [("mul", 0, 1), ("abs", 1), ("add", 2, 3)])
        g = b.finish(f.append(b, x, x))
        path = ad.vjp(g, "x")
        result = path.run({"x": Tensor.from_array([-2, 0, 3], dtype="fp32")},
                          {g.outputs[0]: Tensor.splat(g.types[g.outputs[0]], 1)})
        np.testing.assert_array_equal(result.gradients["x"].array(), [-5, 0, 7])


class Physical(unittest.TestCase):
    def test_repeated_operand_payload(self):
        b = Builder()
        x = b.input("x", (3,))
        result = scalar.Formula.build(2, [("sub", 0, 1)]).append(b, x, x)
        program = rv64.lower(b.finish(result)).stages[0].maps
        first, other, equal = (Tensor.splat(program.operands[0], v) for v in (2., 1., 2.))
        self.assertIsNot(first, equal)
        expected = Tensor.splat(first.type, 0.)
        for evaluate in (lambda a: scalar.replay(program, a).output,
                         lambda a: reference.evaluate_node(program.operation, a)):
            with self.subTest(evaluate=evaluate):
                with self.assertRaisesRegex(InvalidIR, "differing data"):
                    evaluate((first, other))
                self.assertEqual(evaluate((first, equal)), expected)

    def test_peepholes(self):
        form = scalar.Formula.build(2, [("neg", 1), ("abs", 2), ("abs", 1),
                                        ("add", 0, 2), ("sub", 3, 4), ("mul", 5, 6)])
        reduced = scalar.select(form)
        self.assertEqual(reduced.opcodes, ("fsgnjx.s", "fsub.s", "fsub.s", "fmul.s"))
        self.assertEqual(reduced.block, Block(2, [(1,), (0, 1), (2, 2), (3, 4)]))
        self.assertEqual({edit.rule for edit in reduced.edits},
                         {"discard_sign", "fold_rhs_sign", "reuse_expression"})
        with self.assertRaises(InvalidIR):
            reduced.opcode(1)
        g, args = wide()
        auto = rv64.lower(g)
        unchanged = auto.stages[-1].maps
        self.assertEqual(len(unchanged.words), 2)
        self.assertEqual(rv64.replay_scheduled(auto, args).outputs, reference.evaluate(g, args))
        keep = rv64.lower(g, rv64.Options(maps=scalar.Policy(peephole=False)))
        self.assertEqual(len(keep.stages[-1].maps.words), 4)

    def test_nan_signed_zero(self):
        x = np.array([0x80000000, 0, 0x7fa3bffc, 0xffbb00ce, 0x7f800000], dtype="<u4")
        arg = Tensor.from_array(x.view("<f4"))
        for op, expected in (("neg", x ^ np.uint32(1 << 31)), ("abs", x & 0x7fffffff),
                             ("square", [0, 0, 0x7fc00000, 0x7fc00000, 0x7f800000])):
            graph = sample(scalar.Formula.build(1, [(op, 0)]), arg.type)
            stage, = rv64.lower(graph).stages
            replay = scalar.replay(stage.maps, [arg], packet=2, watch=0)
            np.testing.assert_array_equal(replay.output.array().view("<u4"), expected)
            self.assertEqual(replay.trace.samples[-1].bits, expected[0])

    def test_scratch(self):
        for slots in range(1, 33):
            for striped in (False, True):
                scratch = scalar.Scratch(24, slots, striped)
                self.assertEqual(scratch.nbytes, 24*(slots+(slots % 2 if striped else 0))*4)
                self.assertLess(scratch.displacement(slots-1), 2048)
                for tid in range(24):
                    for i in range(slots):
                        self.assertEqual(scratch.owner(scratch.offset(tid, i)), (tid, i))
        scratch = scalar.Scratch(8, 3)
        for offset in (1, 68, 128):
            with self.assertRaises(InvalidIR):
                scratch.owner(offset)
        with self.assertRaises(InvalidIR):
            scratch.slot(8)
        with self.assertRaises(InvalidIR):
            scalar.Scratch(9, 1)

    def test_compact(self):
        for cap, size in ((192, 192), (255, 192), (256, 256)):
            p, args = program(max_local_bytes=cap)
            self.assertEqual(p.local_bytes, size)
            self.assertEqual(p.allocation.cost.slots, 3)
            result = scalar.replay(p, args, watch=214, packet=17)
            observation = result.trace
            self.assertEqual(observation.coordinate, (42, 4))
            self.assertEqual(observation.thread, 6)
            self.assertEqual(result.output, reference.evaluate_node(p.operation, args))
            self.assertEqual(result.receipt.work, p.work)
            self.assertEqual(observation.samples[-1].offset, 214*4)
            self.assertEqual(observation.samples[1].offset, 4*4)
            for s in observation.samples:
                if s.operand == "scratch":
                    self.assertEqual(p.scratch.owner(s.offset)[0], 6)
            self.assertEqual(len(p.describe(detail=True)["words"]), len(p.words))
        with self.assertRaises(CapacityError):
            program(max_local_bytes=191)

    def test_program_invariants(self):
        p, args = program()
        for bad in ({"registers": 1}, {"order": False}, {"algorithm": []}, {"max_inputs": 10},
                    {"max_local_bytes": -1}, {"min_ops": 0}, {"peephole": 0}, {"fusion": 1}):
            with self.assertRaises(InvalidIR):
                scalar.Policy(**bad)
        with self.assertRaises(InvalidIR):
            scalar.Policy.parse({})
        for node in (replace(p.operation, type=TensorType((215,), "fp32")),
                     replace(p.operation, name=p.operation.inputs[1]),
                     replace(p.operation, inputs=("x",)*4)):
            with self.assertRaises(InvalidIR):
                replace(p, operation=node)
        with self.assertRaises(InvalidIR):
            scalar.replay(p, args[::-1])
        with self.assertRaisesRegex(InvalidIR, "work"):
            scalar.replay(p, args, limits=reference.Limits(max_work=p.work-1))
        with self.assertRaises(InvalidIR):
            scalar.replay(p, args, watch=215)
        with self.assertRaises(InvalidIR):
            scalar.replay(p, args, packet=0)

    def test_encoding(self):
        p, _ = program()
        shifts = {"src0": 8, "src1": 9, "src2": 10, "src3": 11, "out": 22, "scratch": 29}
        words = [word.bind(shifts) for word in p.words]
        raw = struct.pack(f"<{len(words)}I", *words)
        nop = struct.pack("<I", 19)
        sites = p.verify(nop+raw+nop+raw, pc=64)
        self.assertEqual([site.pc for site in sites], [68, 72+len(raw)])
        self.assertEqual(dict(sites[0].addresses), shifts)
        for sample in [raw[:-4], raw[1:], nop, raw+struct.pack("<I", 0x43)]:
            with self.assertRaises(InvalidIR):
                p.verify(sample)
        for index, step in enumerate(p.words):
            corrupt = words.copy()
            mask = 1 << 15 if step.address == "scratch" else 1 << 8
            corrupt[index] ^= mask
            with self.assertRaises(InvalidIR):
                p.verify(struct.pack(f"<{len(words)}I", *corrupt))

    def test_arena_traffic(self):
        for size in (192, 256):
            p, _ = program(rows=45, max_local_bytes=size)
            report = scalar.analyze(p)
            self.assertEqual(report.read_bytes+report.write_bytes, p.global_traffic)
            self.assertEqual(sum(g.active_lanes*4 for g in report.local), p.local_traffic)
            self.assertEqual(sum(g.replays for g in report.local), 0 if size == 256 else 28*7)
            final = Range(28, 1)
            tail = scalar.analyze(p, scope=final)
            self.assertEqual(tail.write_bytes, 4)
            self.assertFalse(any(g.replays for g in tail.local))
            self.assertEqual(scalar.analyze(p, local=False).local, ())
            items = list(scalar.requests(p, scope=final))
            self.assertTrue(all(item.active == 1 for item in items))
            self.assertEqual(items[-1].direction, Direction.WRITE)
            with self.assertRaisesRegex(InvalidIR, "budget"):
                scalar.requests(p, scope=Range(limit=100))
            with self.assertRaisesRegex(InvalidIR, "address"):
                scalar.Addresses.bind(p, {})
            with self.assertRaisesRegex(InvalidIR, "unaligned"):
                scalar.analyze(p, bases=scalar.Addresses((0, 2, 4, 8), 128))

    def test_frontier(self):
        p, _ = program()
        curve = scalar.sweep(p)
        self.assertEqual(curve.describe()["pareto_budgets"], [2, 3, 4, 5])
        self.assertEqual(curve.under(frame=0).registers, 5)
        self.assertEqual(curve.under(registers=2).registers, 2)
        with self.assertRaises(CapacityError):
            curve.under(registers=4, frame=0)
        tight, _ = program(registers=5, max_local_bytes=0)
        self.assertEqual(len(scalar.sweep(tight, (2, 3, 5)).rejected), 2)
        with self.assertRaises(CapacityError):
            scalar.sweep(tight, (2, 3))
        for invalid in ((1,), (3, 3), (False,), (21,)):
            with self.assertRaises(InvalidIR):
                scalar.sweep(p, invalid)

    def test_roundtrip(self):
        graph, args = expression()
        policy = scalar.Policy(algorithm="color", registers=3, order="source")
        options = rv64.Options(maps=policy)
        again = rv64.Options.parse(decode_json(encode_json(options.describe())))
        self.assertEqual(options, again)
        self.assertNotIn("maps", rv64.Options().describe())
        plan = rv64.lower(graph, options)
        stage, = plan.stages
        self.assertEqual(plan.describe()["backend"], "map")
        self.assertEqual(plan.digest(), rv64.lower(graph, again).digest())
        self.assertIn(b"__asm__ volatile", rv64.emit_source(plan))
        for bad in ({"maps": None}, {"work": stage.work+1}, {"local_bytes": 0}):
            with self.assertRaises(InvalidIR):
                replace(stage, **bad)
        self.assertEqual(rv64.replay_scheduled(plan, args).outputs, reference.evaluate(graph, args))
        with self.assertRaisesRegex(InvalidIR, "reference work"):
            rv64.replay_scheduled(plan, args, limits=reference.Limits(max_work=plan.work-1))
        with self.assertRaises(CapacityError):
            rv64.lower(graph, replace(options, max_work=plan.work-1))

    def test_random_programs(self):
        rng = random.Random(43)
        for i in range(32):
            block = dag(rng)
            code = []
            for args in block.operands:
                choices = ("neg", "abs", "square") if len(args) == 1 else ("add", "sub", "mul")
                code.append((rng.choice(choices), *args))
            f = scalar.Formula.build(block.arity, code)
            g = sample(f, *((9,) for _ in range(block.arity)))
            inputs = {x.name: Tensor.from_array([rng.uniform(-.5, .5) for _ in range(9)], x.type)
                      for x in g.inputs}
            for algorithm in ("linear", "color"):
                policy = scalar.Policy(registers=2+i % 6, algorithm=algorithm)
                plan = rv64.lower(g, rv64.Options(maps=policy))
                result = rv64.replay_scheduled(plan, inputs)
                self.assertEqual(result.outputs, reference.evaluate(g, inputs))


if __name__ == "__main__":
    unittest.main()
