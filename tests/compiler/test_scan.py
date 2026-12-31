# SPDX-License-Identifier: Apache-2.0
"""Cumulative and resettable prefix semantics, lane coverage, replay and exact accuracy."""

from dataclasses import replace
import itertools
import unittest

import numpy as np

from aigpu_cc import (
    ArithmeticFault, Builder, InvalidIR, Tensor, autodiff as ad, dumps, loads,
    reference, routing, rv64, scan,
)
from aigpu_cc.passes import CapacityError
from aigpu_cc.tile.trace import Range
from test_routing_batch import make as routed_model
from test_scan_simx import gradient, mixed


def build(n, *, batch=2, dtype="fp32", axis=1, initial=True, reverse=False, exclusive=False):
    b = Builder("one_prefix")
    x = b.input("x", (batch, n), dtype, "column")
    h = b.input("head", (1, n) if axis else (batch, 1), "bool")
    spec = b.type(x)
    args = [x, h]
    if initial:
        args.append(b.input("seed", (batch if axis else n,), spec.dtype.accumulator))
    y = b.op("segmented_sum", *args, name="prefix", axis=axis, reverse=reverse, exclusive=exclusive)
    return b.finish(y)


def problem(graph):
    op = graph.nodes[0]
    return scan.Problem(op, tuple(graph.types[k] for k in op.inputs))


def operands(p, *x):
    return tuple(Tensor.from_array(v, t) for v, t in zip(x, p.inputs, strict=True))


def run(g, *values):
    p = problem(g)
    args = operands(p, *values)
    result = reference.evaluate(g, dict(zip(p.operation.inputs, args, strict=True)))
    return result[p.operation.name]


def sequential(p, args):
    dtype = np.float32 if p.source.dtype.floating else np.int64
    x = args[0].array().astype(dtype)
    flags = np.broadcast_to(args[1].array(), x.shape)
    seeds = np.broadcast_to(args[2].array() if p.seeded else 0, p.batch)
    expected = np.empty(x.shape, dtype=dtype)
    for row in range(p.rows):
        total = dtype(seeds.flat[row])
        for step in range(p.width):
            q = p.logical(row, step)
            if flags[q]:
                total = dtype(0)
            before = total
            total += x[q]
            expected[q] = before if p.exclusive else total
    return expected


class Segments(unittest.TestCase):
    def test_ordered(self):
        rng = np.random.default_rng(325)
        for axis, reverse, exclusive in itertools.product((0, 1), (False, True), (False, True)):
            with self.subTest(axis=axis, reverse=reverse, exclusive=exclusive):
                g = build(11, batch=7, axis=axis, reverse=reverse, exclusive=exclusive)
                p = problem(g)
                data = (rng.normal(size=p.source.shape), rng.random(p.inputs[1].shape) < .4,
                        rng.normal(size=p.batch))
                self.assertEqual(loads(dumps(g)), g)
                self.assertEqual(run(g, *data), Tensor.from_array(sequential(p, operands(p, *data)), p.output))

    def test_carry_across_windows(self):
        width = 65610
        x = np.ones((4, width))
        x[0, :3] = [np.inf, -np.inf, np.nan]
        x[1, 12] = 1.e28
        flags = np.zeros((1, width), bool)
        flags[:, [19, 65537]] = True
        for exclusive in (False, True):
            g = build(width, batch=4, exclusive=exclusive)
            with np.errstate(invalid="ignore"):
                out = run(g, x, flags, [0., 2., 4., 8.]).array()
            self.assertTrue(np.isnan(out[0, 3:19]).all())
            np.testing.assert_array_equal(out[:, 19], np.full(4, int(not exclusive)))
            np.testing.assert_array_equal(out[:, 65536], np.full(4, 65518-int(exclusive)))
            np.testing.assert_array_equal(out[:, -1], np.full(4, 73-int(exclusive)))
            self.assertEqual(out[3, 2], 11-int(exclusive))

    def test_arity_and_types(self):
        b = Builder()
        x = b.input("x", (2, 8), "fp16")
        head = b.input("h", (8,), "bool")
        bad = b.input("bad", (2, 7), "bool")
        half = b.input("s", (2,), "fp16")
        wrong = b.input("w", (2, 1))
        for args in ((x,), (x, x), (x, bad), (x, head, half), (x, head, wrong), (x, head, half, half)):
            with self.subTest(args=args), self.assertRaises(InvalidIR):
                b.op("segmented_sum", *args, axis=-1)
        with self.assertRaises(InvalidIR):
            b.op("segmented_sum", head, head, axis=0)
        with self.assertRaises(InvalidIR):
            b.op("segmented_sum", x, head, exclusive=1)
        y = b.op("segmented_sum", x, head, axis=1)
        self.assertEqual(b.type(y).dtype.value, "fp32")

    def test_repeated_operand(self):
        b = Builder()
        x = b.input("x", (1,), "fp32")
        head = b.input("h", (), "bool")
        # A scalar cannot use a vector seed even for a width-one row.
        with self.assertRaises(InvalidIR):
            b.op("segmented_sum", x, head, x, axis=0)

    def test_gradient(self):
        # Differentiate the exact mask-dependent linear map independently
        # by probing all basis vectors for each input and each flag mode.
        for n, reverse, exclusive in itertools.product((1, 8), (False, True), (False, True)):
            b = Builder()
            x = b.input("x", (2, n, 3), "fp16")
            h = b.input("h", (2, n, 1), "bool")
            s = b.input("s", (3,))
            y = b.op("segmented_sum", x, h, s, axis=1, reverse=reverse, exclusive=exclusive)
            g = b.finish(y)
            p = problem(g)
            pullback = ad.vjp(g, (x, s))
            value = np.zeros(b.type(x).shape, "f4")
            flag = np.zeros(b.type(h).shape, bool)
            flag[1, 0::3] = True
            seed = np.zeros(3, "f4")
            direction = np.arange(6*n, dtype="f4").reshape(value.shape)
            inputs = dict(zip((x, h, s), operands(p, value, flag, seed)))
            gradients = pullback.run(inputs, {y: Tensor.from_array(direction, p.output)}).gradients
            for name, array in ((x, value), (s, seed)):
                expected = np.empty_like(array)
                for i in range(array.size):
                    array.flat[i] = 1
                    expected.flat[i] = (sequential(p, operands(p, value, flag, seed))*direction).sum()
                    array.flat[i] = 0
                np.testing.assert_array_equal(gradients[name].array(), expected)

    def test_batch_proof(self):
        def apply(kind):
            def transform(b, y, x):
                varying = b.op("gt", x, b.op("fill", value=0., dtype="fp32", shape=()))
                shared = b.op("fill", shape=(3,), value=True, dtype="bool")
                position = b.op("fill", shape=(3,), value=1., dtype="fp32")
                static = b.op("fill", shape=(3, 3), value=False, dtype="bool")
                seed = b.op("sum", x, axes=(1,))
                data = x if kind != "data" else b.op("fill", shape=(3, 3), value=0., dtype="fp32")
                head = {"head": static, "shared": shared}.get(kind, varying)
                state = position if kind == "position" else seed
                z = b.op("segmented_sum", data, head, state, axis=int(kind != "axis"))
                return (b.op("add", y, z),)
            return transform

        for mode in ("varying", "shared"):
            routing.prove(routed_model(3, post=apply(mode)).plan)
        for mode in ("head", "data", "position", "axis"):
            with self.subTest(mode=mode), self.assertRaises(InvalidIR):
                routing.prove(routed_model(3, post=apply(mode)).plan)


class Cooperative(unittest.TestCase):
    def test_assignment(self):
        g, values = mixed(71, ("fp16",))
        for block, chunk in itertools.product((8, 24, 64), (1, 4, 8)):
            plan = rv64.lower(g, rv64.Options(block=block, max_blocks=1, scan=scan.Policy(chunk)))
            for stage in plan.stages:
                prog = stage.scan
                p, grid = prog.problem, prog.grid
                self.assertEqual(grid.blocks, 1)
                self.assertEqual(grid.live(grid.waves-1), (p.width-1)%grid.stride+1)
                self.assertEqual(prog.cost.live+prog.cost.padded, grid.items*grid.waves*grid.chunk)
                seen = set()
                for i in range(grid.items):
                    for sample in grid.samples(i):
                        self.assertNotIn(sample.index, seen)
                        seen.add(sample.index)
                        route = grid.route(sample.index)
                        self.assertEqual(route.task.item, i)
                        self.assertEqual(route.task.position(route.visit), sample.step)
                        self.assertEqual(grid.task(i).thread, i%block)
                        self.assertEqual(p.logical(sample.row, sample.step), sample.index)
                        if p.segmented:
                            self.assertEqual(sample.head, sample.position)
                        if p.seeded:
                            self.assertEqual(sample.seed, 4*sample.index[0])
                self.assertEqual(len(seen), p.source.numel)

    def test_traffic(self):
        g, _ = mixed(21, ("bf16",))
        for stage in rv64.lower(g, rv64.Options(block=16, scan=scan.Policy(4))).stages:
            prog = stage.scan
            report = scan.analyze(prog)
            self.assertEqual(report.read_bytes+report.write_bytes, prog.cost.operand_bytes)
            self.assertEqual(len(list(scan.requests(prog))), sum(item.requests for item in report.globals))
            one = scan.analyze(prog, scope=Range(2, 1))
            self.assertEqual(one.write_bytes, report.write_bytes//3)
            bases = scan.Addresses.dense(prog.problem)
            with self.assertRaises(InvalidIR):
                scan.analyze(prog, bases=replace(bases, output=0))
            with self.assertRaises(InvalidIR):
                scan.requests(prog, bases=replace(bases, output=3))
            with self.assertRaises(InvalidIR):
                scan.requests(prog, scope=Range(1, 1, 1))

    def test_replay(self):
        g, data = mixed(77)
        for chunk, wide in itertools.product((1, 2, 4, 8), (False, True)):
            plan = rv64.lower(g, rv64.Options(block=24, scan=scan.Policy(chunk, wide)))
            scheduled = rv64.replay_scheduled(plan, data)
            for stage in plan.stages:
                prog = stage.scan
                args = tuple(data[k] for k in stage.operation.inputs)
                p = prog.problem
                watch = scan.Watch(p.rows-1, prog.grid.waves-1)
                full = scan.replay(prog, args, watch=watch)
                small = scan.replay(prog, args, packet_cells=8*chunk, watch=watch)
                self.assertEqual(full.output, small.output)
                self.assertEqual(full.trace, small.trace)
                self.assertEqual(scheduled.outputs[p.operation.name], full.output)
                self.assertEqual(small.receipt.peak_cells, 8*chunk)
                self.assertEqual(small.receipt.batches, p.rows*prog.grid.waves)
                self.assertEqual(full.receipt.output_sha256, full.output.digest())
                self.assertEqual([i.distance for i in full.trace.exchanges], [0, 1, 2, 4])
                self.assertEqual(len(full.trace.outputs), prog.grid.live(watch.wave))
                self.assertEqual(len(full.trace.outputs[0]), 10 if prog.precision == "fp32" else 18)
                if p.output.dtype.integral:
                    expected = reference.evaluate_node(p.operation, args)
                    self.assertEqual(expected, full.output)

    def test_integer_publication(self):
        hi = (1 << 31)-1
        for exclusive in (True, False):
            g = build(2, batch=1, dtype="i32", exclusive=exclusive)
            p = problem(g)
            op = scan.Program(p, 8)
            data = ([[1, -1]], [[False, True]], [hi])
            args = operands(p, *data)
            if exclusive:
                result = scan.replay(op, args).output
                self.assertEqual(result, run(g, *data))
                np.testing.assert_array_equal(result.array(), [[hi, 0]])
            else:
                with self.assertRaises(scan.Overflow) as error:
                    scan.replay(op, args)
                self.assertEqual(error.exception.route.sample.index, (0, 0))
                self.assertEqual(error.exception.value, hi+1)
                with self.assertRaises(ArithmeticFault):
                    run(g, *data)

    def test_validation(self):
        g = build(2)
        p = problem(g)
        data = operands(p, [[2., 3.], [0., 4.]], [[False, True]], [1., 2.])
        prog = scan.Program(p, 16)
        self.assertEqual(scan.Policy.parse(prog.describe()["policy"]), prog.policy)
        for block in (7, 9, True):
            with self.assertRaises(InvalidIR):
                scan.Program(p, block)
        with self.assertRaises(CapacityError):
            scan.Program(p, 16, max_work=prog.cost.work-1)
        for opts in ({"chunk": 5}, {"wide": 1}, {"min_width": 0}):
            with self.assertRaises(InvalidIR):
                scan.Policy(**opts)
        for kwargs in ({"packet_cells": 7}, {"watch": scan.Watch(0, 1)}, {"watch": 0},
                       {"limits": reference.Limits(max_work=prog.cost.work-1)}):
            with self.assertRaises(InvalidIR):
                scan.replay(prog, data, **kwargs)
        with self.assertRaises(InvalidIR):
            scan.replay(prog, data[:-1])
        with self.assertRaises(InvalidIR):
            prog.grid.route((2, 0))
        with self.assertRaises(InvalidIR):
            rv64.lower(g, rv64.Options(scan=scan.Policy(min_width=3)))
        with self.assertRaises(InvalidIR):
            rv64.lower(build(4, dtype="u8"), rv64.Options(scan=scan.Policy(wide=True)))

    def test_composition(self):
        g, data = gradient()
        run = rv64.lower(g, rv64.Options(scan=scan.Policy(min_width=8)))
        self.assertTrue(all(s.scan.problem.width >= 8 for s in run.stages if s.scan))
        self.assertEqual(reference.evaluate(g, data), rv64.replay_scheduled(run, data).outputs)


class Diagnostics(unittest.TestCase):
    def test_prefix_error(self):
        g = build(8, batch=1)
        p = problem(g)
        args = operands(p, [[2.**30, 1., -2.**30, -1., 2., -2., -4., 3.]],
                        [[False]*4+[True]+[False]*3], [0.])
        a = scan.Program(p, 16, scan.Policy(chunk=4))
        output = scan.replay(a, args).output
        check = scan.compare(p, args, output)
        self.assertFalse(check.passed)
        self.assertEqual(check.first_failure.prefix.step, 2)
        self.assertEqual(check.errors_at_cancellation, 1)
        self.assertEqual(check.cancellations, 2)
        self.assertEqual((check.streaks, check.longest_streak), (1, 2))
        self.assertTrue(scan.exact_prefix(p, args, 0, 3).exact_cancellation)
        self.assertFalse(scan.exact_prefix(p, args, 0, 4).contains_seed)
        self.assertEqual(scan.exact_prefix(p, args, 0, 2).units, 1 << 149)
        study = scan.calibrate(a, args)
        self.assertTrue(study.require().wide)
        self.assertEqual(study.describe()["selected"], study.selected)
        for opts in ({"max_device_work": 1}, {"precision": "fp32", "chunks": (4,)}):
            unsat = scan.calibrate(a, args, **opts)
            self.assertIsNone(unsat.selected)
            with self.assertRaises(InvalidIR):
                unsat.require()
        for opts in ({"chunks": (2, 2)}, {"precision": "fp16"},
                     {"limits": reference.Limits(max_work=study.work-1)}):
            with self.assertRaises(InvalidIR):
                scan.calibrate(a, args, **opts)
        with self.assertRaises(InvalidIR):
            scan.exact_prefix(p, args, 0, 4, max_elements=4)
        with self.assertRaises(InvalidIR):
            scan.compare(p, args, output, max_elements=7)

    def test_seed_and_reverse(self):
        g = build(4, batch=1, dtype="bf16", exclusive=True, reverse=True)
        p = problem(g)
        args = operands(p, [[1., 2., 3., 4.]], [[False, False, True, False]], [9.])
        out = scan.replay(scan.Program(p, 8), args).output
        expected = [5., 3., 0., 9.]
        np.testing.assert_array_equal(out.array(), [expected])
        for step, value in enumerate(reversed(expected)):
            prefix = scan.exact_prefix(p, args, 0, step)
            self.assertEqual(prefix.index, (0, 3-step))
            self.assertEqual(prefix.units, int(value) << 149)
            self.assertEqual(prefix.contains_seed, step == 0)
        self.assertTrue(scan.compare(p, args, out).passed)

    def test_nonfinite(self):
        p = problem(build(3, batch=1))
        z = np.finfo(np.float32).max
        args = operands(p, [[z, z, 0.]], [[False, False, True]], [0.])
        out = scan.replay(scan.Program(p, 8), args).output
        self.assertTrue(scan.compare(p, args, out, targets=scan.Targets(finite=False)).passed)
        special = Tensor.from_array([[z, np.inf, -0.]], p.output)
        strict = scan.compare(p, args, special, targets=scan.Targets(signed_zero=True, finite=False))
        self.assertEqual(strict.first_failure.reason, "zero sign")
        bad = Tensor.from_array([[z, np.nan, 0.]], p.output)
        self.assertEqual(scan.compare(p, args, bad).first_failure.reason, "NaN")
        with self.assertRaises(ArithmeticFault):
            scan.compare(p, (bad, *args[1:]), out)


if __name__ == "__main__":
    unittest.main()
