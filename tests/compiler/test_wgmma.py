# SPDX-License-Identifier: Apache-2.0
"""Dense warp-group lowering, descriptor ownership, codegen and scheduling."""

from dataclasses import replace
from itertools import product as pairs
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, rv64, simt, tile, wgmma as wg
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.audit import category
from aigpu_cc.rv64.experiment import Design, select, sweep
from aigpu_cc.rv64x.matrix import MatrixType, Role
from aigpu_cc.simt.packing import Position
from test_rv64 import projection


def example(m=9, n=13, k=41, *, kind="fp16", seed=57, batch=1, bias=False, smooth=False):
    rng = np.random.default_rng(seed)
    builder = Builder("gmm")
    inputs = {}

    def value(name, shape, dtype):
        if dtype in ("i8", "i32"):
            values = rng.integers(-128, 128, size=shape)
        elif dtype == "u8":
            values = rng.integers(0, 256, size=shape)
        elif smooth:
            values = rng.normal(0, 0.5, size=shape)
        else:
            values = rng.integers(-9, 10, size=shape)*.0625
        data = Tensor.from_array(values, dtype=dtype)
        inputs[name] = data
        return builder.input(name, data.type)

    left = value("a", (m, k), kind)
    right = value("b", (batch, n, k) if batch > 1 else (n, k), kind)
    extra = (value("c", (n,), "i32" if kind in ("i8", "u8") else "fp32"),) if bias else ()
    return builder.finish(builder.op("matmul", left, right, *extra, transpose_b=True, name="y")), inputs


def policy(n=8, left="block", right="block", producers=1, slots=2, traversal=tile.Traversal()):
    return rv64.Options(block=16+producers*8, max_blocks=2,
                        wgmma=wg.Policy(n, left, right, traversal, slots, producers))


def program(graph=None, options=None):
    return rv64.lower(graph or example()[0], options or policy()).stages[0].wgmma


class Encodings(unittest.TestCase):
    def test_fields(self):
        for kind, word in ((MatrixType.I8, 0x0488980B), (MatrixType.U8, 0x0489180B),
                           (MatrixType.FP16, 0x0481100B), (MatrixType.BF16, 0x0481900B)):
            for count, register, flags in ((8, False, 8), (16, False, 10), (32, False, 12),
                                           (8, True, 0), (16, True, 2)):
                op = wg.Instruction(kind, count, register)
                self.assertEqual(op.word, (word & ~(8 << 20)) | (flags << 20))
                self.assertEqual(wg.Instruction.decode(op.word), op)
                self.assertEqual(category(op.word), "wgmma")
                self.assertEqual(op.describe()["matrix_products"], 8*count*op.depth)
                for bit in (0, 7, 12, 20, 24, 31):
                    with self.assertRaises(InvalidIR):
                        wg.Instruction.decode(op.word ^ (1 << bit))
        for word in (0x0441900b, 0x04e1900b, 0x0480100b, True, -1, 1 << 32):
            with self.assertRaises(InvalidIR):
                wg.Instruction.decode(word)

    def test_collective_registers(self):
        for count, reg in ((8, True), (16, True), (32, False)):
            op = wg.Instruction(MatrixType.FP16, count, reg)
            detail = wg.disassemble(op.word, expansion=True)
            self.assertEqual(len(detail["micro_ops"]), 2*count)
            cells = set()
            for ordinal, part in enumerate(op.micro_ops()):
                self.assertEqual(part.ordinal, ordinal)
                description = detail["micro_ops"][ordinal]
                self.assertEqual(description["acquire"], ordinal == 0)
                self.assertEqual(description["release"], ordinal == 2*count-1)
                for dest in description["destinations"]:
                    row, col = dest["row"], dest["column"]
                    self.assertEqual(op.result_register(row, col), (dest["lane"], part.accumulator))
                    self.assertIn(row, part.lines(Role.A))
                    self.assertIn(col, part.lines(Role.B))
                    cells.add((part.half, row, col))
                    if reg:
                        for i, lane in enumerate(dest["a_lanes"]):
                            self.assertEqual(op.input_position(lane, part.left), (row, part.group+i))
            self.assertEqual(len(cells), 2*8*count)
        with self.assertRaises(InvalidIR):
            op.input_register(0, 0)

    def test_descriptors(self):
        for pitch in (0, 16, 24):
            desc = wg.Descriptor(128, pitch)
            self.assertEqual(wg.Descriptor.decode(desc.word), desc)
            self.assertEqual(desc.word, 128 + (pitch << 16))
            seen = set()
            for line, group in pairs(range(16), range(4)):
                base = desc.address(line, group, 16)
                relative = (pitch*line+group*4 if pitch else
                            ((group//2)*16+line)*8+4*(group % 2))
                self.assertEqual(base, 128+relative)
                seen.add(base)
                for sub in range(4):
                    self.assertEqual(desc.locate(base+sub, 16), (line, group, sub))
            self.assertEqual(len(seen), 64)
            desc.verify(16, 128, max(seen)+4)
            with self.assertRaises(InvalidIR):
                desc.verify(16, 128, max(seen)+3)
        with self.assertRaisesRegex(InvalidIR, "padding"):
            desc.locate(144, 16)
        for offset, stride in ((-1, 0), (1 << 18, 0), (10, 16), (8, 8), (8, 17), (8, 65536)):
            with self.assertRaises(InvalidIR):
                wg.Descriptor(offset, stride)


class Schedule(unittest.TestCase):
    def test_batched_persistent_ownership(self):
        graph, _ = example(17, 18, 5, batch=2, bias=True)
        for traversal in (tile.Traversal(), tile.Traversal("column"), tile.Traversal("grouped", 2),
                          tile.Traversal("snake")):
            grid = program(graph, policy(traversal=traversal)).grid
            self.assertEqual(sorted(t for i in range(grid.blocks) for t in grid.work(i)),
                             list(range(grid.tiles)))
            seen = set()
            for index in range(grid.items):
                item = grid.task(index)
                self.assertEqual(item.grid_thread, index % (grid.blocks*grid.block_size))
                self.assertEqual(item.round, index // (grid.blocks*grid.block_size))
                if not item.consumer:
                    self.assertEqual(item.destinations, ())
                for store in item.destinations:
                    b, row, col = store.coordinates
                    self.assertEqual(store.bias, 4*col)
                    self.assertEqual(store.offset, 4*((b*17+row)*18+col))
                    self.assertEqual(store, grid.owner({**grid.product.batch_point(b), "m": row, "n": col}))
                    self.assertNotIn(store.offset, seen)
                    seen.add(store.offset)
            self.assertEqual(seen, set(range(0, graph.types["y"].nbytes, 4)))

    def test_prefetch_wrap_and_drain(self):
        for k, slots in pairs((3, 16, 25, 113), range(1, 5)):
            graph, _ = example(k=k)
            p = program(graph, policy(slots=slots))
            plan = p.pipeline
            events = tuple(plan.events())
            self.assertEqual(len(events), plan.describe()["expanded_commands"])
            self.assertEqual(events, tuple(ev for i in range(plan.steps) for ev in plan.events(i, 1)))
            for action in wg.Action:
                group = [e for e in events if e.operation.action is action]
                if action is wg.Action.FENCE:
                    self.assertEqual(len(group), plan.barriers)
                else:
                    self.assertEqual([event.step for event in group], list(range(plan.steps)))
                    self.assertTrue(all(e.slot == e.step % slots for e in group))
            with self.assertRaises(InvalidIR):
                replace(plan, loop=plan.loop[:-1]).verify()
            with self.assertRaises(InvalidIR):
                replace(plan, loop=(replace(plan.loop[0], team=plan.storage.workers.consumers),
                                    *plan.loop[1:])).verify()

    def test_local_words_and_readers(self):
        for left, right in pairs(wg.Source, (wg.Source.BLOCK, wg.Source.LINEAR)):
            p = program(options=policy(16, left, right, 2, 4))
            s = p.storage
            self.assertEqual(s.stride, 256 + (0 if left is wg.Source.REGISTER else 256))
            demand = p.cost.refills
            self.assertEqual(demand.estimate(1), demand.independent_reads)
            self.assertEqual(demand.estimate(p.grid.consumers), demand.shared_reads)
            self.assertGreater(demand.independent_reads, demand.shared_reads)
            for step in range(p.grid.depth.count):
                a, b = (wg.Fetch(s, step, warp, 128) for warp in range(2))
                for fetch in (a, b):
                    fetch.verify()
                    for refill in fetch.stream():
                        binding = s.binding(refill.role)
                        self.assertEqual(refill.descriptor.layout, binding.layout)
                        for offset in refill.bytes:
                            line, group, _ = refill.descriptor.locate(offset, binding.stripe)
                            if binding.role is Role.A:
                                line += fetch.warp*8
                            slot = binding.slot(Position(line, group))
                            self.assertEqual(offset, 128+s.base(binding.role, step)+slot*4)
                self.assertEqual(a.base(Role.B), b.base(Role.B))
                if s.left.staged:
                    self.assertEqual(b.base(Role.A).offset-a.base(Role.A).offset, 128)
                else:
                    with self.assertRaises(InvalidIR):
                        a.base(Role.A)
            with self.assertRaises(InvalidIR):
                wg.Fetch(s, 0, 1, 8)

    def test_search_and_pressure(self):
        graph = example()[0]
        auto = rv64.Options(wgmma=wg.Policy(max_fixed_fprs=12))
        p = program(graph, auto)
        self.assertEqual(len(p.trials), 16)
        self.assertEqual(p.grid.width, 8)
        self.assertEqual(sum(t.rejection is None for t in p.trials), 6)
        self.assertEqual(p.cost.score, min(t.score for t in p.trials if not t.rejection))
        with self.assertRaises(InvalidIR):
            replace(p, cost=replace(p.cost, work=1))
        with self.assertRaises(InvalidIR):
            replace(p, trials=())
        for policy, bound in ((wg.Policy(shared_limit=127), "local memory"),
                              (wg.Policy(min_resident=5), "occupancy"),
                              (wg.Policy(8, "register", max_fixed_fprs=10), "register")):
            with self.assertRaisesRegex(CapacityError, bound):
                program(graph, rv64.Options(wgmma=policy))
        with self.assertRaisesRegex(CapacityError, "idle producer"):
            program(graph, rv64.Options(block=64, wgmma=wg.Policy(8, "register", producers=7)))
        with self.assertRaisesRegex(CapacityError, "work"):
            wg.lower(p.product, auto.block, auto.wgmma, max_work=1)

    def test_checked_options(self):
        for kwargs in (dict(right="register"), dict(accumulators=32, left="register"),
                       dict(left="unknown"), dict(slots=0), dict(producers=8), dict(max_fixed_fprs=True)):
            with self.assertRaises(InvalidIR):
                wg.Policy(**kwargs)
        for other in (dict(tiling=tile.TilePolicy()), dict(wmma=simt.WarpPolicy())):
            with self.assertRaises(InvalidIR):
                rv64.Options(wgmma=wg.Policy(), **other)
        with self.assertRaisesRegex(InvalidIR, "consumer"):
            rv64.Options(block=16, wgmma=wg.Policy(producers=2))
        options = policy(16, "register", "linear", 1, 4)
        raw = decode_json(encode_json(options.describe()))
        self.assertEqual(rv64.Options.parse(raw), options)
        del raw["wgmma"]["left"]
        with self.assertRaises(InvalidIR):
            rv64.Options.parse(raw)

    def test_emitted_register_constraints(self):
        for n, left in ((8, "linear"), (16, "register"), (32, "block")):
            graph, _ = example()
            plan = rv64.lower(graph, policy(n, left))
            p = plan.stages[0].wgmma
            text = rv64.emit_source(plan).decode()
            self.assertIn(p.instruction.asm, text)
            self.assertIn("wgmma_sync", wg.listing(p))
            self.assertIn("VX_CFG_TCU_FEDP2K", text)
            self.assertEqual(text.count('"+f"'), n)
            self.assertEqual("f24:f27" in wg.listing(p), left == "register")

    def test_sweep(self):
        graph, _ = projection()
        candidates = sweep(policy(), accumulators=(8, 16), a_sources=("block", "register"),
                           producers=(0, 1), b_layouts=("linear", "block"))
        self.assertEqual(len(set(candidates)), 16)
        result = select(Design(graph, candidates))
        self.assertTrue(result)
        with self.assertRaises(InvalidIR):
            sweep(policy(), staging=("both",))
        with self.assertRaises(InvalidIR):
            sweep(rv64.Options(wmma=simt.WarpPolicy()), accumulators=(8,))


if __name__ == "__main__":
    unittest.main()
