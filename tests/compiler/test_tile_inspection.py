# SPDX-License-Identifier: Apache-2.0
"""Cross-check scalar replay, operand routes, cache estimates and tuning preflight."""

from dataclasses import replace
import unittest

import numpy as np

from aigpu_cc import InvalidIR, rv64, tile
from aigpu_cc.ir import ArithmeticFault
from aigpu_cc.reference import evaluate
from aigpu_cc.rv64.experiment import Budget, Design, select, sweep
from aigpu_cc.rv64.tune import Measurement, Sample, median_twice
from aigpu_cc.tile.interpreter import ReplayLimits, replay, replay_tile
from aigpu_cc.tile.locality import CacheModel, analyze, compare_orders, reorder
from aigpu_cc.tile.routes import ThreadItem, TileRoutes, explain, thread_items
from aigpu_cc.tile.trace import Addresses, Direction, Operand, Range, requests
from test_rv64 import projection
from test_tile import overflow, specimen, suite


def program():
    policy = tile.TilePolicy(tile.Shape(2, 1, 2, 1, 3), tile.Traversal("grouped", 2), slots=2)
    return tile.lower(specimen(), 16, policy, max_blocks=3)


class MappingTests(unittest.TestCase):
    def test_completion_mapping(self):
        p = program()
        candidates = []
        for tid in range(p.candidate.geometry.grid_size * p.shape.threads):
            for item in thread_items(p, tid):
                self.assertEqual(item.grid_thread, tid)
                self.assertEqual(item.thread, tid % p.shape.threads)
                self.assertEqual(item.ordinal, tid + item.round * p.shape.threads * 3)
                candidates.extend(s.output_byte for s in item.destinations)
        self.assertEqual(sorted(candidates), list(range(0, 9 * 11 * 4, 4)))
        with self.assertRaises(InvalidIR):
            ThreadItem.decode(p, p.candidate.grid.thread_items)

    def test_invalid_fault(self):
        from aigpu_cc.rv64.metrics import DeviceFault

        graph, _ = overflow()
        policy = tile.TilePolicy(shape=tile.Shape(1, 1, 2, 1, 1))
        plan = rv64.lower(graph, rv64.Options(block=8, max_blocks=1, tiling=policy))
        fault = DeviceFault(1, "y", 18, 2, rv64.Fault.INTEGER_OVERFLOW)
        self.assertEqual(fault.cooperative_item(plan).destinations[0].bias_byte, 56)
        for bad in (replace(fault, stage=0), replace(fault, thread=1), replace(fault, name="z"),
                    replace(fault, item=19, thread=3), replace(fault, code=rv64.Fault.UNORDERED)):
            with self.assertRaises(InvalidIR):
                bad.cooperative_item(plan)

    def test_recovery(self):
        p = program()
        all_bytes = []
        for index in range(p.candidate.grid.tiles):
            routes = TileRoutes(p, index)
            self.assertEqual(index, routes.round * 3 + routes.block)
            for step in range(p.candidate.grid.depth.count):
                occupied = set()
                for side in (tile.Side.LEFT, tile.Side.RIGHT):
                    for x in routes.transfers(side, step):
                        self.assertEqual(x, routes.source_of(x.local_byte, step))
                        self.assertIsNone(routes.source_of(x.local_byte, 1 - step))
                        self.assertNotIn(x.local_byte, occupied)
                        self.assertEqual(x.warp * 8 + x.lane, x.thread)
                        occupied.add(x.local_byte)
                self.assertEqual(len(occupied), 36)
                slot = routes.describe(step)
                self.assertEqual(slot["slot"], step)
            all_bytes.extend(s.output_byte for s in routes.stores() if not s.masked)
        self.assertEqual(sorted(all_bytes), list(range(0, 9 * 11 * 4, 4)))
        with self.assertRaisesRegex(InvalidIR, "aligned"):
            TileRoutes(p, 0).source_of(5, 0)

    def test_batched_route(self):
        graph, _ = suite()
        policy = tile.TilePolicy(tile.Shape(1, 1, 1, 2, 3), slots=2)
        product = tile.Contraction.from_graph(graph, "out1")
        p = tile.lower(product, 8, policy, max_blocks=2)
        point = {"b0": 1, "b1": 1, "m": 2, "n": 8}
        route = explain(p, point)
        self.assertEqual(route.output.batch, 3)
        self.assertEqual(route.lane, 0)
        self.assertEqual(route.warp, 0)
        self.assertEqual(route.target.owner.column_slot, 1)
        self.assertEqual(route.target.bias_byte, 20)
        self.assertEqual(route.target.output_byte, (4 * 3 * 9 - 1) * 4)
        self.assertEqual([entry.slot for entry in route.terms], [0, 0, 0, 1, 1])
        for ordinal, item in enumerate(route.terms):
            self.assertEqual(item.left.global_byte, 15 + 2 + ordinal * 3)
            self.assertEqual(item.right.global_byte, 45 + ordinal + 8 * 5)
        self.assertEqual(explain(p, point, start=2, count=2).terms, route.terms[2:4])
        self.assertEqual(route.describe()["lane"], 0)
        with self.assertRaises(InvalidIR):
            explain(p, point, limit=4)
        with self.assertRaises(InvalidIR):
            explain(p, {**point, "n": 9})

    def test_replay(self):
        graph, supplied = suite()
        reference = evaluate(graph, supplied)
        for shape, order, slots, layout in (
                (tile.Shape(2, 1, 2, 1, 3), tile.Traversal("grouped", 2), 2, "auto"),
                (tile.Shape(1, 2, 3, 1, 4), tile.Traversal("snake"), 1, "linear")):
            policy = tile.TilePolicy(shape, order, layout=layout, slots=slots)
            plan = rv64.lower(graph, rv64.Options(tiling=policy, max_blocks=2))
            for stage in plan.stages:
                node = stage.operation
                inputs = {n: supplied[n] for n in node.inputs}
                item = replay(stage.tile, inputs)
                expected = reference[node.name]
                data = rv64.compare_tensor(node.name, expected, item.values, rv64.Tolerance(2e-5, 1e-6))
                self.assertTrue(data.passed, data)
                self.assertEqual(item.stats.tiles, stage.tile.candidate.grid.tiles)
                self.assertEqual(item.stats.useful_macs, stage.tile.product.macs)
                last = replay_tile(stage.tile, item.stats.tiles - 1, inputs)
                split = expected.array().reshape(-1, *node.type.shape[-2:])
                region = last.output
                np.testing.assert_allclose(last.values.array(),
                                           split[region.batch, region.row:region.row + region.height,
                                                 region.column:region.column + region.width],
                                           atol=1e-6, rtol=2e-5)

    def test_faults_and_limits(self):
        graph, supplied = overflow()
        policy = tile.TilePolicy(shape=tile.Shape(1, 1, 2, 1, 1))
        p = tile.lower(tile.Contraction.from_graph(graph, "y"), 8, policy)
        self.assertEqual(replay_tile(p, 0, supplied).values.data, bytes(24))
        with self.assertRaisesRegex(ArithmeticFault, "output byte 56"):
            replay(p, supplied)
        with self.assertRaisesRegex(InvalidIR, "work"):
            replay(p, supplied, limits=ReplayLimits(max_work=2))
        with self.assertRaisesRegex(InvalidIR, "fragment"):
            replay(p, supplied, limits=ReplayLimits(max_outputs=47))
        with self.assertRaisesRegex(InvalidIR, "reduction"):
            replay(p, supplied, limits=ReplayLimits(max_steps=1))
        with self.assertRaisesRegex(InvalidIR, "operand names"):
            replay(p, {})
        with self.assertRaisesRegex(InvalidIR, "expected"):
            replay(p, {**supplied, "x": supplied["w"]})


class TrafficTests(unittest.TestCase):
    def test_stream_matches_routes(self):
        p = program()
        bases = Addresses.dense(p)
        ops = list(requests(p, bases=bases))
        self.assertEqual([op for op in ops if not op.local], list(requests(p, local=False)))
        self.assertEqual(ops[0].operand, Operand.A)
        self.assertEqual(ops[0].direction, Direction.FETCH)
        self.assertEqual(ops[1].direction, Direction.FILL)
        self.assertEqual(ops[1].lane_mask, 255)
        for index in range(p.candidate.grid.tiles):
            routes = TileRoutes(p, index)
            for step in range(p.candidate.grid.depth.count):
                for side, name, base in (
                        (tile.Side.LEFT, Operand.A, bases.a), (tile.Side.RIGHT, Operand.B, bases.b)):
                    pairs = [op for op in ops if op.tile == index and op.step == step and op.operand == name]
                    fills = [b for op in pairs if op.direction == Direction.FILL for b in op.addresses
                             if b is not None]
                    fetches = [b for op in pairs if op.direction == Direction.FETCH for b in op.addresses
                               if b is not None]
                    transfers = tuple(routes.transfers(side, step))
                    self.assertEqual(fills, [t.local_byte for t in transfers])
                    self.assertEqual(fetches, [base + t.global_byte for t in transfers if not t.masked])
        global_load = ops[0]
        self.assertEqual(global_load.cache_lines(), (0,))
        self.assertEqual(global_load.useful_bytes, 8)
        self.assertEqual(global_load.describe()["cache_lines"], (0,))
        self.assertEqual(ops[1].describe()["banks"]["transactions"], 8)
        with self.assertRaises(InvalidIR):
            global_load.service()
        with self.assertRaises(InvalidIR):
            ops[1].cache_lines()
        with self.assertRaises(InvalidIR):
            list(requests(p, scope=Range(limit=len(ops) - 1)))
        with self.assertRaises(InvalidIR):
            list(requests(p, bases=replace(bases, result=1)))

    def test_cache_and_bank_summaries(self):
        p = program()
        result = analyze(p)
        self.assertTrue(result.complete)
        self.assertEqual(result.read_bytes, p.candidate.geometry.read_bytes)
        self.assertEqual(result.write_bytes, 9 * 11 * 4)
        self.assertEqual(result.read_misses, 2)
        self.assertEqual(result.cache.allocations, 2)
        self.assertEqual(result.cache.evictions, 0)
        self.assertTrue(all(r.replays == 0 for r in result.local))
        self.assertGreater(result.local[1].merged, 0)
        self.assertGreater(result.line_requests, result.read_misses)
        self.assertEqual(result.describe()["estimated_read_miss_bytes"], 128)
        conflict = analyze(p, model=CacheModel(1, 1, 16, True))
        self.assertGreater(conflict.read_misses, result.read_misses)
        self.assertEqual(conflict.cache.evictions, conflict.cache.allocations - 1)
        partial = analyze(p, scope=Range(first=2, count=1))
        self.assertFalse(partial.complete)
        self.assertEqual(partial.first, 2)
        self.assertEqual(partial.count, 1)
        self.assertEqual(partial.model.capacity, 16384)

    def test_order_comparison(self):
        p = program()
        orders = tuple(tile.Traversal(s) for s in ("snake", "column", "row"))
        metrics = compare_orders(p, orders, model=CacheModel(3, 1, 16))
        self.assertEqual({s.traversal for s in metrics}, set(orders))
        self.assertEqual([s.read_misses for s in metrics], sorted(s.read_misses for s in metrics))
        self.assertTrue(all(not s.local and s.complete for s in metrics))
        for report in metrics:
            other = reorder(p, report.traversal)
            self.assertEqual(analyze(other, model=report.model, local=False), report)
        with self.assertRaisesRegex(InvalidIR, "requires"):
            compare_orders(p, orders, max_requests=16)
        with self.assertRaisesRegex(InvalidIR, "distinct"):
            compare_orders(p, (orders[0], orders[0]))
        with self.assertRaises(InvalidIR):
            CacheModel(line_bytes=27)
        with self.assertRaises(InvalidIR):
            CacheModel(sets=65536, ways=64)

    def test_shared_operand(self):
        graph, _ = suite()
        p = tile.lower(tile.Contraction.from_graph(graph, "square"), 8)
        bases = Addresses.dense(p)
        self.assertEqual(bases.a, bases.b)
        self.assertEqual(analyze(p).read_misses, 1)
        with self.assertRaisesRegex(InvalidIR, "two different"):
            analyze(p, bases=replace(bases, b=64))
        with self.assertRaisesRegex(InvalidIR, "missing"):
            Addresses.bind(p, {})


class TuningTests(unittest.TestCase):
    def test_preflight(self):
        graph, _ = projection()
        options = rv64.Options(tiling=tile.TilePolicy())
        candidates = sweep(options, widths=(8, 16), grids=(1, 2, 32), slots=(1, 2))
        self.assertEqual(len(candidates), 12)
        design = Design(graph, candidates, Budget(compile_count=3, repetitions=2))
        result = select(design)
        self.assertEqual(len(result.measure), 3)
        self.assertEqual(len(result.rejected), 9)
        self.assertEqual(result.invocations, 6)
        self.assertEqual(result.describe()["design_sha256"], design.digest())
        self.assertIn("compile limit", [r.reason for r in result.rejected])
        all_legal = select(replace(design, budget=Budget(compile_count=12)))
        self.assertTrue(any("identical" in r.reason for r in all_legal.rejected))
        for budget in (Budget(work=1), Budget(arena_bytes=4)):
            empty = select(Design(graph, (options,), budget))
            self.assertFalse(empty.measure)
            self.assertIn("aggregate", empty.rejected[0].reason)
        no_shared = replace(options, tiling=tile.TilePolicy(shared_limit=64))
        illegal = select(Design(graph, (no_shared,)))
        self.assertIn("capacity", illegal.rejected[0].reason)

    def test_common_contract(self):
        graph, _ = projection()
        base = rv64.Options(tiling=tile.TilePolicy())
        with self.assertRaisesRegex(InvalidIR, "cooperative"):
            Design(graph, (rv64.Options(),))
        with self.assertRaisesRegex(InvalidIR, "repeated"):
            Design(graph, (base, base))
        with self.assertRaisesRegex(InvalidIR, "only"):
            Design(graph, (base, replace(base, mode="serial")))
        with self.assertRaisesRegex(InvalidIR, "repeated"):
            sweep(base, slots=(1, 1))
        with self.assertRaisesRegex(InvalidIR, "grid of size"):
            sweep(base, widths=(8, 16), grids=tuple(range(1, 34)))
        with self.assertRaises(InvalidIR):
            Budget(compile_count=16, repetitions=17)

    def test_rank(self):
        a = Sample("a", "x", "r", 1, 1, 91, 8, 0.0, 0.0)
        b = replace(a, max_cycles=94, instructions=7)
        c = replace(a, max_cycles=93, instructions=9)
        first = Measurement(0, "m", "v", (a, b))
        other = Measurement(1, "n", "w", (replace(c, max_cycles=92), c))
        self.assertEqual(first.ranking, (185, 94, 15, 0))
        self.assertLess(other.ranking, first.ranking)
        self.assertEqual(first.describe()["cycle_range"], 3)
        self.assertEqual(median_twice((4, 9, 10)), 18)
        self.assertEqual(median_twice((1 << 63, (1 << 63) + 1)), (1 << 64) + 1)
        with self.assertRaisesRegex(InvalidIR, "nondeterministic"):
            replace(first, samples=(a, replace(a, outputs_sha256="different")))


if __name__ == "__main__":
    unittest.main()
