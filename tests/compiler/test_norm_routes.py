# SPDX-License-Identifier: Apache-2.0
"""Independent ownership checks and logical traffic against closed-form counts."""

import itertools
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, lowp, norm, rv64
from aigpu_cc.passes import CapacityError
from aigpu_cc.tile.locality import CacheModel
from aigpu_cc.tile.trace import Direction, Operand, Range
from test_norm import compile_rows, example


class Routes(unittest.TestCase):
    def check_plane(self, program):
        p = program.problem
        emitted = {}
        masks = {}
        owners = {}
        for row, feature in itertools.product(range(p.rows), range(p.width)):
            route = norm.explain(program, row, feature)
            self.assertEqual(np.ravel_multi_index(route.point, p.source.shape), row*p.width+feature)
            self.assertEqual(route.worker, program.grid.owner(row, feature))
            if route.cell:
                self.assertEqual(program.storage.lookup(route.cell.byte), route.cell)
            if p.blocks:
                loc = p.blocks.locate(route.point, scales=p.quantizers[0] if p.quantizers else None)
                self.assertEqual(loc.byte, route.stores[0].byte)
                self.assertEqual(loc.bit, route.stores[0].position)
                self.assertEqual(loc.continuation, route.stores[1].byte if len(route.stores) > 1 else None)
                if p.bundle:
                    self.assertEqual(route.scale_store.byte, loc.scale+p.bundle.scale_offset)
                    self.assertEqual(route.scale_reducer.lane, route.point[-1]%8)
                    back = norm.destination(program, route.scale_store.byte)
                    self.assertEqual(back.owner, route.scale_store.writer)
                    self.assertIn(feature, back.features)
                else:
                    self.assertEqual(loc.scale, route.sources[-1].byte)
                self.assertEqual(sum(v.bits for v in route.stores), p.blocks.format.bits)
            for field in route.stores:
                for i in range(field.size):
                    address = field.byte+i
                    back = norm.destination(program, address)
                    self.assertEqual(back.row, row)
                    self.assertEqual(back.owner, field.writer)
                    self.assertIn(feature, back.features)
                    mask = (field.mask >> (i*8)) & 255
                    emitted.setdefault(address, []).append(feature)
                    masks.setdefault(address, []).append(mask)
                    self.assertEqual(owners.setdefault(address, field.writer), field.writer)
        nbytes = p.blocks.values.nbytes if p.blocks else p.operation.type.nbytes
        self.assertEqual(len(emitted), nbytes)
        for address in range(nbytes):
            back = norm.destination(program, address)
            self.assertEqual(tuple(emitted[address]), back.features)
            self.assertEqual(tuple(masks[address]), back.masks)
            tail = p.blocks and (address+1)%p.blocks.width == 0
            self.assertEqual(sum(back.masks), p.blocks.tail_mask if tail else 255)
        if p.bundle:
            for address in range(nbytes, p.bundle.scale_offset):
                out = norm.destination(program, address)
                self.assertEqual(out.plane, "padding")
                self.assertEqual(out.owner.item, (address-nbytes)%program.grid.workers)
                self.assertEqual(out.describe()["valid_bits"], 0)

    def test_cross_bytes(self):
        for fmt, variable in itertools.product(lowp.Format, ("fixed", "dynamic")):
            with self.subTest(fmt=fmt, output=variable):
                g, _ = example(output=variable, fmt=fmt.value, shape=(2, 2, 37), axis=1, order="column")
                p = compile_rows(g, algorithm="wide", warps=2, cache="both").stages[0].norm
                self.check_plane(p)
                with self.assertRaises(InvalidIR):
                    norm.destination(p, p.problem.operation.type.nbytes)
                with self.assertRaises(InvalidIR):
                    norm.explain(p, 0, p.problem.width)

    def test_logical_layout(self):
        for output in ("float", "i8", "u8"):
            g, _ = example(output=output, shape=(3, 4, 9), kind="bf16", order="column", residual=False)
            program = compile_rows(g, cache="input").stages[0].norm
            self.check_plane(program)
            route = norm.explain(program, 10, 1)
            self.assertEqual(route.sources[0].byte, (2*36+1*4+2)*2)
            self.assertEqual(route.reducer.worker, 0)
            if output != "float":
                self.assertEqual(route.sources[-1].byte, 1)
                self.assertEqual(route.sources[-2].byte, 10*4)
                self.assertEqual(route.sources[-1].role, Operand.ZERO)

    def test_repeated_operand(self):
        b = Builder()
        x = b.input("x", (2, 3))
        y = b.op("normalize_apply", x, x, mode="rms_norm", residual=True, name="y")
        program = rv64.lower(b.finish(y)).stages[0].norm
        addresses = norm.Addresses.dense(program)
        self.assertEqual(addresses, norm.Addresses.bind(program, {"x": 0, "y": 64}))
        route = norm.explain(program, 1, 2, bases=addresses)
        self.assertEqual(route.sources[0].byte, route.sources[1].byte)
        self.assertEqual(route.describe()["stores"][0]["byte"], 84)
        for bad in (norm.Addresses((0,), 64), norm.Addresses((0, 32), 64),
                    norm.Addresses((17, 17), 64), norm.Addresses((0, 0), -4)):
            with self.assertRaises(InvalidIR):
                norm.explain(program, 1, 2, bases=bad)
        with self.assertRaises(InvalidIR):
            norm.Addresses.bind(program, {"x": 0})


class Requests(unittest.TestCase):
    def test_phases(self):
        for output, algorithm, cache in itertools.product(("float", "u8", "fixed", "dynamic"),
                                                           norm.Algorithm, norm.Cache):
            if output in ("float", "u8") and cache.after:
                continue
            with self.subTest(output=output, algorithm=algorithm, cache=cache):
                g, _ = example(output=output, shape=(3, 2, 9), axis=1,
                               kind="fp16", order="column", fmt="mxfp6_e3m2")
                plan = compile_rows(g, algorithm=algorithm, cache=cache, warps=2, block=32)
                program = plan.stages[0].norm
                bases = norm.Addresses.bind(program, {k: v.offset for k, v in plan.scheduled.plan.storage.items()})
                model = CacheModel(sets=2, ways=1, line_bytes=16, write_allocate=True)
                summary = norm.analyze(program, bases=bases, model=model)
                self.assertTrue(summary.complete)
                self.assertEqual(summary.read_bytes+summary.write_bytes, program.cost.traffic.global_bytes)
                self.assertEqual(summary.write_bytes, program.problem.operation.type.nbytes)
                stores = {}
                for req in norm.requests(program, bases=bases):
                    self.assertGreater(req.active, 0)
                    if req.direction is not Direction.WRITE:
                        continue
                    for lane, address in enumerate(req.addresses):
                        if address is None:
                            continue
                        item = req.tile*program.grid.block+req.warp*8+lane
                        for offset in range(req.width):
                            position = address+offset-bases.result
                            self.assertNotIn(position, stores)
                            stores[position] = item
                            self.assertEqual(norm.destination(program, position).owner.item, item)
                self.assertEqual(len(stores), summary.write_bytes)
                self.assertIn("estimated_read_miss_bytes", summary.describe())

    def test_chunk_limits(self):
        for n in range(1, 10):
            graph, _ = example(shape=(1, n), fmt="mxfp6_e2m3")
            p = compile_rows(graph, block=8).stages[0].norm
            norm.analyze(p)
            with self.assertRaisesRegex(CapacityError, "budget"):
                norm.analyze(p, scope=Range(limit=1))
        graph, _ = example(output="i8", mode="rms_norm")
        p = compile_rows(graph, block=8).stages[0].norm
        self.assertFalse(norm.analyze(p, scope=Range(first=1)).complete)
        with self.assertRaises(InvalidIR):
            norm.analyze(p, scope=Range(first=p.grid.tiles))

    def test_preflight(self):
        for fmt in lowp.Format:
            for size in (1, 11, 22, 33, 65):
                g, _ = example(shape=(3, size), fmt=fmt.value)
                p = compile_rows(g, block=32, cache="output", algorithm="tree", warps=2).stages[0].norm
                counts = norm.counts(p)
                self.assertEqual(counts.total, sum(1 for _ in norm.requests(p)))
                parts = [norm.counts(p, scope=Range(first=i, count=1)) for i in range(2)]
                self.assertEqual(sum(t.total for t in parts), counts.total)
                self.assertEqual(parts[1].padding, 0)
                with self.assertRaises(CapacityError):
                    next(norm.requests(p, scope=Range(limit=counts.total-1)))


if __name__ == "__main__":
    unittest.main()
