# SPDX-License-Identifier: Apache-2.0
"""Reduction ownership, independent replay, trace budgets and machine controls."""

from dataclasses import replace
import json
from struct import pack
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, fold, InvalidIR, reference, rv64, Tensor
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.experiment import Design, select, sweep
from aigpu_cc.rv64.metrics import decode_progress, DeviceFault
from aigpu_cc.rv64.mx_verify import _compare_schedule
from aigpu_cc.tile.trace import Direction, Range
from test_fold_simx import mixed, specials, statistics


def graph(kind="sum", dtype="fp32", shape=(7, 43), *, layout="row", **kwargs):
    b = Builder()
    x = b.input("x", shape, dtype, layout=layout)
    opts = {"axis": -1} if kind in fold.INDEXED else {"axes": (-1,)}
    return b.finish(b.op(kind, x, name="result", **{**opts, **kwargs}))


def plan(source, *, block=32, warps=2, chunk=2, wide=False, max_blocks=2):
    policy = fold.Policy(warps, chunk, wide)
    return rv64.lower(source, rv64.Options(fold=policy, block=block, max_blocks=max_blocks))


def program(source, **kwargs):
    return plan(source, **kwargs).stages[0].fold


def values(source, data):
    return Tensor.from_array(data, source.types["x"])


class Ownership(unittest.TestCase):
    def test_routing(self):
        source = graph(shape=(3, 2, 5, 11), layout="column", axes=(3, 0), keepdims=True)
        prog = program(source, max_blocks=1, chunk=4)
        p = prog.problem
        self.assertEqual(p.window, (3, 11))
        self.assertEqual(p.batch, (2, 5))
        self.assertEqual(p.output.shape, (1, 2, 5, 1))
        seen = set()
        g = prog.grid
        for thread in range(g.threads):
            for task in g.assignment(thread):
                self.assertEqual(task.thread, thread)
                self.assertEqual(task.count, g.visits(task.worker))
                if task.leader:
                    self.assertEqual(g.writer(task.row), task)
                for visit, position in enumerate(task.positions()):
                    route = g.route(task.row, position)
                    self.assertEqual(route.visit, visit)
                    self.assertEqual(route.task, task)
                    first, last = divmod(position, 11)
                    batch, feature = divmod(task.row, 5)
                    expected = (first, batch, feature, last)
                    self.assertEqual(route.input_index, expected)
                    self.assertEqual(p.locate(expected), (task.row, position))
                    offset = np.ravel_multi_index((first, batch, last, feature), (3, 2, 11, 5))
                    self.assertEqual(route.input_offset, offset)
                    self.assertEqual(p.output_offset(task.row), task.row)
                    self.assertNotIn(offset, seen)
                    seen.add(offset)
        self.assertEqual(seen, set(range(p.source.numel)))

    def test_topk_ownership(self):
        source = graph("topk_indices", shape=(3, 71, 5), axis=1, k=4)
        prog = program(source, max_blocks=1, warps=1, chunk=2)
        p, g = prog.problem, prog.grid
        self.assertEqual((p.width, p.rows, p.columns), (71, 15, 4))
        self.assertEqual(p.output_index(13, 1), (2, 1, 3))
        self.assertEqual(p.output_offset(13, 1), 48)
        self.assertEqual(list(g.task(2).positions()), [4, 5, 20, 21, 36, 37, 52, 53, 68, 69])
        self.assertEqual((g.waves, g.teams, g.tiles), (5, 4, 4))
        self.assertIsNone(g.task(g.items-1).row)
        self.assertFalse(g.task(g.items-g.workers).leader)
        self.assertEqual(g.task(g.items-1).count, 0)
        self.assertRaises(InvalidIR, g.task, g.items)
        self.assertRaises(InvalidIR, g.task(g.items-1).position, 0)
        self.assertRaises(InvalidIR, g.route, 15, 1)
        self.assertRaises(InvalidIR, p.output_index, 0, 4)
        self.assertRaises(InvalidIR, p.locate, (1, 2))

    def test_search_and_limits(self):
        source = graph("variance", shape=(2, 700))
        p = fold.Problem(source.nodes[0], source.types["x"])
        best = fold.Program(p, 64, fold.Policy(wide=True))
        self.assertGreater(best.grid.warps, 1)
        self.assertEqual(best.exchange.local_bytes, 64)
        self.assertEqual(best.exchange.offset(7), 56)
        self.assertRaises(InvalidIR, best.exchange.offset, 0, index=True)
        self.assertEqual(best.fence_sites, 4)
        self.assertEqual(best.butterfly_sites, 4*(3+len(best.grid.distances)))
        narrow = fold.Program(p, 64, fold.Policy(local_bytes=0))
        self.assertTrue(all(x.rejected for x in narrow.candidates[1:]))
        self.assertEqual(narrow.grid.warps, 1)
        self.assertEqual(narrow.exchange.local_bytes, 0)
        self.assertRaises(CapacityError, fold.Program, p, 64, fold.Policy(warps=2, local_bytes=31))
        self.assertRaises(CapacityError, fold.Program, p, 64, max_work=1)
        self.assertRaises(InvalidIR, fold.Program, p, 64, fold.Policy(min_width=701))
        self.assertRaises(InvalidIR, fold.Problem, source.nodes[0], source.nodes[0].type)
        self.assertRaises(InvalidIR, fold.Policy, chunk=3)
        self.assertRaises(InvalidIR, fold.Policy, chunk=64)
        self.assertRaises(InvalidIR, fold.Policy, wide=1)
        self.assertRaises(InvalidIR, rv64.Options, block=24, fold=fold.Policy(warps=2))
        self.assertRaises(InvalidIR, rv64.Options, fold={})
        self.assertEqual(fold.Policy().choices(48), (1, 2))

    def test_plan_binding(self):
        source = graph()
        selected = plan(source, wide=True)
        options = json.loads(json.dumps(selected.options.describe()))
        self.assertEqual(rv64.Options.parse(options), selected.options)
        options["fold"]["bad"] = True
        self.assertRaises(InvalidIR, rv64.Options.parse, options)
        self.assertNotIn("fold", rv64.Options().describe())
        self.assertNotEqual(rv64.lower(source).digest(), selected.digest())
        stage, = selected.stages
        for key, value in dict(block=16, grid=1, work=stage.work+1, items=33, local_bytes=64).items():
            self.assertRaises(InvalidIR, replace, stage, **{key: value})
        self.assertIn("fold_ir", stage.describe())
        with self.assertRaisesRegex(InvalidIR, "eligible"):
            rv64.lower(source, rv64.Options(fold=fold.Policy(min_width=44)))
        with self.assertRaisesRegex(InvalidIR, "FP64"):
            plan(graph("max"), wide=True)
        generated = rv64.emit_source(selected)
        self.assertIn(b"using Value = double", generated)
        self.assertIn(b"RISCV_CUSTOM0", generated)
        self.assertIn(b"__syncthreads()", generated)

    def test_design(self):
        config = rv64.Options(fold=fold.Policy(), max_blocks=3)
        choices = sweep(config, widths=(16, 32), fold_warps=(1, 2), chunks=(1, 2), wide=(False, True))
        self.assertEqual(len(choices), 16)
        selection = select(Design(graph(), choices))
        self.assertEqual(len(selection.predictions), len(choices))
        self.assertEqual(len(selection.measure), 4)
        self.assertTrue(all(p.score > 0 for p in selection.predictions))
        self.assertRaises(InvalidIR, sweep, config, chunks=(3,))
        self.assertRaises(InvalidIR, sweep, config, chunks=(1, 1))
        self.assertRaises(InvalidIR, sweep, config, slots=(1,))
        self.assertRaises(InvalidIR, sweep, config, widths=(8,), fold_warps=(2,))
        self.assertRaises(InvalidIR, sweep, config, widths=(16, 32), grids=(1, 2, 3, 4, 5, 6),
                          fold_warps=(1, 2), chunks=(1, 2), wide=(True, False))
        self.assertRaises(InvalidIR, Design, graph(), (config, replace(config, fold=fold.Policy(min_width=5))))


class Replay(unittest.TestCase):
    def test_all_kinds(self):
        source, inputs = mixed()
        baseline = reference.evaluate(source, inputs)
        selected = plan(source, warps=1, block=8, chunk=2)
        replay = rv64.replay_scheduled(selected, inputs)
        self.assertEqual({s.operation.kind for s in selected.stages}, fold.SUPPORTED)
        self.assertEqual(replay.ordinary_nodes, 0)
        self.assertEqual(replay.ordered_folds, ())
        for name, output in replay.outputs.items():
            if name.endswith("_variance"):
                np.testing.assert_allclose(output.array(), baseline[name].array(), rtol=3e-6)
            else:
                self.assertEqual(output, baseline[name])
        self.assertEqual(len(replay.reductions), len(source.outputs))
        bad = replace(replay, reductions=replay.reductions[:-1])
        self.assertRaises(InvalidIR, _compare_schedule, selected, bad, replay.outputs, rv64.Tolerance())

    def test_packets(self):
        source, inputs = statistics()
        for wide in (False, True):
            selected = plan(source, block=64, warps=4, chunk=4, wide=wide)
            standard = rv64.replay_scheduled(selected, inputs)
            for stage in selected.stages:
                prefix = rv64.replay_scheduled(selected, inputs, operands=stage)
                tensor = prefix.outputs[stage.operation.inputs[0]]
                prog = stage.fold
                watch = fold.Watch(0, prog.problem.passes-1)
                for cells in (prog.grid.workers, 99):
                    result = fold.replay(prog, tensor, watch=watch, packet_cells=cells)
                    self.assertEqual(result.output, standard.outputs[stage.operation.name])
                    self.assertEqual(result.receipt.fetched, prog.cost.reads)
                    self.assertEqual(result.receipt.stored, prog.cost.writes)
                    self.assertEqual(len(result.trace.steps[0].values), prog.grid.workers)
                    self.assertEqual(len(result.trace.steps[-1].values), 1)
                    self.assertEqual(result.trace.steps[-1].scope, "row")
                    self.assertEqual(result.trace.describe()["watch"]["row"], 0)

    def test_nan_and_zero_preservation(self):
        source, args = specials()
        selected = plan(source, chunk=1, warps=2)
        actual = rv64.replay_scheduled(selected, args)
        for stage in selected.stages:
            p = stage.fold.problem
            x = args[p.operation.inputs[0]]
            y = actual.outputs[p.operation.name]
            if p.kind in fold.EXTREMA:
                width = x.type.dtype.bytes
                self.assertEqual(y.data[:width], x.data[8*width:9*width])
                self.assertEqual(y.data[width:2*width], x.data[37*width:38*width])
                self.assertEqual(y.data[2*width:3*width], bytes(width))
            elif p.kind in fold.INDEXED:
                self.assertEqual(y.array()[:3].tolist(), [8, 0, 0])
            else:
                self.assertEqual(y.data[:4], pack("<I", 0x7fc00000))

    def test_extreme_ties_and_wide_int(self):
        raw = [-(1 << 31), (1 << 31)-1, -(1 << 31), 1]
        for largest, order in ((True, [1, 3, 0, 2]), (False, [0, 2, 3, 1])):
            source = graph("topk_indices", "i32", (4,), k=4, largest=largest)
            result = fold.replay(program(source), values(source, raw))
            self.assertEqual(result.output.array().tolist(), order)
        source = graph("sum", "i32", (4,))
        prog = program(source)
        self.assertEqual(fold.replay(prog, values(source, raw)).output.array(), -(1 << 31))
        raw[-1] = 0
        self.assertRaises(ArithmeticFault, fold.replay, prog, values(source, raw))
        source = graph("topk_indices", shape=(4,), k=4)
        prog = program(source)
        self.assertRaises(ArithmeticFault, fold.replay, prog, values(source, [0, 1, np.nan, 3]))
        result = fold.replay(prog, values(source, [-np.inf, np.inf, -np.inf, np.inf]))
        self.assertEqual(result.output.array().tolist(), [1, 3, 0, 2])

    def test_replay_admission(self):
        source = graph(shape=(2, 17))
        selected = plan(source, chunk=32)
        prog = selected.stages[0].fold
        self.assertGreater(prog.replay_work, prog.cost.work)
        x = Tensor.splat(prog.problem.source, 1)
        limits = reference.Limits(max_work=prog.replay_work-1)
        self.assertRaises(InvalidIR, rv64.replay_scheduled, selected, {"x": x}, limits=limits)
        self.assertRaises(InvalidIR, fold.replay, prog, x, limits=limits)
        self.assertRaises(InvalidIR, fold.replay, prog, x, watch=fold.Watch(0, 1))
        self.assertRaises(InvalidIR, fold.replay, prog, x, packet_cells=7)
        self.assertRaises(InvalidIR, fold.replay, prog, Tensor.splat(prog.problem.output, 0))
        result = fold.replay(prog, x, limits=replace(limits, max_work=prog.replay_work))
        self.assertEqual(result.output.array().tolist(), [17., 17.])

    def test_short_reductions_remain_serial(self):
        b = Builder()
        x = b.input("x", (3, 17))
        y = b.op("sum", x, axes=(1,), name="scheduled")
        z = b.op("mean", y, axes=(0,), name="short")
        source = b.finish(z)
        selected = rv64.lower(source, rv64.Options(fold=fold.Policy(min_width=10)))
        replay = rv64.replay_scheduled(selected, {x: Tensor.splat(b.type(x), .25)})
        self.assertEqual(replay.ordered_folds, ("short",))
        self.assertEqual(replay.reductions[0].name, "scheduled")
        self.assertEqual(replay.outputs[z].array(), 4.25)
        limits = reference.Limits(max_work=selected.stages[0].fold.replay_work+2)
        self.assertRaises(InvalidIR, rv64.replay_scheduled, selected,
                          {x: Tensor.splat(b.type(x), 1.)}, limits=limits)


class Memory(unittest.TestCase):
    def test_traffic(self):
        for kind, opts in (("sum", {}), ("variance", {"correction": 1}), ("topk_indices", {"k": 3})):
            prog = program(graph(kind, shape=(7, 17), layout="column", **opts), wide=kind != "topk_indices")
            trace = list(fold.requests(prog))
            global_bytes = sum(t.active*t.width for t in trace if not t.local)
            local_bytes = sum(t.active*t.width for t in trace if t.local)
            self.assertEqual((global_bytes, local_bytes), (prog.cost.global_bytes, prog.cost.local_bytes))
            self.assertEqual(trace[0].addresses, tuple(i*7*2*4 for i in range(8)))
            report = fold.analyze(prog)
            self.assertTrue(report.complete)
            self.assertEqual(report.read_bytes + report.write_bytes, global_bytes)
            chunk = Range(1, 2)
            part = fold.analyze(prog, scope=chunk, local=False)
            self.assertFalse(part.complete)
            self.assertEqual(part.read_bytes, prog.problem.width*4*4*prog.problem.passes)
            self.assertFalse(part.local)
            self.assertRaises(InvalidIR, fold.requests, prog, scope=Range(limit=len(trace)-1))

    def test_extrema_trace(self):
        spec = graph("max", "fp16", (5, 12))
        data = values(spec, np.tile(np.arange(12), (5, 1)))
        prog = program(spec)
        self.assertRaises(InvalidIR, fold.requests, prog)
        trace = list(fold.requests(prog, source=data, scope=Range(1, 1)))
        for i in [j for j, t in enumerate(trace) if t.direction == Direction.WRITE]:
            prior = trace[i-1]
            self.assertEqual(prior.active, 1)
            self.assertEqual(prior.addresses[0]//2 % 12, 11)
        report = fold.analyze(prog, source=data)
        self.assertEqual(report.read_bytes, (12+1)*5*2)
        self.assertRaises(InvalidIR, fold.requests, prog, bases=fold.Addresses(1, 4096), source=data)
        self.assertRaises(InvalidIR, fold.requests, prog, bases=fold.Addresses(4096, 4096), source=data)

    def test_receipt(self):
        selected = plan(graph("sum", "i32", (3, 5)))
        stage, = selected.stages

        def receipt(at):
            raw = b"".join(pack("<4I", 1, int(t == at), t if t == at else 0, stage.thread_work(t))
                           for t in range(stage.threads))
            return decode_progress(selected, raw)

        first = receipt(0).first_fault
        self.assertTrue(first.cooperative_item(selected).leader)
        for item in (1, 3, 7, 15, 48):
            self.assertRaises(InvalidIR, receipt, item)
        self.assertRaises(InvalidIR, replace(first, code=rv64.Fault.UNORDERED).cooperative_item, selected)
        other = plan(graph("topk_indices", shape=(3, 7), k=3))
        fault = DeviceFault(1, "result", 2, 2, rv64.Fault.UNORDERED)
        self.assertEqual(fault.cooperative_item(other).count, 2)
        self.assertRaises(InvalidIR, replace(fault, thread=3).cooperative_item, other)
        self.assertRaises(InvalidIR, replace(fault, item=6, thread=6).cooperative_item, other)


if __name__ == "__main__":
    unittest.main()
