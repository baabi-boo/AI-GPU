# SPDX-License-Identifier: Apache-2.0
"""Live private boards, all seven native data operations and full replica checks."""

from copy import copy
from itertools import product

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_ccl.replicated as rp
import aigpu_drm as d
import aigpu_drm.tensor as t
from managed_case import Case, equal, schema, tensors


def operands(rank):
    return {
        "a": np.array(rank - 1., "<f2"),
        "b": np.array([rank, -1, 1 + rank], "i1"),
        "c": np.array([2 + rank, 1 - rank], "<f2"),
        "d": (np.arange(30).reshape(2, 3, 5) % 7 - 1.5 * rank).astype("<f4"),
        "e": np.arange(-rank, 3 - rank).astype("<f4"),
    }


def reference(data, ownership):
    expected = {}
    for name, policy in ownership.rules.items():
        arrays = np.stack([item[name] for item in data]).astype(np.float64)
        fn = {"sum": np.sum, "product": np.prod, "maximum": np.max, "minimum": np.min,
              "mean": np.mean}[policy.operation]
        value = fn(arrays, axis=0)
        fmt = ownership.result[name].scalar.dtype
        if fmt.kind == "i":
            info = np.iinfo(fmt)
            value = np.clip(np.rint(value), info.min, info.max)
        expected[name] = np.array(value, dtype=fmt)
    return expected


class Operations(Case):
    def execute(self, plan, sources, *, bits=False, tag=152):
        parts = []
        for rank, lease in enumerate(self.leases):
            local = plan.input(rank)
            data = local.extract(sources[rank], bits=bits)
            parts.append(self.own(local.upload(lease if data else None, data, bits=bits)))
        with c.Topology.uniform(self.size) as topology:
            forecast = plan.predict(topology, self.groups[0].options)
        values = self.run_ranks(lambda i: plan.run(self.groups[i], parts[i],
                                                   self.leases[i] if plan.output(i).names else None,
                                                   versions=parts[i].versions(), call=c.Call(tag)))
        for rank, value in enumerate(values):
            forecast.check(value.receipt)
            self.receipt(value.receipt, rank, tag)
            self.assertEqual(value.shard.local, plan.output(rank))
            self.assertEqual(value.work.read, plan.input(rank).logical_bytes)
            self.assertEqual(value.work.write, plan.output(rank).logical_bytes)
            self.assertEqual(len([s for s in value.receipt.stages if s.totals]), len(plan.buckets))
            self.assertEqual(value.receipt.tensor_totals.transfers, forecast.transfers)
            self.assertEqual(sum(item.sent_bytes for item in forecast.endpoints), forecast.payload_bytes)
            equal(parts[rank].arrays(bits=bits), plan.input(rank).extract(sources[rank], bits=bits))
            self.boards[rank].audit()
        return values

    def test_mixed_copy_operations(self):
        self.start(4)
        global_values = tensors()
        types = schema(global_values)
        tiled = c.MeshLayout(("i", "j"), (2, 2), (1, 3, 0, 2))
        layout = m.Placement.partition(types, 4, {"gain": 0, "bias": 0}, root=2)
        layout = m.Placement({**layout, "kernel": m.Field.tiled((2, 3, 9), "float16", tiled, (2, 1))})
        for op in ("all_gather", "scatter", "gather", "broadcast"):
            with self.subTest(operation=op):
                root = 0 if op == "all_gather" else 3
                plan = rp.ReplicaPlan(layout, op, root=root, limits=rp.BucketLimits(19))
                results = self.execute(plan, [global_values] * 4)
                self.assertGreater(len(plan.buckets), 8)
                for i, value in enumerate(results):
                    if op in ("broadcast", "all_gather"):
                        expected = global_values
                    elif op == "gather":
                        expected = global_values if i == root else {}
                    else:
                        expected = layout.local(i).extract(global_values)
                    with copy(value) as held:
                        value.close()
                        equal(held.shard.arrays(), expected)
                        self.assertEqual(held.receipt.tensor_totals.combined_elements, 0)

    def test_heterogeneous_numeric(self):
        self.start()
        data = [operands(i) for i in range(3)]
        layout = m.Placement.partition(schema(data[0]), 3, {"b": 0, "c": 0, "d": 2}, root=1)
        for op, promote in product(("reduce", "reduce_scatter", "all_reduce"), (False, True)):
            root = 1 if op == "reduce" else 0
            methods = ("sum", "mean", "product", "minimum", "maximum")
            policies = {name: rp.Reduction(rule, promote=promote)
                        for name, rule in zip(layout, methods, strict=True)}
            with self.subTest(operation=op, promote=promote):
                plan = rp.ReplicaPlan(layout, op, root=root, reductions=policies, limits=rp.BucketLimits(25))
                results = self.execute(plan, data)
                expected = reference(data, plan.ownership)
                for rank, result in enumerate(results):
                    local = plan.output(rank).extract(expected)
                    equal(result.shard.arrays(), local)
                    self.assertEqual(result.receipt.tensor_totals.combined_elements,
                                     sum(x.size for x in data[0].values()) * 2)

    def test_bf16_without_extension(self):
        self.start(2)
        mapping = m.Placement({"w": m.Field.balanced((3, 5), t.Scalar.BF16, 2, axis=1)})
        values = [np.full((3, 5), x, "f4") for x in (1., .5)]
        bits = [{"w": np.right_shift(x.view("<u4"), 16).astype("<u2")} for x in values]
        for promote in (False, True):
            plan = rp.ReplicaPlan(mapping, "all_reduce", reductions=rp.Reduction(promote=promote),
                                  limits=rp.BucketLimits(13))
            results = self.execute(plan, bits, bits=True)
            dtype, value = ("<u4", 0x3fc00000) if promote else ("<u2", 0x3fc0)
            for result in results:
                equal(result.shard.arrays(bits=True), {"w": np.full((3, 5), value, dtype=dtype)})

    def test_empty_shards(self):
        self.start(3)
        values = {"one": np.array(6, np.float32)}
        placement = m.Placement.partition(schema(values), 3, root=2)
        reduce = rp.ReplicaPlan(placement, "reduce_scatter")
        scattered = self.execute(reduce, [values] * 3)
        self.assertEqual([x.shard.empty for x in scattered], [True, True, False])
        gather = rp.ReplicaPlan(placement, "all_gather")
        full = self.run_ranks(lambda i: gather.run(self.groups[i], scattered[i].shard, self.leases[i]))
        for result in full:
            equal(result.shard.arrays(), {"one": np.array(18, dtype="<f4")})

    def test_zero_signs(self):
        self.start(2)
        for method, expected in (("minimum", 0x80000000), ("maximum", 0)):
            data = [{"w": np.array([x], "f4")} for x in (-0., +0.)]
            plan = rp.ReplicaPlan(m.Placement.partition(schema(data[0]), 2), "all_reduce",
                                  reductions=rp.Reduction(method))
            for result in self.execute(plan, data):
                self.assertEqual(result.shard.arrays(bits=True)["w"].item(), expected)

    def test_saturation(self):
        self.start(2)
        arrays = [{"one": np.array([127, -128, 0, 1], "i1")}] * 2
        mapping = m.Placement.partition(schema(arrays[0]), 2)
        plan = rp.ReplicaPlan(mapping, "all_reduce", reductions=rp.Reduction(overflow="saturate"))
        results = self.execute(plan, arrays)
        for result in results:
            np.testing.assert_array_equal(result.shard.arrays()["one"], [127, -128, 0, 2])
            self.assertEqual(result.receipt.tensor_totals.saturated_elements, 4)
            self.assertEqual(sum(stage.saturated for stage in result.receipt.stages), 2)

    def test_stable_immutable_replay(self):
        self.start(2)
        arrays = operands(0)
        plan = rp.ReplicaPlan(m.Placement.partition(schema(arrays), 2), "broadcast")
        results = self.execute(plan, [arrays] * 2)
        backups = [self.own(result.shard.freeze()) for result in results]
        with results[0].shard.bundle() as data, data.at("a") as first:
            first.write(np.array(7., dtype="f2"))
        originals = self.run_ranks(lambda i: plan.compare(self.groups[i], backups[i]))
        self.assertTrue(all(x.equal for x in originals))
        changed = self.run_ranks(lambda i: plan.compare(self.groups[i], results[i].shard))
        for report in changed:
            mismatch, = report.differences
            self.assertEqual((mismatch.rank, mismatch.name, mismatch.coordinate), (1, "a", ()))

    def test_diagnostic(self):
        self.start(3)
        data = tensors()
        mapping = m.Placement.partition(schema(data), 3, {"kernel": 1, "bias": 0}, root=2)
        plan = rp.ReplicaPlan(mapping, "broadcast", root=2, limits=rp.BucketLimits(17))
        inputs = []
        for i in range(3):
            values = tensors()
            if i == 0:
                values["gain"].view("<u4")[0] ^= 1
            if i == 1:
                values["kernel"][1, 2, 8] = -2.75
            inputs.append(self.own(plan.output(i).upload(self.leases[i], values)))
        reports = self.run_ranks(lambda i: plan.compare(self.groups[i], inputs[i], call=c.Call(253)))
        for i, result in enumerate(reports):
            self.receipt(result.receipt, i, 253)
            self.assertFalse(result.equal)
            self.assertEqual(result.differences, reports[0].differences)
            first, second = result.differences
            self.assertEqual(first, rp.Difference(0, 1, "gain", (0,), 0))
            self.assertEqual(second.rank, 1)
            self.assertEqual(second.name, "kernel")
            self.assertEqual(second.coordinate, (1, 2, 8))
            with self.assertRaises(rp.Diverged) as failure:
                result.check()
            self.assertIs(failure.exception.report, result)
        self.run_ranks(lambda i: self.sessions[i].barrier())
        self.assertFalse(any(s.progress.aborted for s in self.sessions))


class Failure(Case):
    def prepare(self, values, **kwargs):
        self.start(2)
        self.placement = m.Placement.partition(schema(values), 2)
        self.plan = rp.ReplicaPlan(self.placement, "all_reduce", **kwargs)
        self.inputs = [self.own(self.plan.input(i).upload(self.leases[i], values)) for i in range(2)]

    def apply(self, rank, **kwargs):
        return self.plan.run(self.groups[rank], self.inputs[rank], self.leases[rank], **kwargs)

    def test_nonfinite_input(self):
        self.prepare({"x": np.array([0., 1., 2., np.inf], "<f4")}, limits=rp.BucketLimits(4))
        self.reject(self.apply, (c.CollectiveError,))
        for source in self.inputs:
            self.assertTrue(np.isinf(source.arrays()["x"][-1]))

    def test_overflow_at_late_bucket(self):
        arrays = {"x": np.array([1, 2, 127], "i1")}
        self.prepare(arrays, limits=rp.BucketLimits(1))
        self.reject(self.apply, (c.CollectiveError,))
        for source in self.inputs:
            equal(source.arrays(), arrays)
        self.assertGreaterEqual(self.sessions[0].progress.completed, 4)

    def test_stale_version(self):
        self.prepare(operands(0))
        versions = [src.versions() for src in self.inputs]
        with self.inputs[1].bundle() as values, values.at("d") as array:
            array.write(array.read())
        self.reject(lambda i: self.apply(i, versions=versions[i]), (d.DriverError,))

    def test_mismatched_semantics(self):
        self.prepare(operands(0))
        second = rp.ReplicaPlan(self.placement, "all_reduce", reductions=rp.Reduction("mean"))
        inputs = self.inputs
        self.reject(lambda i: second.run(self.groups[i], inputs[i], self.leases[i]) if i else self.apply(i),
                    (ValueError,))

    def test_mismatched_geometry(self):
        self.prepare(operands(0))
        other = rp.ReplicaPlan(self.placement.permute([1, 0]), "all_reduce")
        self.reject(lambda i: other.run(self.groups[i], self.inputs[i], self.leases[i])
                    if i else self.apply(i), (ValueError,))

    def test_wrong_operation(self):
        self.prepare(operands(0))
        self.reject(lambda i: self.plan.compare(self.groups[i], self.inputs[i]), (ValueError,))

    def test_array_cap(self):
        self.prepare(operands(0))
        self.reject(lambda i: self.apply(i, budget=m.Budget(arrays=self.plan.work(i).arrays - i)),
                    (ValueError,))

    def test_lost_output_lease(self):
        self.prepare(operands(0))
        extra = self.own(self.files[1].reserve())
        extra.close()
        self.reject(lambda i: self.plan.run(self.groups[i], self.inputs[i], extra if i else self.leases[i]),
                    (d.DriverError, RuntimeError))
        for rank, board in enumerate(self.boards):
            board.audit()
            equal(self.inputs[rank].arrays(), operands(0))
