# SPDX-License-Identifier: Apache-2.0
"""Checked normalization signatures, graph fusion and row scheduling."""

from dataclasses import replace
import itertools
import json
from unittest.mock import patch
import unittest

import numpy as np

from aigpu_cc import Builder, DType, InvalidIR, Tensor, TensorType, dumps, loads, lowp, norm, reference, rv64
from aigpu_cc.passes import CapacityError, StoragePolicy
from aigpu_cc.rv64.experiment import Design, select, sweep


def add(builder, prefix="", *, shape=(3, 37), axis=-1, mode="layer_norm", order="row", kind="fp32",
        affine=None, residual=True, output="dynamic", fmt="mxfp4", keep=None, unpack=False,
        quant_axis=-1):
    b = builder
    axis %= len(shape)
    x = b.input(prefix+"x", shape, kind, order)
    if residual:
        bias = b.input(prefix+"r", (shape[-1],), kind)
        x = b.op("add", x, bias, name=prefix+"sum")
    tail = shape[axis:]
    count = 1+(mode == "layer_norm") if affine is None else affine
    params = [b.input(prefix+name, tail, dtype, order if len(tail) > 1 else "row")
              for name, dtype in (("gamma", kind), ("beta", "fp32"))[:count]]
    y = b.op(mode, x, *params, axis=axis, name=prefix+"normalized")
    outputs = []
    if keep == "residual":
        outputs.append(x)
    if keep == "float":
        outputs.append(y)
    if output in ("i8", "u8"):
        scale = b.input(prefix+"quant", (*shape[:-1], 1))
        zero = b.input(prefix+"zero", (shape[-1],), output)
        values = b.op("quantize", y, scale, zero, dtype=output, name=prefix+"values")
        outputs.append(values)
    elif output in ("fixed", "dynamic"):
        blocks = lowp.Blocks(shape, fmt, quant_axis)
        attrs = dict(format=blocks.format.value, axis=blocks.axis)
        if output == "fixed":
            scale = b.input(prefix+"fixed", blocks.scales.shape, "u8", order)
        else:
            scale = b.op("block_scale", y, name=prefix+"scales", **attrs)
            outputs.append(scale)
        values = b.op("block_quantize", y, scale, name=prefix+"values", **attrs)
        outputs.append(values)
        if unpack:
            result = b.op("block_dequantize", values, scale, length=blocks.length, **attrs)
            outputs.append(result)
    else:
        outputs.append(y)
    return outputs


def arguments(graph):
    rng = np.random.default_rng(333)
    feeds = {}
    for entry in graph.inputs:
        n, t = entry.name, entry.type
        if n.endswith("fixed"):
            values = np.full(t.shape, 56 if n.startswith("nv") else 127, dtype=np.uint8)
        elif n.endswith("zero"):
            values = rng.integers(0, 10, size=t.shape)
        elif n.endswith("quant"):
            values = rng.uniform(.004, .02, t.shape)
        else:
            values = rng.normal(1 if n.endswith("gamma") else 0, .5, t.shape)
        feeds[n] = Tensor.from_array(values, t)
    return feeds


def example(**options):
    b = Builder("rows")
    graph = b.finish(*add(b, **options))
    return graph, arguments(graph)


def compile_rows(graph, *, algorithm="ordered", cache=None, warps=1, block=16, max_blocks=3, **options):
    policy = norm.Policy(algorithm, warps, cache, **options)
    return rv64.lower(graph, rv64.Options(block=block, max_blocks=max_blocks, norm=policy))


class Signature(unittest.TestCase):
    def test_dynamic_bundle_roundtrip(self):
        b = Builder()
        x = b.input("x", (2, 17))
        bundle = norm.Bundle(lowp.Blocks((2, 17), "mxfp6_e3m2"), 128)
        encoded = b.op("normalize_apply", x, mode="rms_norm", output="dynamic", format="mxfp6_e3m2",
                       alignment=128)
        self.assertEqual(b.type(encoded), bundle.type)
        values, scales = norm.split(b, encoded, bundle)
        graph = b.finish(encoded, values, scales)
        result = reference.evaluate(graph, arguments(graph))
        actual = result[encoded]
        self.assertEqual((result[values], result[scales]), bundle.split(actual))
        self.assertEqual(bundle.combine(result[values], result[scales]), actual)
        dirty = bytearray(actual.data)
        dirty[bundle.scale_offset-1] = 1
        with self.assertRaisesRegex(InvalidIR, "padding"):
            bundle.split(Tensor(actual.type, bytes(dirty)))
        with self.assertRaises(InvalidIR):
            norm.split(b, x, bundle)
        with self.assertRaises(InvalidIR):
            norm.Bundle(bundle.blocks, 12)
        with self.assertRaises(InvalidIR):
            norm.Bundle(lowp.Blocks((2, 3), "mxfp4", 0))

    def test_verification(self):
        b = Builder()
        x = b.input("x", (5, 7))
        y = b.input("y", (7,))
        w = b.input("w", (5,))
        for names, attrs in (
            ((x,), dict(mode="other")),
            ((x,), dict(warps=3)),
            ((x,), dict(affine=1)),
            ((x,), dict(residual=True)),
            ((x, w), dict(affine=1)),
            ((x, y, y), dict(mode="rms_norm", affine=2)),
            ((x,), dict(output="fixed", format="mxfp4")),
            ((x,), dict(output="integer")),
            ((x,), dict(output="dynamic", alignment=128)),
            ((x, y), dict(output="fixed", format="nvfp4")),
            ((x, y), dict(output="integer", dtype="i32")),
            ((x,), dict(format="mxfp4")),
            ((x,), dict(algorithm="fast")),
            ((x,), dict(axis=3)),
        ):
            with self.subTest(attrs=attrs), self.assertRaises(InvalidIR):
                b.op("normalize_apply", *names, **{"mode": "layer_norm", **attrs})

    def test_broadcast_intermediate_limit(self):
        b = Builder()
        x = b.input("x", (9, 1))
        r = b.input("r", (8,))
        z = b.op("normalize_apply", x, r, residual=True, mode="rms_norm", output="dynamic",
                 format="mxfp4", alignment=4)
        graph = b.finish(z)
        self.assertEqual(graph.types[z].numel, 45)
        with self.assertRaisesRegex(InvalidIR, "intermediate"):
            reference.evaluate(graph, arguments(graph), limits=reference.Limits(max_elements=64))


class Fusion(unittest.TestCase):
    def test_float_and_quantizers(self):
        for output, residual, mode in itertools.product(("float", "u8", "i8", "fixed", "dynamic"),
                                                         (True, False), ("layer_norm", "rms_norm")):
            with self.subTest(output=output, residual=residual, mode=mode):
                graph, args = example(mode=mode, residual=residual, output=output, shape=(3, 8))
                result = norm.fuse(graph)
                self.assertEqual(len(result.matches), 1)
                match = result.matches[0]
                self.assertEqual(bool(match.residual), residual)
                self.assertEqual(match.output.value, "integer" if output in ("u8", "i8") else output)
                self.assertEqual(result.graph.inputs, graph.inputs)
                self.assertEqual(result.graph.outputs, graph.outputs)
                self.assertEqual(result.graph, loads(dumps(result.graph)))
                self.assertEqual(norm.fuse(result.graph).graph, result.graph)
                before = reference.evaluate(graph, args)
                after = reference.evaluate(result.graph, args)
                for key, expected in before.items():
                    if expected.type.dtype.floating:
                        np.testing.assert_allclose(expected.array(), after[key].array(), rtol=2e-6, atol=1e-6)
                    else:
                        self.assertEqual(expected, after[key])
                plan = compile_rows(graph)
                self.assertEqual(len(plan.stages), 1)
                self.assertIn("fuse_normalization", [step.transform for step in plan.optimized.changes])

    def test_independent_planes(self):
        graph, args = example(shape=(2, 3, 17), axis=-2, order="column", kind="bf16", unpack=True)
        options = rv64.Options(storage=StoragePolicy(alignment=128, max_bytes=1 << 20), norm=norm.Policy())
        plan = rv64.lower(graph, options)
        self.assertEqual(len(plan.stages), 2)
        stage = plan.stages[0]
        self.assertEqual(stage.operation.kind, "normalize_apply")
        problem = stage.norm.problem
        self.assertEqual(problem.bundle.alignment, 128)
        entries = plan.scheduled.plan.storage
        self.assertEqual(entries["scales"].offset-entries["values"].offset, problem.bundle.scale_offset)
        self.assertEqual(entries["values"].lifetime.root, stage.operation.name)
        self.assertEqual(entries["scales"].lifetime.root, stage.operation.name)
        self.assertEqual(reference.evaluate(plan.graph, args), reference.evaluate(graph, args))

    def test_shared_edges_stay_materialized(self):
        source, args = example(keep="residual")
        no_sum = norm.fuse(source)
        self.assertIsNone(no_sum.matches[0].residual)
        self.assertEqual(no_sum.graph.values["sum"].kind, "add")
        source, args = example(keep="float")
        shared = norm.fuse(source)
        self.assertEqual(shared.matches[0].output, norm.Output.FLOAT)
        self.assertEqual(shared.graph.values["values"].kind, "block_quantize")
        original, args = example(quant_axis=0)
        self.assertEqual(norm.fuse(original).matches[0].output, norm.Output.FLOAT)
        source, args = example()
        disabled = norm.fuse(source, norm.Policy(residual=False, quantization=False))
        self.assertEqual(len(disabled.graph.nodes), len(source.nodes))
        self.assertIn("sum", disabled.graph.values)
        self.assertEqual(disabled.matches[0].output, norm.Output.FLOAT)

    def test_vector_limit_keeps_legal_chain(self):
        graph, _ = example(residual=False)
        with patch("aigpu_cc.norm.fusion.MAX_VALUES", len(graph.values)):
            result = norm.fuse(graph)
        self.assertEqual(result.matches[0].output, norm.Output.FLOAT)
        self.assertIn("limits", result.matches[0].reason)
        self.assertEqual(result.graph.outputs, graph.outputs)

    def test_private_integer_scale_after_normalization(self):
        b = Builder()
        x = b.input("x", (17, 2))
        normed = b.op("layer_norm", x)
        y = b.input("y", (2,))
        scale = b.op("abs", y)
        result = b.op("quantize", normed, scale)
        graph = b.finish(result)
        fused = norm.fuse(graph)
        self.assertEqual([n.kind for n in fused.graph.nodes], ["abs", "normalize_apply"])
        self.assertEqual(fused.graph.values[result].inputs, (x, scale))


class Schedule(unittest.TestCase):
    def test_limits(self):
        for config in (
            dict(algorithm="wrong"), dict(warps=3), dict(cache="l1"),
            dict(shared_limit=-1), dict(min_resident=False), dict(quantization=0)):
            with self.assertRaises(InvalidIR):
                norm.Policy(**config)
        g, _ = example(output="float")
        with self.assertRaises(InvalidIR):
            compile_rows(g, warps=2, block=24)
        p = compile_rows(g, algorithm="wide", warps=2).stages[0].norm.problem
        with self.assertRaisesRegex(InvalidIR, "order"):
            norm.search(p, 16, norm.Policy("wide", 1))
        with self.assertRaisesRegex(CapacityError, "scratch limit"):
            norm.lower(p, 16, norm.Policy("wide", 2, shared_limit=0))
        with self.assertRaisesRegex(CapacityError, "residency"):
            norm.lower(p, 32, norm.Policy("wide", 2, min_resident=3))
        with self.assertRaisesRegex(CapacityError, "packed"):
            norm.lower(p, 16, norm.Policy("wide", 2, "output"))
        with self.assertRaisesRegex(CapacityError, "work budget"):
            norm.lower(p, 16, max_work=1)

    def test_full_warp_mapping(self):
        for block, warps in ((8, 1), (24, 1), (32, 2), (64, 4), (64, 8)):
            graph, _ = example(shape=(7, 2, 37), axis=1)
            plan = compile_rows(graph, algorithm="tree", warps=warps, block=block, max_blocks=2)
            stage, = plan.stages
            program = stage.norm
            p, g = program.problem, program.grid
            self.assertEqual(stage.grid, min(g.tiles, 2))
            self.assertEqual(stage.items, g.items)
            self.assertEqual(sorted(t for b in range(g.blocks) for t in g.work(b)), list(range(g.tiles)))
            counts = np.zeros((p.rows, p.width), np.int32)
            groups = np.zeros((p.rows, g.groups), np.int32)
            for item in range(g.items):
                t = g.task(item)
                if t.row is None:
                    self.assertFalse(t.count or t.group_count)
                    continue
                for feature in range(t.first, p.width, t.stride):
                    self.assertEqual(t, g.owner(t.row, feature))
                    counts[t.row, feature] += 1
                for group in range(t.first_group, g.groups, p.warps):
                    if t.lane == 0:
                        self.assertEqual(t, g.group(t.row, group).owner)
                        groups[t.row, group] += 1
            self.assertTrue((counts == 1).all())
            self.assertTrue((groups == 1).all())
            self.assertEqual(rv64.Options.parse(json.loads(json.dumps(plan.options.describe()))), plan.options)

    def test_scratch_ownership(self):
        g, _ = example(shape=(5, 19))
        for warps in (1, 2, 4, 8):
            program = compile_rows(g, warps=warps, block=64, cache="both").stages[0].norm
            a = program.storage
            cells = {}
            for team in range(a.grid.teams):
                for warp in range(warps):
                    if warps > 1:
                        slot = a.exchange(team, warp)
                        self.assertNotIn(slot.byte, cells)
                        cells[slot.byte] = slot
                for i in range(a.grid.problem.width):
                    cell = a.cell(team, i)
                    self.assertNotIn(cell.byte, cells)
                    cells[cell.byte] = cell
                    self.assertEqual(cell.bank, i%8)
            for address in range(a.local_bytes):
                if address%4 or (address < a.exchange_bytes and address%8):
                    with self.assertRaises(InvalidIR):
                        a.lookup(address)
                else:
                    self.assertEqual(a.lookup(address), cells.get(address))
            with self.assertRaises(InvalidIR):
                a.lookup(a.local_bytes)
            events = program.candidate.events
            with self.assertRaises(InvalidIR):
                norm.Program(replace(program.candidate, events=events[:-1]))

    def test_lowering_and_pruning(self):
        graph, _ = example()
        opts = rv64.Options(block=16, norm=norm.Policy("tree", 1))
        variants = sweep(opts, row_warps=(1, 2), caches=("input", "stream", "both"))
        self.assertEqual(len(variants), 6)
        design = Design(graph, variants)
        result = select(design)
        self.assertEqual(len(result.predictions), 6)
        for option in variants:
            plan = rv64.lower(graph, option)
            text = rv64.emit_source(plan).decode("ascii")
            self.assertIn("vx_shfl_bfly", text)
            self.assertIn("Codec::encode", text)
            program = plan.stages[0].norm
            desc = program.describe()
            self.assertEqual(json.loads(json.dumps(desc))["problem"]["algorithm"], "tree")
            self.assertEqual("__local_mem()" in text, program.storage.local_bytes != 0)
        with self.assertRaisesRegex(InvalidIR, "arithmetic"):
            Design(graph, (opts, replace(opts, norm=norm.Policy("wide", 1))))
        with self.assertRaises(InvalidIR):
            sweep(opts, slots=(1, 2))


if __name__ == "__main__":
    unittest.main()
