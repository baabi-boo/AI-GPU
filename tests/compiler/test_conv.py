# SPDX-License-Identifier: Apache-2.0
"""Grouped convolution maps, independent adjoints and physical WMMA pipeline tests."""

from __future__ import annotations

from dataclasses import replace
import itertools
import json
from math import prod
import random
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, InvalidIR, Tensor, TensorType, conv, dumps, loads
from aigpu_cc import reference, rv64, simt
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.metrics import DeviceFault, Fault
from aigpu_cc.rv64x import Role
from aigpu_cc.simt.replay import ReplayLimits


def build(*, shape=(1, 4, 4, 5), filters=4, groups=2, kernel=(2, 2), padding=(1, 1, 2, 0),
          stride=(2, 1), dilation=(1, 2), dtype="fp16", gradient=None, columns=(),
          activation="none", bias=True, narrow=False, seed=711):
    """A graph and reproducible host-provided operands with exact dyadic small values."""
    b = Builder("spatial")
    rng = np.random.default_rng(seed)
    args = {}

    def value(name, sizes, kind=dtype):
        layout = "column" if name in columns else "row"
        spec = TensorType(sizes, kind, layout)
        values = rng.integers(-5, 6, size=sizes)
        if spec.dtype.floating:
            values = values / 4
        args[name] = Tensor.from_array(values, spec)
        return b.input(name, spec)

    x = value("x", shape)
    w = value("w", (filters, shape[1]//groups, *kernel))
    opts = dict(groups=groups, stride=stride, dilation=dilation, padding=padding)
    offset = value("bias", (filters,), b.type(x).dtype.accumulator) if bias else None
    if b.type(x).dtype.integral:
        return b.finish(b.op("conv2d", x, w, *(("bias",) if bias else ()),
                             activation=activation, **opts)), args
    height, width = (conv.Axis(shape[i+2], kernel[i], stride[i], dilation[i], padding[i],
                               padding[i+2]).outputs for i in range(2))
    dy = value("dy", (shape[0], filters, height, width), gradient or dtype)
    train = conv.training(b, x, w, dy, bias=offset, activation=activation, narrow=narrow, **opts)
    return b.finish(*train.outputs()), args


def problems(graph):
    return tuple(conv.Problem(n, tuple(graph.types[t] for t in n.inputs))
                 for n in graph.nodes if n.kind.startswith("conv2d"))


def scalar(graph, feed):
    """Independent explicit edge traversal for a linear forward and two derivatives."""
    x, w, dy = (feed[k].array().astype(np.float64) for k in ("x", "w", "dy"))
    dx, dw = np.zeros_like(x), np.zeros_like(w)
    y = np.zeros_like(dy)
    node = graph.nodes[0]
    groups = node.options["groups"]
    cy, cx, _, _ = node.options["padding"]
    sy, sx = node.options["stride"]
    ry, rx = node.options["dilation"]
    out_channels = dy.shape[1] // groups
    count = 0
    for n, f, i, j in np.ndindex(dy.shape):
        start = (f // out_channels) * w.shape[1]
        for channel, u, v in np.ndindex(w.shape[1:]):
            h, l = i*sy+u*ry-cy, j*sx+v*rx-cx
            if not (0 <= h < x.shape[2] and 0 <= l < x.shape[3]):
                continue
            src, dst, filt = (n, start+channel, h, l), (n, f, i, j), (f, channel, u, v)
            y[dst] += x[src]*w[filt]
            dx[src] += w[filt]*dy[dst]
            dw[filt] += x[src]*dy[dst]
            count += 1
    if "bias" in feed:
        y += feed["bias"].array()[None, :, None, None]
    return (y, dx, dw, dy.sum(axis=(0, 2, 3))), count


class Geometry(unittest.TestCase):
    def test_clipped_count(self):
        rng = random.Random(5900)
        for _ in range(700):
            length, taps = rng.randint(1, 22), rng.randint(1, 9)
            stride, dilation = rng.randint(1, 6), rng.randint(1, 5)
            before, after = rng.randint(0, 17), rng.randint(0, 17)
            extent = (taps-1)*dilation+1
            if length+before+after < extent:
                continue
            axis = conv.Axis(length, taps, stride, dilation, before, after)
            count = (length+before+after-extent)//stride+1
            self.assertEqual(axis.outputs, count)
            self.assertEqual(conv.transpose_length(count, taps, stride=stride, dilation=dilation,
                                                   before=before, after=after,
                                                   output_padding=axis.remainder), length)
            valid = []
            for i in range(count):
                real = []
                for k in range(taps):
                    pixel = i*stride+k*dilation-before
                    if 0 <= pixel < length:
                        valid.append((i, k, pixel))
                        real.append(k)
                        self.assertEqual(axis.input(i, k), pixel)
                        self.assertEqual(axis.output(pixel, k), i)
                self.assertEqual(list(axis.window(i)), real)
            self.assertEqual(axis.valid, len(valid))
            for k in range(taps):
                pixels, positions = axis.pairs(k)
                observed = list(zip(pixels, positions, strict=True))
                self.assertEqual(observed, [(x, i) for i, j, x in valid if j == k])

            def interval(size):
                start = rng.randrange(size+1)
                return start, rng.randint(start, size)

            box = tuple(map(interval, (count, taps, length)))
            expect = sum(all(lo <= point < hi for point, (lo, hi) in zip(triple, box))
                         for triple in valid)
            self.assertEqual(axis.count(outputs=box[0], taps=box[1], pixels=box[2]), expect)

    def test_wide_intermediates(self):
        n = (1 << 30)-1
        axis = conv.Axis(n, n, 1, 1, n-1, n-1)
        self.assertEqual(axis.outputs, 2*n-1)
        self.assertEqual(axis.valid, n*n)
        self.assertEqual(axis.count(pixels=(0, 1)), n)
        self.assertEqual(axis.count(taps=(17, 23)), 6*n)
        with self.assertRaises(InvalidIR):
            axis.count(outputs=(5, 3))
        with self.assertRaises(InvalidIR):
            conv.transpose_length(2, 3, stride=2, output_padding=2)
        with self.assertRaisesRegex(InvalidIR, "exceeds"):
            conv.Axis(2, 3)

    def test_degenerate_and_holes(self):
        axis = conv.Axis(6, 2, 2, 4)
        self.assertEqual(axis.valid, 2)
        self.assertIsNone(axis.output(1, 0))
        self.assertIsNone(axis.output(4, 0))
        self.assertEqual(axis.output(4, 1), 0)
        self.assertEqual(conv.Axis(1, 1, 4, before=1, after=1).valid, 0)


class Adjoint(unittest.TestCase):
    def test_direct_oracle(self):
        for options in (
            {},
            dict(columns=("x", "w", "dy"), groups=1, shape=(2, 3, 5, 4), filters=2),
            dict(shape=(1, 3, 2, 5), groups=3, filters=6, kernel=(1, 3), padding=(0, 3, 4, 1)),
            dict(shape=(1, 4, 1, 2), kernel=(1, 1), stride=(5, 6),
                 padding=(1, 1, 3, 3), bias=False, dtype="bf16"),
            dict(dtype="bf16", gradient="fp32", columns=("dy",)),
            dict(dtype="fp32", filters=2, kernel=(3, 2), groups=1, bias=False),
        ):
            with self.subTest(options=options):
                graph, args = build(**options)
                self.assertEqual(loads(dumps(graph)), graph)
                expected, count = scalar(graph, args)
                for p in problems(graph):
                    self.assertEqual(p.valid_products, count)
                actual = reference.evaluate(graph, args)
                for name, values in zip(graph.outputs, expected):
                    np.testing.assert_array_equal(actual[name].array(), values)
                self.assertEqual(actual[graph.outputs[1]].type, args["x"].type.cast("fp32"))
                self.assertEqual(actual[graph.outputs[2]].type, args["w"].type.cast("fp32"))

    def test_transpose(self):
        g, args = build(columns=("x", "dy", "w"))
        p = problems(g)[0]
        b = Builder()
        src, w = (b.input(name, args[name].type) for name in ("dy", "w"))
        opts = {k: v for k, v in p.operation.options.items() if k != "activation"}
        z = conv.transpose(b, src, w, output_padding=(p.height.remainder, p.width.remainder),
                           layout="column", **opts)
        result = reference.evaluate(b.finish(z), {src: args[src], w: args[w]})
        self.assertEqual(result[z], reference.evaluate(g, args)[g.outputs[1]])

    def test_activation_pullbacks(self):
        # Check directional derivatives away from the ReLU edge.
        for kind in ("none", "silu", "relu", "gelu"):
            graph, feed = build(activation=kind, dtype="fp32", shape=(1, 1, 2, 3), filters=1,
                                groups=1, kernel=(1, 1), stride=(1, 1), padding=(0,)*4)
            feed["bias"] = Tensor.splat(feed["bias"].type, .33)
            y, dx, dw, db = graph.outputs
            base = reference.evaluate(graph, feed)
            step = .001
            for source, derivative in (("x", dx), ("w", dw), ("bias", db)):
                tensor = feed[source]
                vector = np.linspace(-1., .2, tensor.type.numel).reshape(tensor.type.shape)
                values = []
                for scale in (-step, step):
                    varied = Tensor.from_array(tensor.array()+scale*vector, tensor.type)
                    output = reference.evaluate(graph, {**feed, source: varied})[y]
                    values.append(float((output.array().astype(np.float64)*feed["dy"].array()).sum()))
                predicted = float((base[derivative].array()*vector).sum())
                self.assertAlmostEqual(predicted, (values[1]-values[0])/(2*step), delta=.0003)

    def test_strict_precision(self):
        g, args = build(dtype="bf16", gradient="fp32")
        plan = rv64.lower(g)
        baseline = rv64.emit_source(plan).decode()
        self.assertIn("uint64_t", baseline)
        with self.assertRaisesRegex(InvalidIR, "equal FP16"):
            rv64.lower(g, rv64.Options(conv=conv.Policy()))
        narrowed, _ = build(dtype="bf16", gradient="fp32", narrow=True)
        self.assertTrue(all(p.tcu for p in problems(narrowed)))
        rv64.lower(narrowed, rv64.Options(conv=conv.Policy()))
        self.assertEqual(reference.evaluate(g, args)[g.outputs[1]],
                         reference.evaluate(narrowed, args)[narrowed.outputs[1]])

    def test_bad_gradient_types(self):
        b = Builder()
        x = b.input("x", (1, 2, 3, 4), "fp16")
        w = b.input("w", (4, 2, 2, 2), "fp16")
        dy = b.input("dy", (1, 4, 2, 3), "fp16")
        for thunk in (
            lambda: b.op("conv2d_dx", dy, w, input_shape=(1, 2, 2, 4)),
            lambda: b.op("conv2d_dw", x, dy, filter_shape=(4, 3, 2, 2)),
            lambda: b.op("conv2d_dx", x, w, input_shape=(1, 2, 3, 4)),
            lambda: conv.backward(b, x, w, x),
            lambda: conv.training(b, x, w, dy, narrow=1),
            lambda: conv.transpose(b, dy, w, output_padding=(1,)),
        ):
            with self.assertRaises(InvalidIR):
                thunk()
        dx = b.op("conv2d_dx", dy, w, input_shape=b.type(x).shape)
        spec = b.finish(dx)
        with self.assertRaisesRegex(InvalidIR, "work"):
            reference.Limits(max_work=100).check(spec)
        with self.assertRaisesRegex(InvalidIR, "work"):
            rv64.lower(spec, rv64.Options(conv=conv.Policy(), max_work=20))


class Implicit(unittest.TestCase):
    def test_ownership(self):
        g, args = build(shape=(1, 2, 3, 4), filters=2, columns=("x", "dy", "w"))
        for p in problems(g):
            schedule = conv.lower(p, 16)
            mapping = schedule.mapping
            for j in range(p.k):
                self.assertEqual(mapping.combine(*mapping.split(j)), j)
            seen = set()
            valid = 0
            for item in range(schedule.grid.items):
                owner = schedule.task(item)
                for dest in owner.destinations:
                    point = dest.coordinates
                    self.assertNotIn(point, seen)
                    seen.add(point)
                    self.assertEqual(schedule.owner(point), (owner, dest))
                    self.assertEqual(mapping.destination(*mapping.cell(point)), point)
                    self.assertEqual(dest.output_byte, p.operation.type.byte_offset(point))
                    valid += conv.output_terms(schedule, point)
            self.assertEqual(len(seen), p.operation.type.numel)
            self.assertEqual(valid, p.valid_products)

    def test_edges_bidirectional(self):
        graph, _ = build(shape=(1, 2, 3, 4), filters=2)
        for order in conv.Order:
            programs = tuple(conv.lower(p, 8, conv.Policy(order=order)) for p in problems(graph))
            forward, _, _ = programs
            covered = []
            for point in np.ndindex(forward.problem.operation.type.shape):
                route = conv.explain(forward, point)
                count = conv.output_terms(forward, point)
                self.assertEqual(route.describe()["real_terms"], count)
                for item in route.contributions:
                    if item.edge:
                        covered.append(item.edge)
                    else:
                        self.assertIsNone(item.broadcast.right.global_byte)
            self.assertEqual(len(set(covered)), forward.problem.valid_products)
            for edge in covered:
                joined = conv.cross_reference(programs, edge)
                self.assertEqual(set(joined), set(graph.outputs[:3]))
                for row in joined.values():
                    self.assertEqual(row["contribution"]["edge"]["image"], edge.image)
            with self.assertRaisesRegex(InvalidIR, "duplicate"):
                conv.cross_reference((forward, forward), covered[0])
            wrong = replace(covered[0], image=(0, 0, 0, 0))
            if wrong.image == covered[0].image:
                wrong = replace(wrong, image=(0, 0, 1, 0))
            with self.assertRaisesRegex(InvalidIR, "geometry"):
                wrong.locate(forward.mapping)

    def test_packed_input(self):
        graph, args = build(columns=("x",), dtype="bf16")
        p = problems(graph)[0]
        program = conv.lower(p, 8)
        source = {k: args[k] for k in p.operation.inputs}
        snapshot = conv.capture(program, source)
        self.assertEqual(snapshot.tile, 0)
        seen = [0, 0]
        for role, bank in ((Role.A, snapshot.left), (Role.B, snapshot.right)):
            for fpr, lane in itertools.product(role.registers, range(8)):
                packed = 0
                for slot in range(2):
                    info = conv.packed_input(program, 0, 0, 0, lane, fpr, slot, role)
                    offset = info["byte"]
                    if offset is not None:
                        seen[info["port"]] += 1
                        data = args[info["operand"]].data
                        packed |= int.from_bytes(data[offset:offset+2], "little") << (16*slot)
                self.assertEqual(bank.read(lane, fpr), packed)
        self.assertTrue(all(seen))
        self.assertTrue(program.cost.vector_a)
        with self.assertRaises(InvalidIR):
            conv.packed_input(program, 0, 0, 0, 0, 0, 0, Role.C)

    def test_all_layouts(self):
        configs = [
            ("fp16", "spatial", "right", (), 8),
            ("bf16", "outer", "both", ("w", "x", "dy"), 24),
            ("i8", "outer", "direct", ("x",), 8),
            ("i8", "spatial", "left", ("w",), 16),
        ]
        for dtype, order, staging, columns, width in configs:
            graph, args = build(dtype=dtype, columns=columns, shape=(1, 4, 4, 5))
            producers = int(width == 24)
            warp = simt.WarpPolicy(staging=staging, slots=1+producers, producers=producers)
            options = rv64.Options(block=width, max_blocks=1, conv=conv.Policy(warp, order))
            plan = rv64.lower(graph, options)
            restored = rv64.Options.parse(json.loads(json.dumps(options.describe())))
            self.assertEqual(restored, options)
            self.assertEqual(plan.describe()["backend"], "conv")
            assembly = rv64.emit_source(plan).decode()
            self.assertIn("activation_word", assembly)
            for stage in plan.stages:
                p = stage.conv
                if p is None:
                    self.assertEqual(stage.operation.kind, "sum")
                    continue
                self.assertIn("implicit.", p.text())
                self.assertEqual(stage.local_bytes, p.cost.local_bytes)
                self.assertEqual(stage.work, p.cost.work)
                self.assertEqual(stage.warp_program, p.warp)
                info = p.describe()
                self.assertEqual(info["mapping"]["materialized_activations_bytes"], 0)
                self.assertEqual(info["mapping"]["order"], order)
                self.assertEqual(p.allocation.mode.value, staging)
                if "w" in columns:
                    self.assertFalse(p.cost.vector_a)
            replay = rv64.replay_tfr(plan, args)
            self.assertEqual(replay.outputs, reference.evaluate(graph, args))
            self.assertEqual(replay.describe()["mx_elements"], 0)
            self.assertEqual(replay.describe()["convolution_elements"], replay.stored)
            self.assertEqual(rv64.replay_scheduled(plan, args).outputs, replay.outputs)
            with self.assertRaisesRegex(InvalidIR, "replay"):
                rv64.replay_tfr(plan, args, replay_limits=ReplayLimits(max_matrix=1))

    def test_trace_and_limits(self):
        graph, _ = build(columns=("x", "dy"))
        for p in problems(graph):
            for staging in ("direct", "both"):
                warp = simt.WarpPolicy(staging=staging, slots=2 if staging == "both" else 1)
                program = conv.lower(p, 16, conv.Policy(warp))
                addrs = conv.Addresses.dense(program)
                total = conv.counts(program)
                streams = tuple(conv.requests(program, bases=addrs))
                self.assertEqual(len(streams), total.global_groups+total.local)
                self.assertEqual(sum(r.active*r.width for r in streams if r.reading and not r.local),
                                 program.cost.global_bytes)
                self.assertEqual(sum(r.active for r in streams if r.reading and r.local),
                                 program.cost.local_reads)
                analysis = conv.analyze(program)
                self.assertEqual(analysis.describe()["read_bytes"], program.cost.global_bytes)
                self.assertFalse(conv.analyze(program, local=False).local)
                if program.cost.vector_a:
                    with self.assertRaisesRegex(InvalidIR, "word"):
                        conv.requests(program, bases=replace(addrs, a=addrs.a+2))
                with self.assertRaisesRegex(InvalidIR, "address"):
                    conv.Addresses.bind(program, {})

    def test_fault_attribution(self):
        graph, inputs = build()
        options = rv64.Options(block=24, max_blocks=1, conv=conv.Policy(
            simt.WarpPolicy(simt.Rectangle(1, 2), staging="both", slots=2, producers=1)))
        plan = rv64.lower(graph, options)
        stage = plan.stages[0]
        bad = {**inputs, "w": Tensor.splat(inputs["w"].type, np.inf)}
        with self.assertRaisesRegex(ArithmeticFault, "nonfinite"):
            rv64.replay_scheduled(plan, bad)
        fault = DeviceFault(stage.ordinal, stage.operation.name, 16, 16, Fault.NONFINITE_CAST)
        self.assertFalse(fault.cooperative_item(plan).consumer)
        for other in (replace(fault, thread=3), replace(fault, item=0, thread=0),
                      replace(fault, code=Fault.INTEGER_OVERFLOW)):
            with self.assertRaisesRegex(InvalidIR, "convolution"):
                other.cooperative_item(plan)
        with self.assertRaisesRegex(InvalidIR, "descriptor"):
            replace(stage, work=stage.work+1)

    def test_rejected_plans(self):
        graph, _ = build()
        p = problems(graph)[0]
        with self.assertRaisesRegex(CapacityError, "memory"):
            conv.lower(p, 16, conv.Policy(simt.WarpPolicy(staging="both", shared_limit=0)))
        with self.assertRaisesRegex(InvalidIR, "order"):
            conv.Policy(order="random")
        with self.assertRaisesRegex(InvalidIR, "convolution"):
            rv64.Options(conv=simt.WarpPolicy())
        b = Builder()
        x = b.input("x", (2, 4))
        with self.assertRaisesRegex(InvalidIR, "live convolution"):
            rv64.lower(b.finish(b.op("relu", x)), rv64.Options(conv=conv.Policy()))
        integer, args = build(dtype="i8")
        args = {name: Tensor.splat(tensor.type, 1 if name != "bias" else 2147483647)
                for name, tensor in args.items()}
        with self.assertRaisesRegex(ArithmeticFault, "overflows"):
            rv64.replay_scheduled(rv64.lower(integer, rv64.Options(conv=conv.Policy())), args)
