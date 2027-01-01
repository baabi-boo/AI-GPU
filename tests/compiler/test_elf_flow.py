# SPDX-License-Identifier: Apache-2.0
"""Independent direct-flow and physical liveness oracles for linked Vortex instructions."""

import random
import struct
import unittest

from aigpu_cc import elf, mx, sparse, wgmma
from aigpu_cc.ir import InvalidIR
from aigpu_cc.rv64x.matrix import MatrixInstruction, MatrixType, Role


START = 0x180000000
RET = 0x8067


def branch(words, a=10, b=11):
    n = 4*words
    return (0x63 | (a << 15) | (b << 20) | ((n & 0x1e) << 7) | ((n & 0x7e0) << 20)
            | ((n & 0x800) >> 4) | ((n & 0x1000) << 19))


def jump(words, link=0):
    n = 4*words
    return (0x6f | link << 7 | (n & 0xff000) | ((n & 0x800) << 9)
            | ((n & 0x7fe) << 20) | ((n & 0x100000) << 11))


def opcode(op, d, a=0, b=0, sub=0):
    return op | d << 7 | a << 15 | b << 20 | sub << 12


def control(*words, **kwargs):
    return elf.Flow(START, struct.pack(f"<{len(words)}I", *words), **kwargs)


def reach(flow, without):
    """Independently delete one node and trace the remaining paths."""
    todo, reached = [0], set()
    while todo:
        i = todo.pop()
        if i not in reached and i != without:
            todo.extend(flow.blocks[i].successors)
            reached.add(i)
    return reached


def live(flow):
    """Naive whole-graph set iteration, recomputing every instruction on every pass."""
    values = {i: set() for i in flow.order}
    change = True
    while change:
        change = False
        for i in flow.order:
            block = flow.blocks[i]
            at = set().union(*(values[v] for v in block.successors))
            for word in reversed(block.words):
                op = elf.operands(word)
                at.difference_update(elf.names(op.writes))
                at.update(elf.names(op.reads))
            if at != values[i]:
                values[i] = at
                change = True
    return values


class Control(unittest.TestCase):
    def test_diamond(self):
        flow = control(branch(2), jump(2), 0x13, RET)
        self.assertEqual(flow.parents, (None, 0, 0, 0))
        self.assertEqual(flow.blocks[0].successors, (2, 1))
        self.assertEqual(flow.incoming[3], (1, 2))
        self.assertTrue(flow.dominates(0, 3))
        self.assertFalse(flow.dominates(1, 3))
        self.assertEqual(flow.describe()["blocks"][2]["mix"], {"integer": 1})
        self.assertEqual(flow.describe()["blocks"][3]["edges"][0]["kind"], "return")
        self.assertNotIn("blocks", flow.describe(blocks=False))

    def test_nested_and_self_loops(self):
        flow = control(branch(5), branch(3), opcode(0xb, 0, 7, 9, 4), jump(-2), jump(-4), RET)
        outer, inner = flow.loops
        self.assertEqual(outer.members, (0, 1, 2, 3))
        self.assertEqual(inner.members, (1, 2))
        self.assertEqual(outer.exits, (0,))
        self.assertEqual(inner.exits, (1,))
        self.assertEqual(inner.barriers, 1)
        self.assertTrue(flow.reducible)
        self.assertEqual(flow.describe()["loops"][0]["instructions"], 5)
        loop = control(branch(0), RET).loops[0]
        self.assertEqual(loop.header, 0)
        self.assertEqual(loop.members, loop.latches)
        self.assertEqual(loop.exits, (0,))

    def test_multiple_latches(self):
        flow = control(branch(2), jump(-1), branch(-2), RET)
        loop, = flow.loops
        self.assertEqual(loop.latches, (1, 2))
        self.assertEqual(loop.exits, (2,))
        self.assertEqual(loop.members, (0, 1, 2))

    def test_multiple_entries(self):
        flow = control(branch(2), jump(1), branch(-1), RET)
        self.assertEqual(flow.loops, ())
        self.assertFalse(flow.reducible)
        self.assertEqual(flow.parents, (None, 0, 0, 2))

    def test_call_and_exit(self):
        flow = control(jump(100, 1), opcode(0x67, 5, 25), branch(-8), opcode(0x67, 0, 6), RET)
        self.assertEqual(flow.blocks[0].exits[0], elf.Edge("call", START+400, None))
        self.assertEqual(flow.blocks[0].successors, (1,))
        self.assertEqual(flow.blocks[1].exits[0], elf.Edge("indirect_call", None, None))
        self.assertEqual(flow.opaque_exits, ((2, "taken", START-24), (3, "indirect_jump", None)))
        self.assertEqual(flow.unseen, (4,))
        self.assertFalse(flow.dominates(4, 4))
        self.assertFalse(flow.dominates(0, 4))
        pressures = elf.Pressure(flow)
        self.assertEqual(pressures.unknown, (START, START+4))
        self.assertEqual(pressures.external, (2, 3))
        self.assertEqual(pressures.peak().count, 63)
        self.assertEqual(len(pressures.live), 4)

    def test_limits(self):
        for limits in ({"words": 2}, {"blocks": 1}, {"steps": 1}, {"memberships": 1}):
            with self.subTest(limits=limits), self.assertRaisesRegex(InvalidIR, "quota"):
                control(branch(2), jump(-1), RET, limits=elf.AnalysisLimits(**limits))
        for pc, code in ((2, bytes(4)), (0, b"x"), (0, bytes(0)), (1 << 64, bytes(4))):
            with self.assertRaises(InvalidIR):
                elf.Flow(pc, code)
        with self.assertRaisesRegex(InvalidIR, "unaligned control target"):
            control(0x163)
        with self.assertRaises(InvalidIR):
            control(0)
        with self.assertRaises(InvalidIR):
            elf.Pressure(control(branch(1), RET), steps=1)

    def test_long_chain(self):
        flow = control(*([branch(1)] * 2000), RET)
        self.assertEqual(flow.instructions, 2001)
        self.assertEqual(flow.parents[1:], tuple(range(2000)))
        self.assertTrue(flow.dominates(1001, 1999))
        self.assertFalse(flow.dominates(1001, 999))
        self.assertEqual(elf.Pressure(flow).peak().count, 3)

    def test_paths_against_deletion_and_naive_liveness(self):
        rng = random.Random(3018)
        for _ in range(65):
            n = rng.randint(3, 23)
            words = []
            for i in range(n-1):
                target = rng.randrange(n) - i
                k = rng.randrange(4)
                if k == 0:
                    words.append(jump(target))
                elif k == 1:
                    words.append(opcode(0x33, rng.randrange(32), rng.randrange(32), rng.randrange(32)))
                else:
                    words.append(branch(target, rng.randrange(32), rng.randrange(32)))
            flow = control(*words, RET)
            visited = reach(flow, None)
            self.assertEqual(set(flow.order), visited)
            for i in range(len(flow.blocks)):
                removed = visited - reach(flow, i)
                for j in range(len(flow.blocks)):
                    self.assertEqual(flow.dominates(i, j), j in removed)
            expected = live(flow)
            self.assertEqual({v.block: set(elf.names(v.entering)) for v in elf.Pressure(flow).live}, expected)


class OperandTests(unittest.TestCase):
    def assert_registers(self, word, reads, writes):
        event = elf.operands(word)
        self.assertFalse(event.opaque)
        self.assertEqual(set(elf.names(event.reads)), set(reads.split()))
        self.assertEqual(set(elf.names(event.writes)), set(writes.split()))

    def test_integer(self):
        for op in (0x37, 0x17):
            self.assert_registers(opcode(op, 7, 8, 9), "", "x7")
        for op in (0x03, 0x13, 0x1b):
            self.assert_registers(opcode(op, 7, 8, 9), "x8", "x7")
        for op in (0x2f, 0x33, 0x3b):
            self.assert_registers(opcode(op, 7, 8, 9), "x8 x9", "x7")
        self.assert_registers(opcode(0x23, 5, 6, 7), "x6 x7", "")
        self.assert_registers(opcode(0x73, 7, 9, sub=5), "", "x7")
        self.assert_registers(opcode(0x73, 7, 9, sub=2), "x9", "x7")
        self.assert_registers(0x0f, "", "")
        self.assert_registers(opcode(0x13, 0, 0), "", "")
        self.assertTrue(elf.operands(0x73).opaque)
        self.assertTrue(elf.operands(0x2b).opaque)
        with self.assertRaises(InvalidIR):
            elf.names(1)

    def test_floating(self):
        self.assert_registers(opcode(0x07, 0, 7), "x7", "f0")
        self.assert_registers(opcode(0x27, 1, 31, 7), "x31 f7", "")
        for op in (0x43, 0x47, 0x4b, 0x4f):
            self.assert_registers(opcode(op, 3, 1, 2) | (31 << 27), "f1 f2 f31", "f3")
        word = opcode(0x53, 5, 1, 2)
        for fn in range(6):
            self.assert_registers(word | (fn << 27), "f1 f2", "f5")
        for fn in (8, 11):
            self.assert_registers(word | (fn << 27), "f1", "f5")
        self.assert_registers(word | (20 << 27), "f1 f2", "x5")
        for fn in (24, 28):
            self.assert_registers(word | (fn << 27), "f1", "x5")
        for fn in (26, 30):
            self.assert_registers(word | (fn << 27), "x1", "f5")
        self.assertTrue(elf.operands(word | (31 << 27)).opaque)

    def test_warp_control(self):
        self.assert_registers(opcode(0xb, 7, 8, 1, 2), "x8", "x7")
        self.assert_registers(opcode(0xb, 0, 3, 0, 3), "x3", "")
        self.assert_registers(opcode(0xb, 0, 3, 0, 0), "x3", "")
        for fn in (4, 5):
            self.assert_registers(opcode(0xb, 1, 8, 9, fn), "x8 x9", "")
        for mask in (0, 1 << 25):
            self.assert_registers(opcode(0xb, 4, 8, 9, 6) | mask, "x8 x9", "x4")
        self.assert_registers(opcode(0xb, 0, 31, 30) | (3 << 25), "x30 x31", "")
        self.assertTrue(elf.operands(opcode(0xb, 1, 2, 3, 7)).opaque)

    def test_matrix_signatures(self):
        def fprs(x):
            return " ".join(f"f{i}" for i in x)

        acc = fprs(range(8))
        left = fprs(range(10, 18))
        short = fprs(range(10, 14))
        right = fprs(range(24, 32))
        dense = MatrixInstruction(MatrixType.I8)
        metadata = mx.Instruction("mxfp4")
        pruned = sparse.Instruction(MatrixType.FP16)
        for spec in (dense, metadata):
            self.assert_registers(spec.word, f"{acc} {left} {right}", acc)
        self.assert_registers(pruned.word, f"{acc} {short} {right}", acc)
        self.assert_registers(sparse.Load(pruned, 6).word, "x6", "")
        self.assert_registers(mx.Load(metadata, Role.A, 4).word, "x4", "")
        for k in (8, 16, 32):
            accumulators = fprs(range(k))
            for registers in (False, True) if k < 32 else (False,):
                desc = "x11 f24 f25 f26 f27" if registers else "x10 x11"
                op = wgmma.Instruction(MatrixType.FP16, k, registers)
                self.assert_registers(op.word, f"{accumulators} {desc}", accumulators)
        loop = control(metadata.word, pruned.word, dense.word, branch(-3), RET)
        observed = elf.Pressure(loop)
        self.assertEqual(observed.peak("floating").count, 24)
        self.assertEqual(observed.peak("integer").count, 3)
        self.assertEqual(observed.describe()["blocks"][0]["combined"]["count"], 27)
        self.assertEqual(loop.loops[0].matrix_sites, 3)
        with self.assertRaises(InvalidIR):
            observed.peak("csr")


if __name__ == "__main__":
    unittest.main()
