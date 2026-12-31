# SPDX-License-Identifier: Apache-2.0
"""Dense Vortex instruction, packed word and SIMT lowering tests."""

from dataclasses import replace
from fractions import Fraction
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, rv64, rv64x, simt, tile
from aigpu_cc.ir import ArithmeticFault, DType
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.reference import evaluate
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.audit import Inventory, Site, category
from aigpu_cc.rv64.experiment import Design, select, sweep
from aigpu_cc.rv64.metrics import DeviceFault, Fault
from aigpu_cc.rv64x.emit import Bank, Inline
from aigpu_cc.rv64x.execution import clear, execute
from aigpu_cc.rv64x.matrix import MatrixInstruction, MatrixType, Role
from aigpu_cc.simt.assembly import listing, disassemble
from aigpu_cc.simt.balance import balance
from aigpu_cc.simt.convergence import Bundle, Work
from aigpu_cc.simt.dot import inspect_dot
from aigpu_cc.simt.replay import ReplayLimits, capture, replay
from aigpu_cc.simt.routes import explain, local_owner, source
from aigpu_cc.simt.trace import Counts, analyze, requests
from aigpu_cc.simt.workers import Demand, Group, partition
from aigpu_cc.tile.trace import Addresses, Range
from test_rv64 import projection
from test_tile import overflow, specimen


def suite(seed=104, *, smooth=False):
    """Dense and ragged operand pairs across all four exact WMMA input encodings."""
    rng = np.random.default_rng(seed)
    b = Builder("warp_products")
    operands = {}
    names = []

    def value(name, shape, dtype, column):
        if dtype == "i8":
            data = rng.integers(-128, 128, size=shape)
        elif dtype == "u8":
            data = rng.integers(0, 256, size=shape)
        elif dtype == "i32":
            data = rng.integers(-2048, 2048, size=shape)
        elif smooth:
            data = rng.normal(0, .25, size=shape)
        else:
            data = rng.integers(-8, 9, size=shape) * .125
        literal = Tensor.from_array(data, dtype=dtype, layout="column" if column else "row")
        operands[name] = literal
        return b.input(name, literal.type)

    def gemm(left, right, kind, bias=None, activation="none", *, ta=False, tb=False,
             ca=False, cb=False):
        i = len(names)
        args = [value(f"a{i}", left, kind, ca), value(f"b{i}", right, kind, cb)]
        if bias is not None:
            dtype = "i32" if kind in ("i8", "u8") else "fp32"
            args.append(value(f"bias{i}", bias, dtype, len(bias) >= 2))
        result = b.op("matmul", *args, transpose_a=ta, transpose_b=tb,
                      activation=activation, name=f"out{i}")
        names.append(result)

    gemm((16, 64), (64, 16), "i8", cb=True)
    gemm((1, 37, 11), (2, 19, 37), "i8", (19,), "relu", ta=True, tb=True)
    gemm((2, 1, 3, 65), (1, 2, 65, 9), "u8", (1, 2, 1, 9), ca=True)
    gemm((9, 16), (16, 8), "fp16", (9, 8), "relu", cb=True)
    gemm((35, 9), (17, 35), "fp16", (1, 17), "gelu", ta=True, tb=True, ca=True)
    gemm((4, 32), (32, 11), "bf16", (), "silu", cb=True)
    gemm((17, 17), (17, 2), "bf16", ca=True, cb=True)
    return b.finish(*names), operands


class InstructionTests(unittest.TestCase):
    def test_fields(self):
        encodings = {
            MatrixType.I8: 0x0408880B,
            MatrixType.U8: 0x0409080B,
            MatrixType.FP16: 0x0401000B,
            MatrixType.BF16: 0x0401800B,
        }
        for kind, word in encodings.items():
            with self.subTest(kind=kind):
                instruction = MatrixInstruction(kind)
                self.assertEqual(instruction.word, word)
                self.assertEqual(instruction.bytes, word.to_bytes(4, "little"))
                self.assertEqual(MatrixInstruction.decode(word), instruction)
                self.assertEqual(category(word), "wmma")
                info = disassemble(word, expansion=True)
                self.assertEqual(info["shape"], [8, 8, kind.depth])
                self.assertEqual(info["input"], kind.value)
                self.assertEqual(len(info["microtiles"]), 32)
                for damaged in (word ^ 1, word ^ (1 << 7), word ^ (1 << 14),
                                word ^ (1 << 20), word ^ (1 << 31), -1, True, 1 << 32):
                    with self.assertRaises(InvalidIR):
                        MatrixInstruction.decode(damaged)
        with self.assertRaisesRegex(InvalidIR, "input format"):
            MatrixInstruction.decode(0x0400000B)
        with self.assertRaises(InvalidIR):
            MatrixType.from_dtype(DType.FP32)

    def test_sites(self):
        encoded = MatrixInstruction(MatrixType.U8)
        stats = Inventory("fn", (("wmma", 1),), 0, 0, 0, 0, 0, (Site(0x100, encoded),))
        stats.check_matrix(encoded)
        self.assertEqual(stats.describe()["matrix_sites"][0]["pc"], 256)
        with self.assertRaisesRegex(InvalidIR, "unexpected"):
            stats.check_matrix(None)
        with self.assertRaisesRegex(InvalidIR, "inconsistent"):
            replace(stats, mix=(("wmma", 2),)).check_matrix(encoded)
        with self.assertRaisesRegex(InvalidIR, "missing"):
            replace(stats, matrix_sites=()).check_matrix(encoded)

    def test_fixed_fprs(self):
        used = set()
        for role in Role:
            role.verify()
            used.update(role.registers)
            bank = Bank(role, 17)
            for physical, line in zip(role.registers, bank.inputs(), strict=True):
                logical = role.logical(physical)
                self.assertIn(f'__asm__("f{physical}") = v17_{logical};', line)
                self.assertEqual(role.physical(logical), physical)
        self.assertEqual(used, {*range(8), *range(10, 18), *range(24, 32)})
        left, right, acc = [Bank(role, index) for index, role in enumerate(Role)]
        insn = MatrixInstruction(MatrixType.BF16)
        inline = Inline(insn, left, right, acc, Bank(Role.C, 3))
        text = "\n".join(inline.compile())
        self.assertEqual(text.count('"+f"'), 8)
        self.assertEqual(text.count('"f"('), 16)
        self.assertIn(".insn r 11, 0, 2, x0, x3, x0", text)
        with self.assertRaisesRegex(InvalidIR, "aliased"):
            replace(inline, result=acc)
        with self.assertRaisesRegex(InvalidIR, "incorrect"):
            replace(inline, result=left)
        with self.assertRaises(InvalidIR):
            Role.B.logical(23)

    def test_fragments(self):
        for kind in MatrixType:
            rv64x.verify_collective(kind)
            for role in Role:
                fragment = rv64x.Fragment(kind, role)
                with self.subTest(role=role, kind=kind):
                    bits = 0xDEC0DEFA
                    self.assertEqual(fragment.pack(fragment.unpack(bits)), bits)
                    self.assertEqual(fragment.spec.nbytes, 256)
                    pieces = tuple(fragment.pieces())
                    self.assertEqual(len(pieces), len({(v.row, v.column) for v in pieces}))
                    value = Tensor(fragment.spec, bytes(range(256)))
                    bank = rv64x.RegisterImage.from_tensor(fragment, value)
                    self.assertEqual(bank.tensor(), value)
                    self.assertEqual(set(bank.physical_words(7)), set(role.registers))
                    for p in pieces:
                        self.assertEqual(p, fragment.locate(p.row, p.column))
                        word = bank.read(p.lane, p.physical)
                        scalar = fragment.unpack(word)[p.slot]
                        offset = value.type.byte_offset((p.row, p.column))
                        expected = value.data[offset:offset + fragment.dtype.bytes]
                        self.assertEqual(scalar.to_bytes(fragment.dtype.bytes, "little"), expected)
                    with self.assertRaises(InvalidIR):
                        fragment.pack((1,) * (fragment.packing + 1))
                    with self.assertRaises(InvalidIR):
                        fragment.locate(fragment.shape[0], 0)
                    with self.assertRaises(InvalidIR):
                        replace(bank, data=bank.data[1:])

    def test_physical_matrix_product(self):
        rng = np.random.default_rng(1244)
        for kind in MatrixType:
            tensors = []
            images = []
            for role in Role:
                fragment = rv64x.Fragment(kind, role)
                signed = fragment.dtype is not DType.U8
                data = rng.integers(-12 if signed else 0, 13, size=fragment.shape)
                if fragment.dtype.floating:
                    data = data / 8
                tensor = Tensor.from_array(data, dtype=fragment.dtype, layout="column")
                tensors.append(tensor.array().astype(np.float64))
                images.append(rv64x.RegisterImage.from_tensor(fragment, tensor))
            result = execute(MatrixInstruction(kind), *images)
            a, b, c = tensors
            np.testing.assert_array_equal(result.tensor().array(), a @ b + c)
            with self.assertRaisesRegex(InvalidIR, "left"):
                execute(MatrixInstruction(kind), images[1], images[0], images[2])
        kind = MatrixType.I8
        images = []
        for role in Role:
            f = rv64x.Fragment(kind, role)
            tensor = Tensor.splat(f.spec, (1 << 31) - 1 if role is Role.C else 1)
            images.append(rv64x.RegisterImage.from_tensor(f, tensor))
        with self.assertRaisesRegex(ArithmeticFault, "signed"):
            execute(MatrixInstruction(kind), *images)
        zero = clear(kind)
        self.assertEqual(zero.tensor(), Tensor.splat(zero.fragment.spec, 0))


class ScheduleTests(unittest.TestCase):
    def test_policies(self):
        graph, _ = projection()
        options = rv64.Options(block=24, wmma=simt.WarpPolicy(
            simt.Rectangle(2, 1), tile.Traversal("grouped", 2), "both", 2, producers=1))
        raw = decode_json(encode_json(options.describe()))
        self.assertEqual(rv64.Options.parse(raw), options)
        raw["wmma"]["rectangle"]["columns"] = False
        with self.assertRaises(InvalidIR):
            rv64.Options.parse(raw)
        plan = rv64.lower(graph, options)
        self.assertEqual(plan.describe()["backend"], "wmma")
        program = plan.stages[0].wmma
        self.assertIn("wmma_sync", listing(program))
        self.assertIn("writers [2,3)", listing(program))
        self.assertTrue(program.allocation.workers.specialized)
        self.assertEqual(program.warp_schedule.loop[-1].work, Work.SYNCHRONIZE)
        text = rv64.emit_source(plan).decode()
        self.assertIn("if (warp >= 2u)", text)
        self.assertIn("if (warp < 2u)", text)
        self.assertIn("load = worker - 16u", text)
        self.assertIn(".insn r 11, 0, 2, x16, x17, x0", text)
        self.assertEqual(text.count("__syncthreads();"), 2)
        with self.assertRaises(InvalidIR):
            replace(options, tiling=tile.TilePolicy())
        with self.assertRaises(InvalidIR):
            replace(options, block=16)
        with self.assertRaises(InvalidIR):
            replace(plan.stages[0], block=8)

    def test_limits(self):
        for kwargs in (
                {"staging": "direct", "producers": 1}, {"staging": "direct", "slots": 2},
                {"rectangle": simt.Rectangle(2, 4), "producers": 1}, {"min_resident": True},
                {"staging": "unknown"}, {"slots": 0}, {"producers": 8}):
            with self.assertRaises(InvalidIR):
                simt.WarpPolicy(**kwargs)
        for width in (9, 0, 72, False):
            with self.assertRaises(InvalidIR):
                simt.Rectangle.alternatives(width)
        with self.assertRaisesRegex(InvalidIR, "at least one"):
            simt.WarpPolicy(producers=1).rectangles(8)
        for policy, reason in (
                (simt.WarpPolicy(staging="left", shared_limit=8), "local memory"),
                (simt.WarpPolicy(producers=1, shared_limit=1), "local memory"),
                (simt.WarpPolicy(min_resident=8), "occupancy")):
            with self.assertRaisesRegex(CapacityError, reason):
                simt.lower(specimen(), 32, policy)
        with self.assertRaisesRegex(CapacityError, "work budget"):
            simt.lower(specimen(), 16, max_work=1)
        b = Builder()
        x = b.input("x", (4, 4), "fp32")
        options = rv64.Options(wmma=simt.WarpPolicy())
        with self.assertRaisesRegex(InvalidIR, "no exact"):
            rv64.lower(b.finish(b.op("matmul", x, x)), options)
        b = Builder()
        x = b.input("x", (4, 4), "i8")
        with self.assertRaisesRegex(InvalidIR, "live matrix"):
            rv64.lower(b.finish(b.op("relu", x)), options)

    def test_partition(self):
        for consumers in range(1, 9):
            for producers in range(9 - consumers):
                jobs = (Demand(Role.A, 64, 1), Demand(Role.B, 128, 4))
                result = partition(consumers, producers, jobs)
                result.verify()
                self.assertEqual(result.participants, Group(0, producers + consumers))
                self.assertEqual(result.consumers, Group(0, consumers))
                for job in jobs:
                    owners = result.job(job.role)
                    counts = [owners.active_words(i) for i in result.participants.warps]
                    self.assertEqual(sum(counts), job.words)
                    if producers:
                        self.assertEqual(sum(counts[:consumers]), 0)
                    for position in range(job.words):
                        iteration, worker = owners.writers.owner(position)
                        self.assertEqual(owners.writers.ordinal(iteration, worker), position)
        with self.assertRaises(InvalidIR):
            partition(2, 1, ())
        with self.assertRaises(InvalidIR):
            Group(2, 2).ordinal(0, 15)

    def test_ssa_and_fences(self):
        policy = simt.WarpPolicy(staging="both", slots=2, producers=1)
        p = simt.lower(specimen(k=65), 32, policy)
        loop = p.loop.instructions
        self.assertEqual([op.code for op in loop], [
            simt.Opcode.PACK, simt.Opcode.PACK, simt.Opcode.LOCAL,
            simt.Opcode.LOCAL, simt.Opcode.MMA, simt.Opcode.BARRIER])
        for broken in (
                loop[:-1], loop[1:], (*loop, loop[-1]), (loop[2], *loop[:2], *loop[3:]),
                (*loop[:2], replace(loop[2], code=simt.Opcode.GLOBAL), *loop[3:]),
                (*loop[:4], replace(loop[4], operands=(2, 1, 0)), loop[-1]),
                (*loop[:4], replace(loop[4], result=loop[2].result), loop[-1])):
            with self.assertRaises(InvalidIR):
                replace(p, loop=replace(p.loop, instructions=broken))
        with self.assertRaisesRegex(InvalidIR, "exactly|consumed"):
            replace(p, loop=replace(p.loop, output=0))
        with self.assertRaisesRegex(InvalidIR, "incorrect"):
            replace(p, loop=replace(p.loop, region=simt.Region.END))
        with self.assertRaisesRegex(InvalidIR, "epilogue"):
            op = simt.Operation(simt.Opcode.RELU, (0,), simt.Value(1, p.end.argument.fragment))
            store = replace(p.end.instructions[0], operands=(1,))
            replace(p, end=replace(p.end, instructions=(op, store)))
        schedule = p.warp_schedule
        for i, bundle in enumerate(schedule.loop):
            invalid = replace(bundle, group=Group(1, 1))
            corrupt = schedule.loop[:i] + (invalid,) + schedule.loop[i + 1:]
            with self.assertRaisesRegex(InvalidIR, "mask"):
                replace(schedule, loop=corrupt).verify(p)
        with self.assertRaisesRegex(InvalidIR, "reordered"):
            replace(schedule, begin=schedule.begin[1:]).verify(p)
        with self.assertRaisesRegex(InvalidIR, "converged"):
            Bundle(Work.MULTIPLY, Group(0, 1), loop[3:5])

    def test_variant_sweep(self):
        graph, _ = projection()
        base = rv64.Options(block=24, wmma=simt.WarpPolicy())
        modes = (simt.Staging.LEFT, simt.Staging.BOTH)
        options = sweep(base, staging=modes, producers=(0, 1, 2))
        picked = select(Design(graph, options))
        self.assertEqual(len(picked.predictions), 6)
        self.assertEqual(len(picked.measure), 4)
        self.assertTrue(all(x.products == 1 for x in picked.predictions))
        with self.assertRaisesRegex(InvalidIR, "producer sweep"):
            sweep(rv64.Options(tiling=tile.TilePolicy()), producers=(0, 1))
        with self.assertRaisesRegex(InvalidIR, "staging sweep"):
            sweep(rv64.Options(tiling=tile.TilePolicy()), staging=modes)
        with self.assertRaisesRegex(InvalidIR, "one matrix backend"):
            Design(graph, options + (rv64.Options(tiling=tile.TilePolicy()),))
        with self.assertRaisesRegex(InvalidIR, "exceeds limit"):
            sweep(base, grids=tuple(range(1, 33)), staging=modes, producers=(1, 2))


class MatrixTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, cls.inputs = suite()
        cls.products = tuple(tile.Contraction.from_graph(cls.graph, n.name) for n in cls.graph.nodes)
        cls.expected = evaluate(cls.graph, cls.inputs)

    def operands(self, product):
        return {key: self.inputs[key] for key in product.operation.inputs}

    def test_replay(self):
        modes = ("both", "direct", "left", "right")
        for i, product in enumerate(self.products):
            # Alternate direct, joint producer, split producer and warp-cooperative modes.
            for index in (i % len(modes), (i + 1) % len(modes)):
                mode = modes[index]
                producers = 0 if index in (1, 3) else 2 if index == 0 else 1
                slots = 1 if index < 3 and index != 0 else 2
                policy = simt.WarpPolicy(simt.Rectangle(1, 2), tile.Traversal("snake"), mode,
                                         slots, producers=producers)
                with self.subTest(name=product.operation.name, policy=policy):
                    program = simt.lower(product, 16 + 8 * producers, policy, max_blocks=2)
                    observed = replay(program, self.operands(product))
                    self.assertEqual(observed.output, self.expected[product.operation.name])
                    self.assertEqual(observed.traffic.matrix_ops, program.grid.matrix_ops)
                    self.assertEqual(observed.traffic.fences, program.selection.best.geometry.fences)
                    self.assertEqual(observed.traffic.stores, product.operation.type.numel)
                    self.assertEqual(observed.traffic.zeroes,
                                     program.selection.best.geometry.masked_scalars)

    def test_replay_guards(self):
        product = self.products[0]
        program = simt.lower(product, 16)
        tensors = self.operands(product)
        with self.assertRaisesRegex(InvalidIR, "operations"):
            replay(program, tensors, limits=ReplayLimits(max_matrix=1))
        with self.assertRaisesRegex(InvalidIR, "elements"):
            replay(program, tensors, limits=ReplayLimits(max_outputs=1))
        with self.assertRaisesRegex(InvalidIR, "operations"):
            capture(program, tensors, step=1, limits=ReplayLimits(max_matrix=1))
        with self.assertRaisesRegex(InvalidIR, "mapping"):
            replay(program, self.inputs)
        with self.assertRaisesRegex(InvalidIR, "type"):
            replay(program, {**tensors, "a0": self.inputs["b0"]})
        with self.assertRaises(InvalidIR):
            capture(program, tensors, step=2)

    def test_capture(self):
        product = self.products[0]
        tensors = self.operands(product)
        program = simt.lower(product, 24, simt.WarpPolicy(
            simt.Rectangle(1, 2), staging="both", slots=2, producers=1))
        images = capture(program, tensors, tile=1, warp=1, step=1)
        expected = self.expected["out0"].array()[8:, 8:]
        np.testing.assert_array_equal(images.result.tensor().array(), expected)
        left = tensors["a0"].array()[8:, :]
        right = tensors["b0"].array()[:, 8:]
        np.testing.assert_array_equal(images.left.tensor().array(), left[:, 32:])
        np.testing.assert_array_equal(images.right.tensor().array(), right[32:, :])
        prior = left[:, :32].astype(np.int32) @ right[:32, :].astype(np.int32)
        np.testing.assert_array_equal(images.prior.tensor().array(), prior)
        self.assertEqual(len(images.describe(lane=3)["prior"]), 1)
        self.assertEqual(len(images.describe()["right"]), 8)
        with self.assertRaises(InvalidIR):
            capture(program, tensors, warp=2)
        tail = self.products[1]
        p = simt.lower(tail, 8, simt.WarpPolicy(staging="direct"))
        end = capture(p, self.operands(tail), tile=p.grid.tiles - 1, step=1)
        self.assertFalse(end.left.tensor().array()[:, 5:].any())
        self.assertFalse(end.right.tensor().array()[5:, :].any())
        self.assertFalse(end.result.tensor().array()[3:, :].any())
        self.assertFalse(end.result.tensor().array()[:, 3:].any())

    def test_coordinate_inversion(self):
        for order in ("snake", "row", "column", "grouped"):
            product = self.products[1]
            traversal = tile.Traversal(order, 2 if order == "grouped" else 1)
            rect = simt.Rectangle(2, 3)
            grid = simt.Grid(product, rect, traversal, 1, producers=1)
            seen = set()
            for item in range(grid.items):
                task = grid.task(item)
                self.assertEqual(task.grid_thread, item % grid.threads)
                self.assertEqual(task.consumer, task.warp < rect.warps)
                for entry in task.destinations:
                    point = dict(zip(product.domain.variables[:-1], entry.coordinates, strict=True))
                    self.assertEqual(grid.owner(point), (task, entry))
                    self.assertNotIn(entry.output_byte, seen)
                    seen.add(entry.output_byte)
            self.assertEqual(seen, set(range(0, product.operation.type.nbytes, 4)))
            with self.assertRaises(InvalidIR):
                grid.task(grid.items)

    def test_route(self):
        for product in self.products:
            with self.subTest(product=product.operation.name):
                policy = simt.WarpPolicy(simt.Rectangle(2, 1), staging="both", slots=2, producers=2)
                program = simt.lower(product, 32, policy)
                point = {**product.batch_point(product.batches - 1), "m": product.m - 1,
                         "n": product.n - 1}
                route = explain(program, point)
                self.assertEqual(len(route.terms), product.k)
                self.assertEqual(route.destination.output_byte, product.operation.type.nbytes - 4)
                for term in route.terms:
                    for fetch in (term.left, term.right):
                        self.assertIn(fetch.loader_thread, range(16, 32))
                        local = local_owner(program, fetch.local_byte)
                        self.assertEqual(local["ring_slot"], term.step % 2)
                        self.assertEqual(local["writer_thread"], fetch.loader_thread)
                        self.assertEqual(local["copy_iteration"], fetch.copy_iteration)
                        self.assertEqual(local["bank"], fetch.bank)
                        users = [(x["warp"], x["lane"], x["fpr"]) for x in local["readers"]]
                        target = (route.task.warp, fetch.register.lane, fetch.register.physical)
                        self.assertIn(target, users)
                        self.assertIsNotNone(fetch.global_byte)
                with self.assertRaisesRegex(InvalidIR, "limit"):
                    explain(program, point, limit=1)
                self.assertEqual(explain(program, point, start=1, count=2).terms, route.terms[1:3])

    def test_fetch_modes(self):
        dense = simt.lower(self.products[0], 8, simt.WarpPolicy(staging="direct"))
        for op in dense.allocation.operands:
            self.assertEqual(op.binding.fetch, simt.Fetch.WORD)
            pos = op.binding.map_copy(13)
            value = self.inputs[dense.product.operation.inputs[op.binding.source]]
            read = op.binding.read(0, 0, pos)
            self.assertEqual(read.requests, 1)
            self.assertEqual(read.bytes, 4)
            raw = op.binding.extract(value, 0, 0, pos)
            expected = value.data[read.offsets[0]:read.offsets[0] + 4]
            self.assertEqual(raw.to_bytes(4, "little"), expected)
            with self.assertRaisesRegex(InvalidIR, "buffer"):
                read.word(b"")
            with self.assertRaises(InvalidIR):
                op.binding.extract(self.inputs["a3"], 0, 0, pos)
            with self.assertRaisesRegex(InvalidIR, "no local"):
                dense.allocation.base(op.role, 0)
        ragged = simt.lower(self.products[1], 8, simt.WarpPolicy(staging="direct"))
        for op in ragged.allocation.operands:
            self.assertEqual(op.binding.fetch, simt.Fetch.GATHER)
            item = op.binding.read(0, 1, simt.Position(0, 1))
            self.assertEqual(item.requests, 1)
            self.assertEqual(item.live, 1)
            self.assertIsNone(item.offsets[1])
        fetched = source(dense, Role.B, 0, 0, 0, 3, 30, 1)
        self.assertIsNone(fetched.local_byte)
        self.assertEqual(fetched.loader_thread, 3)

    def test_exact_dots(self):
        for product in self.products:
            program = simt.lower(product, 16, simt.WarpPolicy(staging="both", slots=2, producers=1))
            point = {**product.batch_point(product.batches - 1), "m": product.m - 1, "n": product.n - 1}
            report = inspect_dot(program, self.operands(product), point)
            expected = self.expected[product.operation.name].array()[report.coordinates]
            self.assertEqual(report.result, expected)
            self.assertEqual(report.exact_sum, Fraction(report.subtotal))
            self.assertEqual(report.contributions[-1].absolute_error, 0)
            details = report.describe(detailed=True)
            self.assertEqual(len(details["contributions"]), product.k)
            self.assertIn("exact_dot", decode_json(encode_json(details)))
            self.assertEqual(report.zeroed_products, 0)
            with self.assertRaisesRegex(InvalidIR, "limit"):
                inspect_dot(program, self.operands(product), point, limit=1)

    def test_numerical_diagnostics(self):
        def dot(a, b):
            graph = Builder()
            left = Tensor.from_array([a], dtype="bf16")
            right = Tensor.from_array(np.asarray(b, dtype=np.float32)[:, None], dtype="bf16")
            x = graph.input("x", left.type)
            y = graph.input("y", right.type)
            model = graph.finish(graph.op("matmul", x, y, name="out"))
            program = simt.lower(tile.Contraction.from_graph(model, "out"), 8)
            return inspect_dot(program, {x: left, y: right}, {"m": 0, "n": 0})

        report = dot([2**25, 1, -(2**25)], [1, 1, 1])
        self.assertEqual(report.exact_sum, 1)
        self.assertEqual(report.condition, 2**26 + 1)
        self.assertEqual(report.lost_addends, 1)
        self.assertEqual(report.result, 0)
        self.assertEqual(report.describe()["absolute_dot_error"], 1)
        self.assertEqual(dot([2**-100], [2**-100]).zeroed_products, 1)
        self.assertIsNone(dot([1, -1], [1, 1]).condition)
        for a, b, outcome in ((-np.inf, 3., "-inf"), (np.nan, 1., "nan"),
                              (2.**100, 2.**100, "+inf"), (0., np.inf, "nan")):
            report = dot([a], [b])
            details = decode_json(encode_json(report.describe(detailed=True)))
            self.assertEqual(details["rounded_dot"], outcome)
            if np.isfinite(float(a)) and np.isfinite(float(b)):
                self.assertIsNotNone(report.exact_sum)
            else:
                self.assertIsNone(report.exact_sum)

    def test_traffic(self):
        for index, product in enumerate(self.products):
            staging = ("both", "left", "right", "direct")[index % 4]
            producers = 0 if staging == "direct" else 1 + index % 2
            policy = simt.WarpPolicy(staging=staging, producers=producers)
            with self.subTest(index=index, staging=staging):
                program = simt.lower(product, 24, policy, max_blocks=2)
                report = balance(program)
                events = list(requests(program))
                counts = Counts.measure(program)
                self.assertEqual(len(events), counts.global_groups + counts.local)
                self.assertTrue(analyze(program).complete)
                for warp in report.warps:
                    items = [req for req in events if req.warp == warp.warp]
                    local = [item for item in items if item.local]
                    external = [item for item in items if not item.local]
                    self.assertEqual(warp.reads, sum(r.active for r in external if r.reading))
                    self.assertEqual(warp.bytes, sum(r.width * r.active for r in external))
                    self.assertEqual(warp.local_passes, sum(len(r.service().passes) for r in local))
                    self.assertEqual(warp.stores.active_scalars,
                                     sum(r.active for r in external if not r.reading))
                if program.grid.tiles > 1:
                    self.assertFalse(analyze(program, scope=Range(0, 1), local=False).complete)
                with self.assertRaisesRegex(InvalidIR, "limit"):
                    requests(program, scope=Range(limit=1))
                with self.assertRaises(InvalidIR):
                    replace(report, persistent_rounds=0).verify(program)
        high = simt.lower(specimen(m=2048, n=2048, k=64), 32)
        self.assertEqual(balance(high).describe()["spread"]["useful_macs"]["total"], 2048**2 * 64)
        with self.assertRaisesRegex(InvalidIR, "limit"):
            requests(high)
        bases = Addresses.dense(high)
        with self.assertRaises(InvalidIR):
            requests(high, bases=replace(bases, a=bases.a + 1), scope=Range(count=1))

    def test_overflow(self):
        graph, inputs = overflow()
        policy = simt.WarpPolicy(staging="left", producers=1)
        plan = rv64.lower(graph, rv64.Options(wmma=policy))
        program = plan.stages[0].wmma
        with self.assertRaisesRegex(ArithmeticFault, "bias overflows"):
            replay(program, inputs)
        fault = DeviceFault(1, "y", 8, 8, Fault.INTEGER_OVERFLOW)
        with self.assertRaisesRegex(InvalidIR, "fully masked"):
            fault.cooperative_item(plan)
        item, _ = program.grid.owner({"m": 4, "n": 2})
        current = replace(fault, item=item.item, thread=item.grid_thread)
        self.assertEqual(current.cooperative_item(plan), item)
        with self.assertRaisesRegex(InvalidIR, "unexpected"):
            replace(current, code=Fault.DIVISION_BY_ZERO).cooperative_item(plan)
        inputs["bias"] = Tensor.splat(inputs["bias"].type, 3)
        recovered = replay(program, inputs)
        self.assertEqual(recovered.output, Tensor.splat(graph.types["y"], 1))
