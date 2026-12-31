# SPDX-License-Identifier: Apache-2.0
"""Deterministic scheduling and semantic checks. No native device or clock is used."""

from dataclasses import replace
from itertools import product
from pathlib import Path
import tempfile
import unittest

import numpy as np

import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_cc import InvalidIR, Tensor, TensorType, rv64
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.passes import CapacityError
from aigpu_triton import tuning as t
from aigpu_triton.tuning.config import expansion
from aigpu_triton.tuning.scoreboard import Recorder
from test_examples import matmul, product as matrix_product, grid as matrix_grid, vector_copy


@gpu.autotune([gpu.Config({"BLOCK": 8}, num_warps=1),
               gpu.Config({"BLOCK": 16}, num_warps=2)], key=["count"])
@gpu.jit
def offset(x, destination, alpha: tl.int32, count: tl.constexpr, BLOCK: tl.constexpr):
    index = tl.program_id(0) * BLOCK + tl.arange(0, BLOCK)
    active = index < count
    old = tl.load(destination + index, active, 0)
    value = tl.load(x + index, active, 0)
    tl.store(destination + index, value * alpha + old, active)


@gpu.jit
def different(x, dest, adjust: tl.constexpr):
    off = tl.arange(0, 8)
    value = tl.load(x + off)
    tl.store(dest + off, value + adjust)


@gpu.jit
def change_io(x, alt, dst, choose: tl.constexpr):
    if choose == 0:
        tl.store(dst, tl.load(x))
    elif choose == 1:
        tl.store(dst, tl.load(alt))
    elif choose == 2:
        tl.store(alt, tl.load(x))
    else:
        tl.static_assert(False, "invalid choice")


def vector_grid(meta):
    return (gpu.cdiv(meta["count"], meta["BLOCK"]),)


def vectors(size=13):
    x = np.arange(size, dtype=np.int32)
    y = np.arange(size, dtype=np.int32) - 7
    return x, y, 4, size


def scalar_design(*, size=13, key=("count",), budget=t.Budget(), race=t.Race()):
    space = t.Space(t.expand({"BLOCK": (8, 16)}, num_warps=(1, 2)), key=key, policy=t.Policy(budget, race))
    tuner = t.Autotuned(offset.kernel, space)
    return tuner.bind(vector_grid, *vectors(size))


def roundtrip(value):
    return decode_json(encode_json(value))


class Configs(unittest.TestCase):
    def test_literals_and_expansion(self):
        values = (0, 0., -0., False, True, 1, 1., (1., 1), None, "fp32", tl.float32)
        configs = t.expand({"value": values})
        self.assertEqual(len(set(configs)), len(values))
        for item in configs:
            self.assertEqual(t.Config.parse(roundtrip(item.describe())), item)
        data = {"constant": [1, 2]}
        base = t.Config(data)
        data["constant"].append(3)
        self.assertEqual(base.kwargs["constant"], (1, 2))
        with self.assertRaises(TypeError):
            base.kwargs["q"] = 1
        plan = expansion({"axes": {"BK": [16, 32]}, "schedule_axes": {"max_blocks": [4, 8]},
                          "base": {"kwargs": {"BM": 4}, "num_warps": 2}})
        self.assertEqual(len(plan), 4)
        self.assertEqual([x.kwargs["BM"] for x in plan], [4]*4)
        self.assertEqual([x.max_blocks for x in plan], [4, 8, 4, 8])
        self.assertEqual(t.expand(), (t.Config(),))

    def test_policies(self):
        for values in (
                dict(backend="wmma", num_stages=2, staging="both", producers=1),
                dict(backend="shared", num_stages=2, layout="linear", traversal="snake"),
                dict(backend="wmma", staging="direct", traversal="grouped", group_rows=4),
                dict(schedule="depth_first", num_warps=8, max_blocks=1)):
            cfg = t.Config(**values)
            self.assertEqual(cfg, t.Config.parse(roundtrip(cfg.describe())))
            self.assertEqual(len(cfg.digest()), 64)
        for opts in (
                {"num_warps": True}, {"num_warps": 0}, {"num_warps": 9},
                {"backend": "wmma", "staging": "direct", "num_stages": 2},
                {"backend": "wmma", "producers": 2}, {"backend": "wmma", "layout": "linear"},
                {"backend": "shared", "producers": 1}, {"max_blocks": 0}, {"min_resident": 0},
                {"backend": "shared", "group_rows": 2}, {"staging": "left"}, {"schedule": "unknown"},
                {"num_stages": 2}, {"kwargs": {"bad": {}}}, {"kwargs": {"x": float("inf")}}):
            with self.subTest(opts=opts), self.assertRaises(InvalidIR):
                t.Config(**opts)
        with self.assertRaises(InvalidIR):
            t.Config.parse({"invalid_setting": 3})

    def test_space(self):
        p = t.Policy(t.Budget(repetitions=3), t.Race("instructions", (1, 2), 3), rv64.Tolerance(1.e-6))
        s = t.Space(t.expand({"BLOCK": [8, 16]}), ["count"], baseline=1, policy=p)
        restored = t.Space.parse(roundtrip(s.describe()))
        self.assertEqual(s, restored)
        self.assertEqual(s.digest(), restored.digest())
        obj = {"products": [{"axes": {"BLOCK": [4, 8]}}, {"axes": {"BLOCK": [16]}}]}
        self.assertEqual(t.Space.parse(obj).configs, t.expand({"BLOCK": [4, 8, 16]}))
        for op in (
                lambda: t.expand({"A": [0, 0]}), lambda: t.expand({"A": list(range(9)), "B": list(range(9))}),
                lambda: t.expand(bogus=[0]), lambda: t.expand(backend=[]), lambda: t.Space(()),
                lambda: t.Space((t.Config(), t.Config())), lambda: t.Space((t.Config(), t.Config({"x": 3}))),
                lambda: t.Space(s.configs, ["BLOCK"]), lambda: t.Space(s.configs, ["x", "x"]),
                lambda: t.Space(s.configs, baseline=2), lambda: t.Budget(repetitions=-1),
                lambda: t.Policy(t.Budget(repetitions=2), t.Race(cuts=(2,))),
                lambda: t.Race(cuts=(2, 1)), lambda: t.Race(objective="wall_time")):
            with self.assertRaises(InvalidIR):
                op()

    def test_axis(self):
        geo = t.Geometry((t.Axis(("X", 2), "T"), t.Axis("b", cap="C"), t.Axis(5)))
        values = dict(X=23, T=8, b=12, C=3)
        self.assertEqual(geo(values).shape, (6, 3, 5))
        self.assertEqual(t.Geometry.parse(geo.describe()), geo)
        self.assertEqual(t.Geometry.parse([7, "T"])(values).shape, (7, 8, 1))
        for raw in ([], [1, 1, 1, 1], [{"extent": True}], [{"extent": "b", "cap": 0}],
                    [{"extent": 3, "block": 0}], [{"block": 3}]):
            with self.assertRaises(InvalidIR):
                t.Geometry.parse(raw)
        with self.assertRaises(InvalidIR):
            geo({})
        with self.assertRaises(InvalidIR):
            t.Axis((1 << 29, 1 << 29)).evaluate({})


class Planning(unittest.TestCase):
    def test_jit_binding(self):
        self.assertEqual(offset.name, "offset")
        args = vectors()
        binding = offset.bind(vector_grid, *args)
        first = binding.design.baseline
        self.assertEqual(first.grid.shape, (2, 1, 1))
        self.assertEqual(binding.design.compile(1).grid.shape, (1, 1, 1))
        self.assertEqual(first.input_names, ("x", "destination", "alpha"))
        cfg = offset.space.configs[0]
        self.assertEqual(cfg.options(first).block, 8)
        self.assertEqual(first.source.name, "offset")
        self.assertEqual(binding.design.bytes_per_case, 13*12+4)
        with self.assertRaises(InvalidIR):
            cfg.options(binding.design.compile(1))
        with self.assertRaises(InvalidIR):
            offset.bind(vector_grid, *args, BLOCK=8)
        with self.assertRaises(InvalidIR):
            offset.bind(vector_grid, *args, 8)
        with self.assertRaises(InvalidIR):
            offset[vector_grid](*args, launch=gpu.Reference(writeback=True))
        for space in (t.Space([t.Config({"x": 2})]), t.Space([t.Config()], ["unknown"])):
            with self.assertRaises(InvalidIR):
                t.Autotuned(offset.kernel, space)
        with self.assertRaises(InvalidIR):
            gpu.autotune([t.Config()])(lambda: 3)

    def test_grid_invocations(self):
        calls = []

        def shape(meta):
            self.assertEqual(set(meta), {"BLOCK", "count"})
            with self.assertRaises(TypeError):
                meta["count"] = 10
            calls.append(meta["BLOCK"])
            return vector_grid(meta)

        configs = t.expand({"BLOCK": (8, 16)}, num_warps=(1, 2), max_blocks=(1, 2))
        tuner = gpu.autotune(configs)(offset.kernel)
        request = tuner.design(shape, *vectors()).request
        self.assertEqual(calls, [8, 16])
        self.assertEqual(len(request.grids), 8)
        self.assertEqual(t.Request.parse(roundtrip(request.describe())), request)
        data = request.describe()
        data.pop("grids")
        data["grid"] = [{"extent": "count", "block": "BLOCK"}]
        self.assertEqual(t.Request.parse(data), request)
        data["grids"] = []
        with self.assertRaises(InvalidIR):
            t.Request.parse(data)
        with self.assertRaises(InvalidIR):
            replace(request, constexpr={"BLOCK": 4})

    def test_static_selection(self):
        design = scalar_design().design
        plan = t.select(design)
        self.assertTrue(plan.ready)
        self.assertEqual(plan.selected[0], 0)
        self.assertEqual(len(plan.selected), 4)
        self.assertEqual(len(plan.digest()), 64)
        self.assertEqual(plan.reservation.invocations, 12)
        row = plan.forecast(0)
        self.assertGreater(row.source_bytes, 0)
        self.assertEqual(row.max_local, 0)
        self.assertEqual(row.inactive_lanes, 9)
        self.assertEqual(row.score, sum(c.score for c in t.Breakdown.compute(design, 0).stages))
        with self.assertRaises(InvalidIR):
            replace(plan, selected=(0, 1))
        with self.assertRaises(InvalidIR):
            replace(plan, reservation=replace(plan.reservation, builds=0))
        args = vectors()
        self.assertEqual(offset.plan(vector_grid, *args).case_count, 1)

    def test_limits(self):
        for opt in ("oracle_work", "device_work", "max_arena", "max_stages", "arena_traffic",
                    "max_source_bytes", "corpus_bytes", "invocations"):
            with self.subTest(option=opt):
                design = scalar_design(budget=t.Budget(**{opt: 1})).design
                decision = t.select(design)
                self.assertFalse(decision.ready)
                self.assertTrue(all(opt.removeprefix("max_source_") in rejection.details
                                    or opt == "max_source_bytes" for rejection in decision.rejected))
                with self.assertRaises(CapacityError):
                    decision.check()
        choice = t.select(scalar_design(budget=t.Budget(builds=2)).design)
        self.assertEqual(len(choice.selected), 2)
        self.assertEqual([r.reason for r in choice.rejected], ["budget", "budget"])

    def test_compilation_rejection(self):
        configs = t.expand({"choose": (0, 1, 2, 3)})
        args = tuple(TensorType((1,), "fp32") for _ in range(3))
        entries = gpu.autotune(configs)(change_io).plan(1, *args)
        self.assertEqual(entries.selected, (0,))
        self.assertEqual(len(entries.rejected), 3)
        self.assertIn("input set", entries.rejected[0].details)
        self.assertIn("output set", entries.rejected[1].details)
        self.assertIn("invalid choice", entries.rejected[2].details)
        with self.assertRaises(InvalidIR):
            entries.forecast(2)
        configs = [gpu.Config(backend="wmma"), gpu.Config()]
        required = gpu.autotune(configs)(vector_copy)
        args = (TensorType((4,), "fp32"),)*2 + (4,)
        with self.assertRaisesRegex(CapacityError, "required baseline"):
            required.plan(1, *args).check()
        optional = gpu.autotune(configs, policy=t.Policy(race=t.Race(include_baseline=False)))(vector_copy)
        trial = optional.plan(1, *args)
        trial.check()
        self.assertEqual(trial.selected, (1,))

    def test_same_binary(self):
        configs = t.expand({"BLOCK": [16]}, max_blocks=(32, 48), schedule=("source", "auto"))
        planned = gpu.autotune(configs)(offset.kernel).plan(vector_grid, *vectors())
        same = [item for item in planned.rejected if item.reason == "equivalent"]
        self.assertGreaterEqual(len(same), 2)
        for item in same:
            original = planned.forecast(item.equivalent)
            self.assertEqual(original.binary_key, planned.forecast(item.index).binary_key)

    def test_cooperative_sweep(self):
        args, expected = matrix_product()
        configs = t.expand({"BK": (16,)}, backend=("scalar", "shared", "wmma"))
        tuner = gpu.autotune(configs, key=["M", "N", "K"])(matmul)
        call = tuner.bind(matrix_grid, *args)
        data = t.Case.snapshot(call.design, call.arguments, expected={"result": expected})
        checked = t.prepare(t.Corpus(call.design, [data]))
        self.assertEqual(len(checked.comparisons), 3)
        self.assertEqual(len(checked.digest()), 64)
        summary = checked.selection.forecast(2)
        self.assertEqual((summary.dxa_issues, summary.descriptor_writes, summary.matrix_stages), (4, 20, 2))
        self.assertEqual(checked.selection.forecast(0).matrix_stages, 0)
        self.assertGreater(checked.selection.forecast(1).max_local, 0)
        for i in range(3):
            self.assertEqual(checked.comparisons[i][0].supplied.exact_tensors, 1)
        detail = t.Breakdown.compute(call.design, 1).describe()
        self.assertEqual(sum(item["execution"] == "shared" for item in detail["stages"]), 2)
        self.assertTrue(all(item["resident_per_core"] > 0 for item in detail["stages"]))
        self.assertEqual(t.select(call.design).selected, checked.selection.selected)


class CorpusChecks(unittest.TestCase):
    def test_snapshot_and_key(self):
        invocation = scalar_design(key=("x", "alpha", "count"))
        design = invocation.design
        args = invocation.arguments
        expected = args["x"]*4 + args["destination"]
        first = t.Case.snapshot(design, args, expected={"destination": expected})
        args["destination"][:] = -80
        args["x"][:] = -1
        changed = t.Case.snapshot(design, args, name="changed")
        self.assertNotEqual(changed.inputs["destination"], first.inputs["destination"])
        self.assertEqual(first.key(design), changed.key(design))
        self.assertNotEqual(t.Corpus(design, [first]).digest(), t.Corpus(design, [changed]).digest())
        another = t.Case.snapshot(design, {**args, "alpha": 9}, name="another")
        self.assertNotEqual(first.key(design), another.key(design))
        with self.assertRaisesRegex(InvalidIR, "tuning key"):
            t.Corpus(design, [first, another])
        with self.assertRaisesRegex(InvalidIR, "duplicate"):
            t.Corpus(design, [first, first])
        with self.assertRaises(InvalidIR):
            t.Corpus(design, [replace(first, inputs={})])
        corpus = t.Corpus(design, [first, changed])
        self.assertEqual(corpus.nbytes, 2*design.bytes_per_case + expected.nbytes)
        result = t.prepare(corpus)
        np.testing.assert_array_equal(result.golden[0].outputs["destination"].array(), expected)
        recorder = Recorder(result)
        with self.assertRaisesRegex(InvalidIR, "incomplete"):
            recorder.finish()
        with self.assertRaises(InvalidIR):
            recorder.add(None)

    def test_semantic_disagreement(self):
        choices = t.expand({"adjust": [0, 1]})
        bound = gpu.autotune(choices)(different).bind(1, np.arange(8, dtype="i4"), TensorType((8,), "i32"))
        case = t.Case.snapshot(bound.design, bound.arguments)
        with self.assertRaisesRegex(t.Disagreement, "vs baseline") as error:
            t.prepare(t.Corpus(bound.design, [case]))
        self.assertEqual(error.exception.variant, 1)
        self.assertEqual(error.exception.comparisons[0].unacceptable, 8)
        bad = replace(case, expected={"dest": Tensor.from_array(np.zeros(8, dtype=np.int32))})
        with self.assertRaisesRegex(t.Disagreement, "baseline vs supplied"):
            t.prepare(t.Corpus(bound.design, [bad]))
        with self.assertRaisesRegex(InvalidIR, "exactly"):
            t.Case.snapshot(bound.design, bound.arguments, expected={"x": np.zeros(8)})

    def test_tolerance(self):
        choices = t.expand({"adjust": [0., 1.e-6]})
        opts = t.Policy(tolerance=rv64.Tolerance(atol=1.e-5))
        tuned = gpu.autotune(choices, policy=opts)(different)
        bound = tuned.bind(1, np.arange(8, dtype="f"), TensorType((8,), "fp32"))
        case = t.Case.snapshot(bound.design, bound.arguments)
        results = t.prepare(t.Corpus(bound.design, [case]))
        self.assertGreater(results.comparisons[1][0].baseline.max_absolute_finite, 0.)
        with self.assertRaises(t.Disagreement):
            vcopy = gpu.autotune([gpu.Config()], policy=opts)(vector_copy)
            args = vcopy.bind(1, np.zeros(8, dtype="f"), TensorType((8,), "fp32"), 8)
            bad = t.Case.snapshot(args.design, args.arguments, expected={"result": np.full(8, 1.e-6, "f")})
            t.prepare(t.Corpus(args.design, [bad]))

    def test_workload_caps(self):
        bound = scalar_design(budget=t.Budget(corpus_bytes=13*12+4))
        one = t.Case.snapshot(bound.design, bound.arguments)
        self.assertEqual(t.Corpus(bound.design, [one]).nbytes, 160)
        with self.assertRaises(CapacityError):
            t.Corpus(bound.design, [one, replace(one, name="again")])
        with self.assertRaises(CapacityError):
            t.Case.snapshot(bound.design, bound.arguments, expected={"destination": vectors()[0]})
        with self.assertRaises(CapacityError):
            t.Corpus.read(bound.design, [{"name": "first", "inputs": "does-not-exist"},
                                         {"name": "other", "inputs": "does-not-exist"}])

    def test_file_roundtrip(self):
        bound = scalar_design()
        expected = bound.arguments["x"]*4 + bound.arguments["destination"]
        one = t.Case.snapshot(bound.design, bound.arguments, expected={"destination": expected})
        other = t.Case.snapshot(bound.design, {**bound.arguments, "alpha": -3}, name="negative", weight=2)
        corpus = t.Corpus(bound.design, [one, other])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "corpus"
            digest = t.save_calibration(corpus, root)
            with self.assertRaisesRegex(InvalidIR, "supplied digest"):
                t.load_calibration(bound.design, root, expected_sha256="a"*64)
            restored = t.load_calibration(bound.design, root, expected_sha256=digest)
            self.assertEqual(corpus.digest(), restored.digest())
            self.assertEqual(restored.cases, corpus.cases)
            request = Path(tmp) / "request.json"
            bound.design.request.write(request)
            self.assertEqual(t.Request.read(request), bound.design.request)
            with self.assertRaises(FileExistsError):
                bound.design.request.write(request)
            (root/"extra").touch()
            with self.assertRaisesRegex(InvalidIR, "unexpected"):
                t.load_calibration(bound.design, root)

    def test_archived_constant_kernel(self):
        kernel = gpu.from_source("""
            def fill(x):
                i = tl.arange(0, 4)
                tl.store(x + i, i)
        """)
        bound = gpu.autotune([gpu.Config()])(kernel).bind(1, TensorType((4,), "i32"))
        case = t.Case.snapshot(bound.design, {})
        corpus = t.Corpus(bound.design, [case])
        self.assertFalse(case.inputs)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "samples"
            t.save_calibration(corpus, root)
            self.assertEqual(t.load_calibration(bound.design, root).describe(), corpus.describe())

    def test_store_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "studies"
            store = t.Store(path)
            self.assertEqual(store.inventory().nbytes, 0)
            (path / "unknown").touch()
            with self.assertRaises(InvalidIR):
                store.inventory()
            path.chmod(0o755)
            with self.assertRaisesRegex(InvalidIR, "private"):
                t.Store(path)
            link = Path(tmp) / "link"
            link.symlink_to(path)
            with self.assertRaises(InvalidIR):
                t.Store(link)


class Racing(unittest.TestCase):
    def test_integer_statistics(self):
        big = (1 << 62) + 71
        data = t.Distribution.of([big+3, big, big+3, big+1])
        self.assertEqual(data.twice_median, 2*big+4)
        self.assertEqual(data.p95, big+3)
        self.assertEqual(data.spread, 3)
        self.assertEqual(data.four_times_mad, 4)
        data = t.Distribution.of(list(range(100, 200)))
        self.assertEqual((data.p90, data.p95), (189, 194))
        self.assertEqual(t.Distribution.of([7]).four_times_mad, 0)
        for invalid in ([], [1, 0], [True], [1., 1]):
            with self.assertRaises(InvalidIR):
                t.Distribution.of(invalid)

    def test_interleaving(self):
        for n, count in product(range(1, 7), range(1, 5)):
            active = tuple(range(n))
            first = {i: [] for i in range(count)}
            for number in range(1, n+1):
                trial = t.trials(active, count, number, warmup=False, start=9)
                self.assertEqual(set((x.case, x.index) for x in trial),
                                 set(product(range(count), active)))
                for i in range(count):
                    entries = [x for x in trial if x.case == i]
                    first[i].append(entries[0].index)
                self.assertEqual(tuple(t.ordinal for t in trial), tuple(range(9, 9+n*count)))
            self.assertTrue(all(len(set(values)) == n for values in first.values()))
        with self.assertRaises(InvalidIR):
            t.trials((1, 1), 2, 1, warmup=True)

    def test_cut_points(self):
        def record(index, score):
            return t.Standing(index, (t.CaseStats.measure(0, 1, [score], [7]),), "cycles")

        results = tuple(record(i, value) for i, value in enumerate((110, 102, 101, 400, 100)))
        self.assertEqual(t.advance(results, t.Race()), tuple(range(5)))
        race = t.Race(cuts=(1,), factor=3)
        record = t.Round.finish(results, race)
        self.assertEqual(record.survivors, (2, 4))
        self.assertEqual(record.eliminated, (1, 0, 3))
        self.assertEqual(t.advance(results, replace(race, margin_ppm=20_000)), (1, 2, 4))
        self.assertEqual(t.advance(results, replace(race, margin_ppm=100_000)), (0, 1, 2, 4))
        with self.assertRaises(InvalidIR):
            t.rank((*results, results[0]))

    def test_objectives(self):
        def value(index, cycles, work):
            stats = t.CaseStats.measure(0, 2, cycles, work)
            return t.Standing(index, (stats,), "cycles")

        points = [value(0, [11, 11, 11], [7]*3), value(1, [8, 7, 20], [9]*3),
                  value(2, [20]*3, [6]*3)]
        for target, index in (("cycles", 1), ("tail", 0), ("instructions", 2), ("balanced", 1)):
            result = t.rank(tuple(replace(p, objective=target) for p in points))
            self.assertEqual(result[0].index, index)
