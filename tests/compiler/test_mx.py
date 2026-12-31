# SPDX-License-Identifier: Apache-2.0
"""Scaled matrix encoding, operand ownership, pipeline and traffic invariants."""

from collections import Counter
from dataclasses import replace
import json
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, lowp, mx, rv64, simt
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.audit import Inventory, Site, category
from aigpu_cc.rv64.experiment import Design, select, sweep
from aigpu_cc.rv64x.matrix import Role
from aigpu_cc.tile import Traversal
from aigpu_cc.tile.locality import CacheModel
from aigpu_cc.tile.trace import Direction, Operand, Range


FORMATS = ("mxfp8", "mxbf8", "mxfp4", "nvfp4")


def add_product(b, inputs, name, kind, m, n, k, *, seed=137, batch_a=(), batch_b=(),
                transpose_a=False, transpose_b=False, column=(False,)*4, right_kind=None):
    rng = np.random.default_rng(seed)
    a = rng.standard_normal((*batch_a, m, k))
    w = rng.standard_normal((*batch_b, n, k))

    def encode(data, last, fmt):
        x = data if last else data.swapaxes(-1, -2)
        packed = lowp.pack(Tensor.from_array(x, dtype="fp32"), fmt, axis=-1 if last else -2)
        return packed.values.array(), packed.scales.array()

    right_kind = right_kind or kind
    parts = (*encode(a, not transpose_a, kind), *encode(w, transpose_b, right_kind))
    args = []
    for label, array, transposed in zip(("a", "sa", "b", "sb"), parts, column, strict=True):
        key = f"{name}_{label}"
        t = Tensor.from_array(array, dtype="u8", layout="column" if transposed else "row")
        inputs[key] = t
        args.append(b.input(key, t.type))
    return b.op("dot_scaled", *args, length=k, name=name, lhs_format=kind,
                rhs_format=right_kind, transpose_a=transpose_a, transpose_b=transpose_b)


def example(kind="mxfp8", m=3, n=5, k=35, **options):
    b = Builder("example")
    inputs = {}
    result = add_product(b, inputs, "out", kind, m, n, k, **options)
    return b.finish(result), inputs


def inventory():
    b = Builder("matrix_inventory")
    inputs = {}
    outputs = []
    for i, kind in enumerate(FORMATS):
        outputs.append(add_product(b, inputs, kind, kind, 9, 11, 67, seed=2026+i,
                                   batch_a=(2, 1) if i == 0 else (),
                                   batch_b=(1, 2) if i == 0 else (),
                                   transpose_a=bool(i & 1), transpose_b=bool(i & 2),
                                   column=(i % 2 == 0, i < 2, i < 2, i % 2 == 0)))
    return b.finish(*outputs), inputs


def policy(mode="both", rows=1, cols=2, producers=1, slots=2, traversal=Traversal()):
    rectangle = simt.Rectangle(rows, cols)
    selected = simt.WarpPolicy(rectangle, traversal, mode, slots, producers=producers)
    return rv64.Options(mx=selected, block=8*(rows*cols+producers), max_blocks=1)


def direct():
    return policy("direct", 1, 1, 0, 1)


def compiled(graph, options=None):
    return rv64.lower(graph, options or policy()).stages[0].mx


class Encoding(unittest.TestCase):
    def test_raw_words(self):
        for code, kind in enumerate(FORMATS, start=8):
            op = mx.Instruction(kind)
            self.assertEqual(op.word, 0x0400000b | code << 15)
            self.assertEqual(op, mx.Instruction.from_code(code))
            self.assertEqual(op.depth * op.format.bits, 256)
            self.assertEqual(op.factors*op.format.group, op.depth)
            left = mx.Load(op, Role.A, 9)
            right = mx.Load(op, Role.B, 13)
            self.assertEqual(left.word, (code << 20) | 0x0404a80b)
            self.assertEqual(right.word, (code << 20) | 0x0406a88b)
            sequence = mx.Sequence(op, left, right)
            self.assertEqual(sequence, mx.Sequence.decode(*sequence.words))
            self.assertEqual(category(op.word), "wmma")
            self.assertEqual(category(right.word), "scale_load")
            detail = mx.decode(sequence.words, expansion=True)
            self.assertEqual(detail["matrix"]["input"], kind)
            self.assertEqual(len(detail["micro_ops"]), 32)
            self.assertEqual({op["stop_k"] for op in detail["micro_ops"]},
                             {op.depth * i // 4 for i in range(1, 5)})
            self.assertEqual(mx.decode((right.word,)), right.describe())
            for malformed in ((), sequence.words[:2], sequence.words[::-1], (0,), (op.word ^ 128,),
                              (left.word ^ 256,), (right.word ^ 1 << 31,), (op.word ^ (1 << 24),)):
                with self.assertRaises(InvalidIR):
                    mx.decode(malformed)
            with self.assertRaises(InvalidIR):
                mx.Sequence(op, left, replace(right, base=left.base))
            with self.assertRaises(InvalidIR):
                mx.decode((right.word,), expansion=True)

    def test_link_audit(self):
        op = mx.Instruction("mxfp4")
        a = mx.Load(op, Role.A, 15)
        b = mx.Load(op, Role.B, 16)
        inventory = Inventory("program", (("scale_load", 2), ("wmma", 1)), 0, 0, 0, 0, 0,
                              (Site(24, op),), (), (Site(16, a), Site(20, b)))
        inventory.check_matrix(op)
        self.assertEqual(inventory.describe()["scale_sites"][1]["pc"], 20)
        for changed in (
            replace(inventory, scale_sites=()),
            replace(inventory, matrix_sites=()),
            replace(inventory, scale_sites=(Site(12, a), Site(20, b))),
            replace(inventory, scale_sites=(Site(16, b), Site(20, a))),
            replace(inventory, scale_sites=(Site(16, a), Site(20, replace(b, base=15)))),
            replace(inventory, mix=(("scale_load", 1), ("wmma", 1))),
        ):
            with self.assertRaises(InvalidIR):
                changed.check_matrix(op)
        with self.assertRaises(InvalidIR):
            inventory.check_matrix(None)
        with self.assertRaises(InvalidIR):
            inventory.check_matrix(mx.Instruction("nvfp4"))

    def test_capability_and_layout(self):
        for kind in FORMATS:
            for a in (True, False):
                graph, _ = example(kind, transpose_a=a, transpose_b=not a)
                options = policy()
                plan = rv64.lower(graph, options)
                program = plan.stages[0].mx
                self.assertEqual(rv64.Options.parse(json.loads(json.dumps(options.describe()))), options)
                self.assertEqual(plan.describe()["backend"], "mx")
                code = rv64.emit_source(plan).decode()
                self.assertIn(program.instruction.capability, code)
                self.assertIn("VX_CFG_TCU_TYPE_TFR", code)
                self.assertIn("VX_CFG_TCU_MX_ENABLE", code)
                self.assertIn(program.instruction.asm, code)
                self.assertEqual(code.count(".insn r 11, 2, 2"), 2)
                self.assertEqual(program.storage.local_bytes, plan.stages[0].local_bytes)
                self.assertIn("tcu_ld.mx x17", mx.listing(program))
                self.assertIn("masked_store.finite", mx.listing(program))

    def test_unavailable_and_heterogeneous(self):
        for left, right in (("mxfp6_e2m3", None), ("mxfp6_e3m2", None),
                            ("mxfp4", "nvfp4"), ("mxfp8", "mxbf8")):
            graph, _ = example(left, right_kind=right)
            self.assertIsNone(rv64.lower(graph).stages[0].mx)
            with self.assertRaises(InvalidIR):
                rv64.lower(graph, direct())
        with self.assertRaises(InvalidIR):
            rv64.Options(mx=True)
        with self.assertRaises(InvalidIR):
            rv64.Options(mx=simt.WarpPolicy(), block=5)
        with self.assertRaises(InvalidIR):
            mx.Load(mx.Instruction("nvfp4"), Role.C, 3)

    def test_search_and_admission(self):
        graph, _ = example()
        choices = rv64.Options(block=16, mx=simt.WarpPolicy())
        program = compiled(graph, choices)
        self.assertEqual(len(program.trials), 8)
        chosen = min(program.trials, key=lambda t: t.rank)
        self.assertEqual(chosen.score, program.cost.score)
        self.assertEqual(chosen.staging, program.storage.staging)
        constrained = replace(choices, mx=simt.WarpPolicy(shared_limit=96))
        direct_program = compiled(graph, constrained)
        self.assertEqual(direct_program.storage.staging, simt.Staging.DIRECT)
        self.assertEqual(sum(t.rejection is None for t in direct_program.trials), 2)
        for options in (replace(choices, max_work=1), replace(choices, mx=simt.WarpPolicy(shared_limit=95)),
                        replace(choices, mx=simt.WarpPolicy(min_resident=8))):
            with self.assertRaises(CapacityError):
                rv64.lower(graph, options)
        choices = sweep(choices, widths=(8, 16), staging=("left", "both"), slots=(1, 2))
        self.assertEqual(len(choices), 8)
        self.assertTrue(all(item.mx and not item.wmma for item in choices))
        design = Design(graph, choices)
        selection = select(design)
        self.assertEqual(len(selection.predictions), 8)
        self.assertTrue(all(item.products == 1 for item in selection.predictions))


class Ownership(unittest.TestCase):
    def test_access_sensitive_assignment(self):
        # B in columns of stride eight requires four byte gathers, so
        # joining the two producer warps beats a symmetric 1+1 split.
        options = policy("both", 1, 1, 2)
        gathered = compiled(example("mxfp8", 8, 8, 32)[0], options).storage
        joined, split = gathered.assignment.trials
        self.assertEqual(joined.demand, split.demand)
        self.assertEqual((joined.critical, split.critical), (48, 54))
        self.assertEqual(gathered.assignment.selected, joined)
        self.assertEqual(sum(item.gathered_groups for item in joined.per_warp), 8)
        self.assertEqual(sum(item.validations for item in joined.per_warp), 16)
        self.assertEqual(sum(item.scale_groups for item in joined.per_warp), 2)
        self.assertEqual(joined.idle, 12)
        with self.assertRaises(InvalidIR):
            replace(gathered.assignment, selected=split).verify(gathered.left, gathered.right)
        graph, _ = example("mxfp8", 8, 8, 32, transpose_b=True)
        dense = compiled(graph, options).storage
        joined, split = dense.assignment.trials
        self.assertEqual((joined.critical, split.critical), (36, 30))
        self.assertEqual(dense.assignment.selected, split)
        self.assertEqual(sum(item.aligned_groups for item in split.per_warp), 16)
        self.assertEqual(split.idle, 0)
        self.assertEqual(split.lengths, (1, 1))

    def test_schedule(self):
        for slots in (1, 2):
            p = compiled(example(k=141)[0], policy(slots=slots))
            pipeline = p.pipeline
            events = tuple(pipeline.events())
            self.assertEqual([event.ordinal for event in events], list(range(len(events))))
            self.assertEqual([event.step for event in events if event.operation.action is mx.Action.ISSUE],
                             list(range(pipeline.steps)))
            self.assertEqual(pipeline.barriers, 10 if slots == 1 else 6)
            self.assertEqual(p.cost.barriers, p.grid.tiles*pipeline.barriers)
            for i in range(pipeline.steps):
                portion = tuple(pipeline.events(i, 1))
                self.assertEqual(tuple(events[v.ordinal] for v in portion), portion)
                self.assertTrue(all(v.slot == v.step % slots for v in portion))
            with self.assertRaises(InvalidIR):
                replace(pipeline, loop=pipeline.loop[:-1]).verify()
            fence = pipeline.loop[-1]
            wrong = replace(fence, group=p.storage.workers.consumers)
            with self.assertRaises(InvalidIR):
                replace(pipeline, loop=(*pipeline.loop[:-1], wrong)).verify()
            with self.assertRaises(InvalidIR):
                replace(p, cost=replace(p.cost, barriers=p.cost.barriers+1))

    def test_asymmetric_teams_and_tasks(self):
        graph, _ = example("nvfp4", m=9, n=3, k=65)
        program = compiled(graph, policy("left", 1, 1, 6))
        team = program.storage.workers
        self.assertTrue(all(team.warp(w).packed_words for w in range(1, 7)))
        output = set()
        for item in range(program.grid.items):
            task = mx.Task.decode(program, item)
            self.assertEqual(task.grid_thread, item % program.grid.block_size)
            if task.consumer:
                for value in task.destinations:
                    self.assertEqual(program.grid.owner(value.coordinates), value)
                    output.add(value.output_byte)
            else:
                self.assertTrue(task.copies_left or task.copies_right)
                self.assertFalse(task.destinations)
        self.assertEqual(output, set(range(0, program.cost.output_bytes, 4)))

    def test_logical_routes_and_local_roundtrip(self):
        graph, operands = inventory()
        plan = rv64.lower(graph, policy(traversal=Traversal("snake")))
        for stage in plan.stages:
            program = stage.mx
            kind = program.instruction.format
            last = tuple(x-1 for x in stage.operation.type.shape)
            for index in ((0,)*len(last), last):
                owner = program.grid.owner(index)
                for k in sorted({0, 1, 7, 8, 15, 16, 31, 32, 64, 66}):
                    route = mx.explain(program, index, k)
                    self.assertEqual(route.owner, owner)
                    window = mx.Window(program, owner.tile, route.step)
                    for source in (route.left, route.right):
                        p = program.product.operand(source.operand)
                        data = operands[stage.operation.inputs[p.port]]
                        scales = operands[stage.operation.inputs[p.port+1]]
                        loc = p.blocks.locate(source.logical_index, values=data.type, scales=scales.type)
                        self.assertEqual((source.data_byte, source.bit, source.scale_byte),
                                         (loc.byte, loc.bit, loc.scale))
                        self.assertEqual(source.bit, (k*kind.bits)%8)
                        reg = window.register(p.role, owner.warp, source.lane, source.register)
                        self.assertEqual(window.local(source.data_writer.offset+3), reg)
                        meta = window.local(source.metadata_writer.offset)
                        self.assertEqual(meta.bytes[source.scale_in_metadata%4], loc.scale)
                        self.assertTrue(meta.metadata)
            with self.assertRaises(InvalidIR):
                mx.explain(program, last, 67)
            with self.assertRaises(InvalidIR):
                mx.Window(program, 0, 0).local(program.storage.stride)

    def test_direct_and_packed(self):
        graph, _ = example("mxfp4", m=5, n=4, k=64, transpose_b=True)
        program = compiled(graph, direct())
        self.assertTrue(program.product.left.whole_words)
        self.assertTrue(program.product.right.whole_words)
        self.assertEqual(program.storage.local_bytes, 64)
        window = mx.Window(program, 0, 0)
        with self.assertRaises(InvalidIR):
            program.storage.left.data_slot(0, 0)
        with self.assertRaises(InvalidIR):
            window.copy(Role.A, 8)
        route = mx.explain(program, (4, 3), 63)
        self.assertIsNone(route.left.data_writer)
        self.assertIsNone(route.right.data_writer)
        self.assertEqual(route.left.bit_in_register, 28)
        self.assertEqual(route.left.scale_in_metadata, 9)
        self.assertEqual(route.right.scale_in_metadata, 7)
        self.assertEqual(window.metadata(Role.A, 7).bytes, (None,)*4)


class Traffic(unittest.TestCase):
    def test_weighted_masks_and_byte_classes(self):
        for mode, selected in (("direct", direct()), ("left", policy("left")), ("right", policy("right")),
                               ("both", policy("both", rows=2, cols=1))):
            graph, _ = example("nvfp4", 9, 10, 65, batch_a=(2, 1), batch_b=(2,), transpose_b=True)
            p = compiled(graph, selected)
            report = mx.analyze(p, model=CacheModel(sets=2, ways=1, write_allocate=True))
            self.assertEqual(p.storage.staging.value, mode)
            self.assertTrue(report.complete)
            self.assertEqual((report.read_bytes, report.write_bytes), (p.cost.input_bytes, p.cost.output_bytes))
            self.assertTrue(report.cache.evictions)
            self.assertEqual(sum(row.passes for row in report.local), p.cost.local_requests)
            operands = {item.operand: item for item in report.globals}
            self.assertEqual(operands[Operand.SCALE_A].lane_bytes, p.cost.left.source_scale_bytes)
            self.assertEqual(operands[Operand.VALIDATE_B].lane_bytes, p.cost.right.validation_scale_bytes)
            self.assertEqual(operands[Operand.VALIDATE_B].requests, operands[Operand.B].requests//4)
            exact = Counter()
            for request in mx.requests(p):
                exact[request.warp, request.operand, request.direction, request.lane_mask] += 1
            estimated = Counter()
            for request, count in mx.representatives(p):
                estimated[request.warp, request.operand, request.direction, request.lane_mask] += count
            self.assertEqual(exact, estimated)
            summary = mx.balance(p)
            self.assertEqual(sum(w.useful_products for w in summary.warps), 9*10*65*4)
            self.assertEqual(summary.rounds, p.grid.tiles)
            self.assertLess(summary.samples, sum(exact.values()))

    def test_boundaries(self):
        p = compiled(example("mxbf8", 9, 8, 32, transpose_b=True)[0], direct())
        addresses = mx.Addresses.dense(p)
        counts = mx.Counts.measure(p)
        partial = Range(first=1, count=1, limit=counts.global_groups)
        records = tuple(mx.requests(p, scope=partial, local=False))
        self.assertEqual(len(records), counts.global_groups)
        self.assertTrue(all(record.tile == 1 and not record.local for record in records))
        self.assertTrue(any(r.width == 4 and r.direction is Direction.FETCH for r in records))
        self.assertFalse(mx.analyze(p, scope=partial, local=False).complete)
        with self.assertRaises(InvalidIR):
            mx.requests(p, scope=partial)
        with self.assertRaises(InvalidIR):
            mx.requests(p, bases=replace(addresses, a=1))
        with self.assertRaises(InvalidIR):
            mx.Addresses.bind(p, {})
        with self.assertRaises(InvalidIR):
            mx.analyze(p, scope=Range(first=2))

    def test_grid_size_independent_work(self):
        graph, _ = example("mxfp8", m=1, n=1, k=32)
        b = Builder()
        args = [b.input(arg.name, (4096, *arg.type.shape), arg.type.dtype) for arg in graph.inputs]
        result = b.op("dot_scaled", *args, length=32, lhs_format="mxfp8", rhs_format="mxfp8")
        product = compiled(b.finish(result), direct())
        with self.assertRaises(InvalidIR):
            mx.requests(product)
        summary = mx.balance(product)
        counts = mx.Counts.measure(product)
        self.assertEqual(summary.samples, counts.global_groups+counts.local)
        self.assertEqual(summary.warps[0].useful_products, 4096*32)


class InputScan(unittest.TestCase):
    def test_inventory_physical_counts(self):
        graph, arguments = inventory()
        plan = rv64.lower(graph, policy())
        for stage in plan.stages:
            operands = {key: arguments[key] for key in stage.operation.inputs}
            report = mx.preflight(stage.mx, operands)
            report.require()
            batches = 2 if stage.operation.name == "mxfp8" else 1
            self.assertEqual(report.left.source_elements, batches*9*67)
            self.assertEqual(report.right.source_elements, batches*11*67)
            self.assertTrue(report.valid)
            self.assertEqual(sum(report.right.scales), operands[report.right.scale_name].type.numel)
            with self.assertRaises(InvalidIR):
                mx.preflight(stage.mx, arguments)

    def test_defects_and_column_offsets(self):
        graph, args = example("nvfp4", m=2, n=1, k=65539, transpose_a=True, column=(True, True, True, True))
        program = compiled(graph, direct())
        plane = program.product.left
        scales = bytearray(args["out_sa"].data)
        for row in range(2):
            scales[plane.scale_offset((), row, 4096)] = row + 1
            scales[plane.scale_offset((), row, 4095)] = 0
            scales[plane.scale_offset((), row, 1)] = 127
        args["out_sa"] = Tensor(plane.scales, bytes(scales))
        data = bytearray(args["out_a"].data)
        byte = plane.value_offset((), 1, 32769)
        data[byte] |= 0xf0
        args["out_a"] = Tensor(plane.values, bytes(data))
        report = mx.preflight(program, args)
        self.assertFalse(report.valid)
        self.assertTrue(report.right.valid)
        self.assertEqual(report.left.neutralized_elements, 32)
        defects = {item.reason: item for item in report.left.defects}
        self.assertEqual(defects["reserved scale"].count, 2)
        self.assertEqual(defects["unsupported subnormal scale"].count, 2)
        self.assertEqual(defects["unsupported subnormal scale"].first.k, 65536)
        bad_tail = defects["nonzero high nibble"]
        self.assertEqual(bad_tail.first.coordinates, (65538, 1))
        self.assertEqual(bad_tail.first.data_byte, byte)
        self.assertEqual(bad_tail.first.bit, 4)
        self.assertEqual(bad_tail.first.raw_byte, data[byte])
        self.assertEqual(bad_tail.first.scale, 2)
        with self.assertRaisesRegex(ArithmeticError, "out_sa byte"):
            report.require()

    def test_fp8_exponent(self):
        for kind in ("mxfp8", "mxbf8"):
            graph, args = example(kind, m=1, n=1, k=3)
            args["out_a"] = Tensor(args["out_a"].type, bytes([0, 255, 0x78 if kind == "mxfp8" else 0x7b]))
            args["out_sa"] = Tensor(args["out_sa"].type, bytes([254]))
            report = mx.preflight(compiled(graph, direct()), args)
            reserved, overflow = report.left.defects
            self.assertEqual((reserved.first.k, reserved.count), (1, 1))
            self.assertEqual((overflow.first.k, overflow.count), (2, 1))
            self.assertEqual(overflow.reason, "scaled element exceeds FP32")
            self.assertEqual(reserved.reason, "reserved element")
