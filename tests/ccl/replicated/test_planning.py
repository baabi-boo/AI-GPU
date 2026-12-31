# SPDX-License-Identifier: Apache-2.0
"""Static layouts, native compilation, prediction and bounded width search."""

from dataclasses import replace
import unittest

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_ccl.replicated as rp
import aigpu_drm.tensor as t

from managed_case import Case, equal, schema
from test_replicas import operands


class Layout(unittest.TestCase):
    def setUp(self):
        self.placement = m.Placement.partition(schema(operands(0)), 3, root=1)

    def test_bucket_invariants(self):
        for operation in ("all_gather", "scatter", "reduce_scatter", "all_reduce", "broadcast"):
            for width in (4, 5, 7, 8, 16, 31, 1000):
                with self.subTest(op=operation, bytes=width):
                    plan = rp.ReplicaPlan(self.placement, operation, limits=rp.BucketLimits(width))
                    seen = {key: np.zeros(spec.shape, dtype=np.uint8) for key, spec in plan.placement.items()}
                    for bucket in plan.buckets:
                        self.assertLessEqual(bucket.bytes, width)
                        self.assertEqual(bucket.bytes, bucket.request.shape[0] * bucket.request.dtype.itemsize)
                        if bucket.request.lengths is not None:
                            unit = bucket.request.dtype.itemsize
                            self.assertEqual([x * unit for x in bucket.request.lengths],
                                             [bucket.length(i) for i in range(3)])
                        cursor = 0
                        for piece in bucket.pieces:
                            rank = piece.owner
                            self.assertEqual(piece.offset, cursor)
                            self.assertGreaterEqual(piece.offset, bucket.begin(rank))
                            self.assertLessEqual(piece.offset + piece.bytes, bucket.ends[rank])
                            cursor += piece.bytes
                            array = seen[piece.name]
                            local = array[piece.box.slices] if array.ndim else array.reshape(1)
                            local.flat[piece.elements] += 1
                        self.assertEqual(bucket.bytes, cursor)
                    for field in seen.values():
                        np.testing.assert_array_equal(field, np.ones_like(field))

    def test_promotion_and_fusion(self):
        plan = rp.ReplicaPlan(self.placement, "reduce_scatter", reductions=rp.Reduction(promote=True))
        self.assertEqual(len(plan.buckets), 1)
        self.assertTrue(all(field.scalar == t.Scalar.F32 for field in plan.result.values()))
        self.assertEqual(plan.work(0).inputs, plan.result.logical_bytes)
        self.assertEqual(sum(plan.work(i).outputs for i in range(3)), plan.result.logical_bytes)
        self.assertEqual(sum(plan.work(i).write for i in range(3)), plan.result.logical_bytes)
        self.assertGreater(plan.work(0).scratch, 0)
        regular = rp.ReplicaPlan(self.placement, "reduce_scatter")
        self.assertEqual(len(regular.buckets), 3)
        self.assertNotEqual(plan.signature(), regular.signature())
        reverse = {key: rp.Reduction(promote=True) for key in reversed(self.placement.names)}
        same = rp.ReplicaPlan(self.placement, "reduce_scatter", reductions=reverse)
        self.assertEqual(same.signature(), plan.signature())

    def test_unsupported_rules(self):
        array = m.Field.owner((1,), "uint16", 2)
        for bad in (
            lambda: rp.ReplicaPlan(m.Placement({"u": array}), "all_reduce"),
            lambda: rp.ReplicaPlan(self.placement, "sum"),
            lambda: rp.ReplicaPlan(self.placement, "broadcast", reductions=rp.Reduction()),
            lambda: rp.ReplicaPlan(self.placement, "all_reduce", reductions={"d": rp.Reduction()}),
            lambda: rp.ReplicaPlan(self.placement, "all_gather", root=1),
            lambda: rp.ReplicaPlan(self.placement, "scatter", root=3),
            lambda: rp.ReplicaPlan(self.placement, "all_gather", limits=rp.BucketLimits(1)),
            lambda: rp.ReplicaPlan(self.placement, "all_reduce", limits=rp.BucketLimits(8, buckets=1)),
            lambda: rp.ReplicaPlan(self.placement, "gather", limits=rp.BucketLimits(16, pieces=1)),
            lambda: rp.BucketLimits(bytes=0),
            lambda: rp.BucketLimits(pieces=1 << 21),
            lambda: rp.Reduction("none"),
            lambda: rp.Reduction(overflow="truncate"),
            lambda: rp.Reduction(promote="yes"),
            lambda: rp.Reduction(operation=False),
        ):
            with self.assertRaises((TypeError, ValueError)):
                bad()


class Forecast(Case):
    def test_cache_matches_actual_manifests(self):
        self.start(3)
        layout = m.Placement.partition(schema(operands(0)), 3)
        plan = rp.ReplicaPlan(layout, "all_reduce", limits=rp.BucketLimits(13))
        with c.Topology.uniform(3) as topology:
            prediction = plan.predict(topology)
        for entries, cap in ((2, 1 << 24), (0, 1 << 20), (5, 1)):
            expected = prediction.cache(entries, cap)
            groups = [self.own(c.Group(s, cache_entries=entries, manifest_bytes=cap))
                      for s in self.sessions]
            inputs = [self.own(plan.input(i).upload(l, operands(i))) for i, l in enumerate(self.leases)]
            results = self.run_ranks(lambda i: plan.run(groups[i], inputs[i], self.leases[i]))
            for i, group in enumerate(groups):
                prediction.check(results[i].receipt)
                actual = group.cache
                for name in ("entries", "manifest_bytes", "hits", "misses", "evictions", "bypasses"):
                    self.assertEqual(getattr(expected, name), getattr(actual, name))
                self.assertGreaterEqual(expected.peak_bytes, actual.manifest_bytes)
                self.assertLessEqual(expected.peak_bytes, cap)

    def test_tuning(self):
        self.start(3)
        values = {"w": np.arange(42, dtype="<f4").reshape(7, 6)}
        layout = m.Placement.partition(schema(values), 3)
        intra = c.Profile("d2d", 10, 4096)
        inter = c.Profile("pcie", 300, 48)
        topology = self.own(c.Topology.grouped((2, 1), intra, inter))
        selection = rp.choose(layout, "all_reduce", topology, widths=(1, 8, 64, 1024),
                              algorithms=("automatic", "ring", "pairwise"),
                              constraints=rp.Constraints(launch_ns=6000))
        self.assertEqual(len(selection.trials), 12)
        self.assertTrue(all(not trial.feasible for trial in selection.trials[:3]))
        with self.assertRaises(ValueError):
            _ = selection.trials[0].score
        forecast = selection.forecast
        best = selection.best
        plan = selection.plan
        self.assertEqual(best.score, min(x.score for x in selection.trials if x.feasible))
        self.assertEqual(best.bytes, plan.limits.bytes)
        self.assertEqual(selection.options.algorithm, best.algorithm)
        self.assertEqual(best.estimated_ns, forecast.estimated_ns)
        self.assertEqual(forecast.estimated_ns, forecast.calls * 6000 +
                         sum(item.uses * item.plan.estimate.estimated_ns for item in forecast.invocations))
        self.assertGreaterEqual(forecast.routed_bytes, forecast.payload_bytes)
        self.assertGreater(forecast.rounds, 0)
        groups = [self.own(c.Group(s, topology=topology, options=selection.options)) for s in self.sessions]
        inputs = [self.own(plan.input(i).upload(l, values)) for i, l in enumerate(self.leases)]
        outputs = self.run_ranks(lambda i: plan.run(groups[i], inputs[i], self.leases[i]))
        for out in outputs:
            forecast.check(out.receipt)
            equal(out.shard.arrays(), {"w": values["w"] * 3})
        report = outputs[0].receipt
        stages = list(report.stages)
        index = next(i for i, stage in enumerate(stages) if stage.totals)
        stage = stages[index]
        stages[index] = replace(stage, totals=replace(stage.totals, payload_bytes=0))
        with self.assertRaisesRegex(ValueError, "bucket"):
            forecast.check(replace(report, stages=tuple(stages)))
        with self.assertRaisesRegex(ValueError, "rank"):
            forecast.check(replace(report, size=1))

    def test_limits(self):
        layout = m.Placement.partition(schema(operands(0)), 3)
        mesh = self.own(c.Topology.uniform(3))
        for constraints in (rp.Constraints(workspace=0),
                            rp.Constraints(transport=c.Limits(agreement_bytes=1)),
                            rp.Constraints(transport=c.Limits(packet_bytes=1))):
            with self.assertRaises(rp.NoSchedule) as failure:
                rp.choose(layout, "reduce_scatter", mesh, widths=[8, 64], constraints=constraints)
            self.assertEqual(len(failure.exception.trials), 2)
            self.assertTrue(all(x.reason for x in failure.exception.trials))
        for opts in ({"widths": ()}, {"widths": (1, 1)}, {"widths": (4,), "algorithms": ["bad"]},
                     {"widths": (4,), "options": c.Options(algorithm="ring")},
                     {"widths": range(1, 26), "algorithms": ["ring", "double_tree", "hierarchical"]}):
            with self.assertRaises(ValueError):
                rp.choose(layout, "all_reduce", mesh, **opts)
        with c.Topology.uniform(2) as other:
            with self.assertRaises(ValueError):
                rp.ReplicaPlan(layout, "all_reduce").predict(other)
            with self.assertRaises(ValueError):
                rp.choose(layout, "all_reduce", other, widths=[4])
