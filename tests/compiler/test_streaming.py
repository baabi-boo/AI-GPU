# SPDX-License-Identifier: Apache-2.0
"""Geometry, bounds, graph policies and disk-backed Einstein contractions."""

from collections import Counter, defaultdict
from dataclasses import replace
from itertools import permutations, product
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import InvalidIR, Tensor, TensorType as T, frontend, rv64, streaming as st
from aigpu_cc import autodiff as ad, reference
from aigpu_cc.ir import ArithmeticFault
from aigpu_cc.passes import einsum as es
from aigpu_sdk.weights import CheckpointError, open_weights


GEMM = es.Equation("ij,jk->ik", [T((3, 4), "fp16"), T((4, 5), "fp16", "column")])
WIDTHS = {"i": 2, "j": 2, "k": 2}
DIAGONAL = es.Equation("ii,ij->j", [T((3, 3), "bf16", "column"), T((1, 4), "fp16")])
BATCH = es.Equation("...ij,...jk->...ik", [
    T((3, 2, 3), "fp16", "column"), T((1, 3, 4), "bf16"),
])
CHAIN = es.Equation("ab,cb,ac,ad->d", [
    T((2, 4), "fp16"), T((3, 4), "fp16"), T((2, 3), "fp32"), T((2, 2), "bf16"),
])


def random_data(plan, seed=5521):
    rng = np.random.default_rng(seed)
    return {p.name: Tensor.from_array(rng.integers(-3, 4, p.type.shape)/4, p.type)
            for p in plan.inputs}


def samples():
    yield GEMM, WIDTHS
    yield DIAGONAL, {"i": 2, "j": 2}
    yield BATCH, {"@0": 2, "j": 2, "k": 3}
    yield CHAIN, {"b": 2, "c": 2}
    yield es.Equation("->", [T((), "bf16")]), {}
    yield es.Equation("ab->ab", [T((2, 3), "fp32")]), {"b": 1}
    yield es.Equation("i...i,...j->j", [
        T((5, 2, 5), "fp16"), T((2, 3), "fp32", "column"),
    ]), {"i": 2, "@0": 1}
    yield es.Equation("ij,kl->jikl", [
        T((3, 4), "fp16"), T((2, 3), "fp16"),
    ]), {"j": 2, "l": 2}
    yield es.Equation("iii,j->", [
        T((2, 2, 2), "fp32"), T((4,), "fp32"),
    ]), {"j": 2, "i": 1}
    yield es.Equation("...i,...i,->...", [
        T((2, 3, 2), "fp32"), T((3, 1), "bf16"), T((), "fp16"),
    ]), {"@1": 2, "i": 1}


class Geometry(unittest.TestCase):
    def test_mixed_radix(self):
        for eq, widths in samples():
            for order in (tuple(eq.sizes), tuple(reversed(eq.sizes))):
                grid = st.Grid(eq, widths, order=order)
                coverage = Counter()
                variants = Counter()
                shapes = defaultdict(set)
                for item in grid:
                    variants[item.variant] += 1
                    shapes[item.variant].add(item.extents)
                    points = [range(start, start+length)
                              for start, length in zip(item.origin, item.extents)]
                    for coord in product(*points):
                        self.assertEqual(grid.index(dict(zip(order, coord))), item.index)
                        coverage[coord] += 1
                self.assertEqual(len(coverage), prod(eq.sizes.values()))
                self.assertTrue(all(n == 1 for n in coverage.values()))
                self.assertEqual(len(variants), grid.variants)
                self.assertEqual(variants, {tile.variant: count for tile, count in grid.catalog()})
                self.assertTrue(all(len(x) == 1 for x in shapes.values()))

    def test_revisits(self):
        for eq, widths in samples():
            grid = st.Grid(eq, widths)
            inputs, outputs = grid.ports(True)
            for p in inputs+outputs:
                visits = defaultdict(list)
                for item in grid:
                    visits[p.window(item)].append(item)
                self.assertEqual(len(visits)*p.visits, grid.count)
                for sequence in visits.values():
                    self.assertEqual(len(sequence), p.visits)
                    self.assertEqual([t for t in sequence if p.first(t)], sequence[:1])
                    self.assertEqual([t for t in sequence if p.last(t)], sequence[-1:])

    def test_diagonal(self):
        grid = st.Grid(DIAGONAL, {"i": 2, "j": 2})
        _, outputs = grid.ports(True)
        last = grid.at(grid.count-1)
        self.assertEqual(outputs[1].window(last).start, (2, 2))
        self.assertEqual(outputs[1].window(last).stop, (3, 3))
        self.assertEqual(outputs[2].window(last).start, (0, 2))
        self.assertEqual(outputs[2].window(last).stop, (1, 4))
        self.assertEqual([p.visits for p in outputs], [2, 2, 2])

    def test_invalid_geometry(self):
        for key in ("missing", "I", 0, "@0"):
            with self.assertRaises(InvalidIR):
                st.Grid(GEMM, {key: 1})
        for size in (True, None, 0, 4, 1.5):
            with self.assertRaises(InvalidIR):
                st.Grid(GEMM, {"i": size})
        for order in ("ijk", ("j", "j", "k"), (), [[], "i", "j"]):
            with self.assertRaises(InvalidIR):
                st.Grid(GEMM, {}, order=order)
        grid = st.Grid(GEMM, WIDTHS)
        for i in (True, -1, grid.count):
            with self.assertRaises(InvalidIR):
                grid.at(i)
        for point in ({"i": 1}, {"i": 1, "j": 2, "k": 5}):
            with self.assertRaises(InvalidIR):
                grid.index(point)

    def test_large_domain(self):
        n = 2**18
        eq = es.Equation("i,j,k,l,m,n->", [T((n,), "fp16")]*6)
        grid = st.Grid(eq, {k: 1 for k in eq.sizes})
        self.assertEqual(grid.count, 2**108)
        self.assertEqual(grid.at(grid.count-1).origin, (n-1,)*6)
        with self.assertRaisesRegex(st.Exceeded, "tiles"):
            st.Plan(eq, grid.widths)

    def test_upper_bounds(self):
        plan = st.Plan(GEMM, WIDTHS, gradients=True)
        demand = plan.traffic.demand
        values = {
            "tiles": 12, "variants": 4, "state_bytes": 376,
            "arguments_bytes": 227, "tensor_bytes": 16, "window_bytes": 16,
            "window_runs": 2, "work": demand.work, "runs": 300,
            "transfer_bytes": plan.traffic.transfer_bytes,
            "disk_bytes": plan.traffic.disk_bytes,
        }
        narrow = st.Limits(**values)
        self.assertEqual(st.Plan(GEMM, WIDTHS, gradients=True, limits=narrow).traffic, plan.traffic)
        for key, value in values.items():
            with self.subTest(key=key), self.assertRaises(st.Exceeded) as ex:
                st.Plan(GEMM, WIDTHS, gradients=True, limits=replace(narrow, **{key: value-1}))
            self.assertEqual(ex.exception.name, key)
        self.assertEqual(plan.traffic.layout.payload, 188)
        self.assertEqual(demand.io, st.IO(272, 848, 848, 60, 120, 120))
        self.assertEqual(plan.inspect(0)["updates"][1]["planes"], ("dx0", "error_dx0"))
        self.assertEqual(plan.inspect(11)["updates"][1]["first_byte"], 40)

    def test_graph_limits_after_partition(self):
        # A global multiply is unaffordable. Each leaf still fits.
        policy = es.Policy(limits=es.Limits(flops=16))
        with self.assertRaises(es.Infeasible):
            es.Plan(GEMM, policy)
        plan = st.Plan(GEMM, WIDTHS, policy=policy)
        self.assertEqual(plan.grid.count, 12)
        self.assertEqual(plan.path, (0, 1))
        frozen = st.parse(st.serialize(plan))
        self.assertTrue(all(v.program.plan.specified for v in frozen.variants))
        self.assertEqual(plan.digest(), frozen.digest())
        with self.assertRaises(CheckpointError):
            st.Plan(GEMM, WIDTHS, export=st.Export(shard_bytes=59))

    def test_rv64_limits(self):
        plan = st.Plan(GEMM, WIDTHS, gradients=True)
        native = st.Native(plan)
        report = native.describe()
        for key in ("invocations", "launches", "estimated_work", "arena_traffic"):
            with self.subTest(key=key), self.assertRaisesRegex(st.Exceeded, key):
                st.Native(plan, quota=replace(native.quota, **{key: report[key]-1}))
        self.assertGreater(native.launches, plan.grid.count)
        self.assertEqual(native.arena_traffic, sum(k.arena*k.invocations*2 for k in native.kernels))
        with self.assertRaises(InvalidIR):
            st.Native(plan, options=None)

    def test_no_implicit_host_dispatch(self):
        identity = st.Plan(es.Equation("i->i", [T((2,), "fp32")]), {})
        with self.assertRaises(InvalidIR):
            st.Native(identity)

    def test_policy_checks(self):
        for kwargs in ({"gradients": 1}, {"differentiation": ad.Policy()}, {"limits": {}},
                       {"policy": {}}, {"compensated": 2}, {"export": None},
                       {"gradients": True, "differentiation": 1}):
            with self.assertRaises(InvalidIR):
                st.Plan(GEMM, WIDTHS, **kwargs)
        for constructor in (lambda: st.Limits(tiles=0), lambda: st.Export(chunk_bytes=0),
                            lambda: st.Quota(launches=True)):
            with self.assertRaises(InvalidIR):
                constructor()


class Files(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.inputs = self.root/"inputs"
        self.output = self.root/"output"

    def execute(self, plan, *, data=None, output=None):
        if not self.inputs.exists():
            frontend.write_checkpoint(self.inputs, random_data(plan) if data is None else data)
        return st.interpret(plan, self.inputs, self.output if output is None else output)


class Execution(Files):
    def test_all_values_and_pullbacks(self):
        for i, (eq, widths) in enumerate(samples()):
            for gradients in (False, True):
                options = dict(gradients=gradients, order=tuple(reversed(eq.sizes)))
                plan = st.Plan(eq, widths, **options)
                with self.subTest(equation=eq.expression, gradients=gradients):
                    self.assertEqual(plan.digest(), st.parse(st.serialize(plan)).digest())
                    directory = self.root/f"example-{i}-{gradients}"
                    directory.mkdir()
                    source = directory/"source"
                    target = directory/"result"
                    values = random_data(plan)
                    frontend.write_checkpoint(source, values)
                    result = st.interpret(plan, source, target)
                    result.verify(plan)
                    self.assertEqual(result.tiles_per_variant, tuple(v.count for v in plan.variants))
                    tolerance = rv64.Tolerance(atol=1.e-30)
                    report = st.check(plan, source, target, tolerance=tolerance).require()
                    self.assertEqual(len(report.comparisons), len(plan.outputs))
                    self.assertTrue(all(c.max_absolute_finite == 0 for c in report.comparisons))
                    # Also compare the independent NumPy evaluator.
                    with open_weights(target) as store:
                        if "i...i" not in eq.expression:
                            arrays = [values[f"x{k}"].array() for k in range(len(eq.terms))]
                            expected = np.einsum(eq.expression, *arrays, dtype=np.float64)
                            np.testing.assert_array_equal(store.array("value"), expected)

    def test_all_loop_orders(self):
        plan = st.Plan(GEMM, WIDTHS, gradients=True)
        left = self.execute(plan)
        for j, labels in enumerate(permutations(plan.grid.names)):
            other = st.Plan(GEMM, WIDTHS, gradients=True, order=labels)
            result = self.execute(other, output=self.root/str(j))
            self.assertEqual(left.checkpoint.digests, result.checkpoint.digests)

    def test_strict_window_limit(self):
        plan = st.Plan(GEMM, WIDTHS, gradients=True, limits=st.Limits(window_bytes=16),
                       export=st.Export(shard_bytes=80, chunk_bytes=3))
        seen = []
        with patch("aigpu_sdk.weights.WeightStore.raw", side_effect=AssertionError("whole operand")):
            frontend.write_checkpoint(self.inputs, random_data(plan), max_shard_bytes=60)
            receipt = st.interpret(plan, self.inputs, self.output, observer=seen.append)
        by_file = sum(p.stat().st_size for p in self.output.iterdir())
        self.assertEqual(plan.traffic.layout.total, by_file)
        self.assertEqual(len(receipt.checkpoint.shards), 3)
        self.assertEqual(seen[-1].trace_sha256, receipt.trace_sha256)
        self.assertEqual(len({i.trace_sha256 for i in seen}), plan.grid.count)
        receipt.verify(plan)
        with self.assertRaises(InvalidIR):
            replace(receipt, trace_sha256="0"*64).verify(plan)
        with self.assertRaises(InvalidIR):
            replace(receipt, tiles_per_variant=()).verify(plan)
        with self.assertRaises(InvalidIR):
            receipt.verify(st.Plan(GEMM, WIDTHS))
        with self.assertRaisesRegex(InvalidIR, "verification payload"):
            st.check(plan, self.inputs, self.output, max_bytes=32)

    def test_cancellation(self):
        eq = es.Equation("i->", [T((3,), "fp32")])
        data = {"x0": Tensor.from_array([2**26, 1., -2**26], dtype="fp32")}
        for enabled in (False, True):
            plan = st.Plan(eq, {"i": 1}, compensated=enabled)
            output = self.root/str(enabled)
            self.execute(plan, data=data, output=output)
            with open_weights(output) as store:
                self.assertEqual(store.array("value").item(), float(enabled))
            self.assertEqual(st.check(plan, self.inputs, output).passed, enabled)

    def test_untouched_blocks(self):
        plan = st.Plan(DIAGONAL, {"i": 1, "j": 2}, gradients=True)
        data = random_data(plan)
        # No window includes this off-diagonal position.
        matrix = data["x0"].array().copy()
        matrix[0, 1] = np.nan
        data["x0"] = Tensor.from_array(matrix, DIAGONAL.terms[0].type)
        self.execute(plan, data=data)
        with open_weights(self.output) as store:
            self.assertEqual(float(store.array("dx0")[0, 1]), 0.)
        self.assertTrue(st.check(plan, self.inputs, self.output, tolerance=rv64.Tolerance(atol=1.e-20)).passed)

    def test_cancel_before_publish(self):
        plan = st.Plan(GEMM, WIDTHS)
        frontend.write_checkpoint(self.inputs, random_data(plan))

        def stop(info):
            self.assertFalse(self.output.exists())
            if info.tile.index == 6:
                raise RuntimeError("interrupted")

        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            st.interpret(plan, self.inputs, self.output, observer=stop)
        self.assertEqual(tuple(self.root.iterdir()), (self.inputs,))
        receipt = self.execute(plan)
        receipt.verify(plan)
        with self.assertRaises(FileExistsError):
            self.execute(plan)
        receipt.verify(plan)

    def test_changed_shard(self):
        plan = st.Plan(GEMM, WIDTHS)
        frontend.write_checkpoint(self.inputs, random_data(plan))
        source = self.inputs/"model.safetensors"

        def change(info):
            self.assertEqual(info.tile.index, 0)
            source.rename(self.root/"retired")
            source.write_bytes((self.root/"retired").read_bytes())

        with self.assertRaisesRegex(CheckpointError, "changed"):
            st.interpret(plan, self.inputs, self.output, observer=change)
        self.assertFalse(self.output.exists())

    def test_nonfinite_input(self):
        plan = st.Plan(GEMM, WIDTHS, gradients=True)
        values = random_data(plan)
        seed = values["seed"].array().copy()
        seed[-1, -1] = np.inf
        values["seed"] = Tensor.from_array(seed, dtype="fp32")
        with self.assertRaisesRegex(ArithmeticFault, "nonfinite"):
            self.execute(plan, data=values)
        self.assertEqual(tuple(self.root.iterdir()), (self.inputs,))

    def test_nonfinite_merge(self):
        eq = es.Equation("i->", [T((2,), "fp32")])
        data = {"x0": Tensor.splat(eq.terms[0].type, 3.e38)}
        plan = st.Plan(eq, {"i": 1})
        with self.assertRaisesRegex(ArithmeticFault, "tile 1"):
            self.execute(plan, data=data)
        self.assertFalse(self.output.exists())

    def test_reject_prelaunch(self):
        plan = st.Plan(GEMM, WIDTHS, gradients=True)
        with self.assertRaisesRegex(InvalidIR, "element limit"):
            st.interpret(plan, self.inputs, self.output, limits=reference.Limits(max_elements=3))
        with self.assertRaises(TypeError):
            st.interpret(plan, self.inputs, self.output, observer=3)
        with self.assertRaises(InvalidIR):
            st.Native(plan).run(self.inputs, self.output, None, None)
        with self.assertRaisesRegex(InvalidIR, "keys"):
            self.execute(plan, data={"x0": random_data(plan)["x0"]})

    def test_wrong_precision(self):
        plan = st.Plan(GEMM, WIDTHS)
        values = random_data(plan)
        values["x0"] = Tensor.splat(plan.inputs[0].type.cast("fp32"), 1.)
        with self.assertRaisesRegex(InvalidIR, "expected F16"):
            self.execute(plan, data=values)


if __name__ == "__main__":
    unittest.main()
