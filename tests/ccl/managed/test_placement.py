# SPDX-License-Identifier: Apache-2.0
"""Exact box metadata, storage charges, constrained and optimal small placements."""

from itertools import product
import random
import unittest

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_drm.tensor as t
from managed_case import Case, equal, schema, tensors


class Placement(unittest.TestCase):
    def test_ownership(self):
        x = m.Field.split((4, 5), "float32", -1, [1, 0, 4])
        z = m.Field.owner((), "int32", 3, 1)
        placement = m.Placement({"z": z, "x": x})
        self.assertEqual(placement.names, ("x", "z"))
        self.assertEqual(placement.size, 3)
        self.assertEqual(placement.logical_bytes, 84)
        self.assertEqual(placement.local(0).layouts, {"x": t.Layout((4, 1), "float32")})
        self.assertEqual(placement.local(1).layouts, {"z": t.Layout((), "int32")})
        self.assertEqual(placement.local(2).logical_bytes, 64)
        self.assertEqual(placement.root(2).local(1).layouts, {})
        swapped = placement.permute([2, 1, 0])
        self.assertEqual(swapped.local(0).layouts, placement.local(2).layouts)
        self.assertNotEqual(swapped.encode(), placement.encode())
        self.assertEqual(x.transpose([1, 0]).local(2), t.Layout((4, 4), "float32"))
        self.assertIs(z.transpose(()), z)
        reverse = m.Placement({"x": x, "z": z})
        self.assertEqual(reverse.encode(), placement.encode())
        self.assertEqual(hash(reverse), hash(placement))
        self.assertEqual(dict(placement), dict(reverse))

    def test_mesh(self):
        mesh = c.MeshLayout(("row", "word"), (2, 2), (1, 3, 0, 2))
        field = m.Field.tiled((7, 5, 2), "float32", mesh, (1, 0))
        group = m.Placement({"q": field})
        q = np.arange(70, dtype="<f4").reshape(7, 5, 2)
        reconstructed = np.zeros_like(q)
        for rank, expected in enumerate(((4, 2, 2), (4, 3, 2), (3, 2, 2), (3, 3, 2))):
            owner = group.local(rank)
            self.assertEqual(owner.layouts["q"].shape, expected)
            piece = owner.extract({"q": q})["q"]
            self.assertFalse(np.shares_memory(q, piece))
            reconstructed[owner.box("q").slices] = piece
        equal({"q": reconstructed}, {"q": q})

    def test_invalid(self):
        schema_ = schema(tensors())
        field = m.Field.owner((4, 5), "float32", 3)
        placement = m.Placement({"x": field})
        for fn in (
            lambda: m.Field("uint8", field.mapping, True),
            lambda: m.Field.owner((0, 3), np.float32, 2),
            lambda: m.Field.balanced((3, 4), np.float64, True),
            lambda: m.Placement({"x": field, "y": m.Field.owner((1,), np.uint16, 2)}),
            lambda: m.Placement.partition(schema_, 3, {"step": 0}),
            lambda: m.Placement.partition(schema_, 3, {"absent": 0}),
            lambda: m.Placement.partition(schema_, 3, {"gain": 2}),
            lambda: field.permute((1, 2, 1)),
            lambda: placement.local(3),
            lambda: placement.local(1).extract({"wrong": np.ones((4, 5))}),
            lambda: placement.local(1).extract({"x": np.ones((4, 5))}),
            lambda: placement.local(1).extract({"x": [1]}),
            lambda: placement.local(1).bind(object()),
            lambda: placement.local(0).bind(),
            lambda: placement.local(1).upload(None, {"x": np.arange(1)}),
            lambda: m.Budget(arrays=0),
        ):
            with self.assertRaises((TypeError, ValueError)):
                fn()

    def test_schedule(self):
        layout = schema(tensors())
        before = m.Placement.partition(layout, 3)
        target = m.Placement.partition(layout, 3, {"kernel": 2, "bias": 0}, root=2)
        move = m.Exchange(before, target)
        reverse = move.inverse()
        self.assertEqual(reverse.destination, before)
        plan = move.schedule
        self.assertEqual(plan.request().lengths, plan.counts)
        self.assertEqual(sum(map(sum, plan.counts)), before.logical_bytes)
        self.assertEqual(plan.blocks, sum(map(len, plan.incoming)))
        for rank in range(3):
            work = plan.work(rank)
            self.assertEqual(work.read, before.local(rank).logical_bytes)
            self.assertEqual(work.received, target.local(rank).logical_bytes)
            self.assertEqual(work.outbound, reverse.schedule.work(rank).inbound)
            for entries, field, total in ((plan.outgoing, "sent", work.packed),
                                          (plan.incoming, "received", work.received)):
                cursor = 0
                for item in entries[rank]:
                    span = getattr(item, field)
                    self.assertEqual(span.start, cursor)
                    self.assertEqual(span.stop - span.start, item.bytes)
                    cursor = span.stop
                self.assertEqual(cursor, total)
        for fn in (
            lambda: m.Exchange(before, target, pairs=1),
            lambda: m.Exchange(before, target, blocks=1),
            lambda: m.Exchange(before, target, {"ghost": m.Select("bias")}),
            lambda: m.Exchange(before, target, {"gain": m.Select("absent")}),
            lambda: m.Exchange(before, target, {"gain": m.Select("bias")}),
            lambda: m.Exchange(before, target, {"kernel": m.Select("kernel", (0, 2, 1))}),
            lambda: m.Exchange(before, target, {"kernel": m.Select("kernel", (0, 0, 2))}),
            lambda: m.Exchange(before, m.Placement({"gain": target["gain"]})).inverse(),
            lambda: m.Exchange(before, m.Placement.partition(layout, 2)),
        ):
            with self.assertRaises(ValueError):
                fn()


class Planner(Case):
    def test_weighted_minimax(self):
        # Exhaustive independent enumeration of small feasible splits,
        # including residual blocks on different ranks.
        randomizer = random.Random(481)
        for _ in range(100):
            n = randomizer.randrange(1, 15)
            quantum = randomizer.randrange(1, 6)
            width = randomizer.choice((1, 163, 592, 1024))
            capacities = [m.Capacity(4096 * randomizer.randrange(4), randomizer.randint(1, 9))
                          for _ in range(3)]
            sites = m.Resources(capacities)
            spec = t.Schema({"weight": t.Layout((n, width), "float32")})
            best = None
            for parts in product(range(n + 1), repeat=3):
                if sum(parts) != n or sum(bool(x % quantum) for x in parts) > 1:
                    continue
                sizes = [x * width * 4 for x in parts]
                if any(size > cap.bytes for size, cap in zip(sizes, capacities)):
                    continue
                load = max((size * (1 << 20) + c.rate - 1) // c.rate for c, size in zip(capacities, sizes))
                best = load if best is None else min(best, load)
            rules = {"weight": m.Rule((0,), quantum)}
            if best is None:
                with self.assertRaises(m.Infeasible):
                    m.PartitionPlan(spec, sites, rules)
            else:
                plan = m.PartitionPlan(spec, sites, rules)
                self.assertEqual(plan.score[0], best)
                assignment, = plan.assignments
                self.assertEqual(sum(assignment.lengths), n)
                self.assertGreater(assignment.feasible, 0)
                self.assertGreaterEqual(assignment.examined, assignment.feasible)
                if n % quantum:
                    self.assertEqual(assignment.lengths[assignment.order[-1]] % quantum, n % quantum)

    def test_materialize(self):
        self.start()
        data = tensors()
        capacities = m.Resources([m.Capacity(4096), m.Capacity(8192), m.Capacity(4096)],
                                 [t.Packing(slab=128), t.Packing(alignment=32), t.Packing(seal=True)])
        rules = {"step": m.Rule.owner(1), "kernel": m.Rule((0, -1), quantum=2)}
        plan = m.PartitionPlan(schema(data), capacities, rules)
        self.assertIsNotNone(plan.placement["step"].local(1))
        for rank, state in enumerate(plan.usage):
            values = plan.placement.local(rank).extract(data)
            with plan.upload(rank, self.leases[rank], values) as current:
                equal(current.arrays(), values)
                with current.capture() as image:
                    self.assertEqual(state.logical, image.schema.logical_bytes)
                    self.assertEqual(state.objects, image.info().objects)
                    self.assertEqual(state.storage, image.info().storage_bytes)
                    self.assertEqual(state.logical + state.padding + state.slack, state.storage)
            self.boards[rank].audit()

    def test_slab_budget(self):
        fields = t.Schema({"a": t.Layout((900,), "float32"), "b": t.Layout((80,), "float32")})
        options = t.Packing(slab=3700)
        for slots in (1, 2):
            resources = m.Resources([m.Capacity(8192, objects=slots)], options)
            if slots == 1:
                with self.assertRaises(m.Infeasible) as failure:
                    m.PartitionPlan(fields, resources)
                self.assertEqual(failure.exception.name, "b")
                self.assertEqual(failure.exception.allowances, (52,))
            else:
                plan = m.PartitionPlan(fields, resources)
                self.assertEqual(plan.usage[0].storage, 8192)
                self.assertEqual(plan.usage[0].objects, 2)
        fields = t.Schema({"a": t.Layout((12, 12), "float32")})
        sites = m.Resources([m.Capacity(4096)] * 4)
        plan = m.PartitionPlan(fields, sites, {"a": m.Rule((0,), ranks=(3, 1))})
        self.assertEqual(plan.assignments[0].lengths, (0, 6, 0, 6))
        self.assertEqual(plan.placement.local(3).box("a").origin, (0, 0))

    def test_invalid_limits(self):
        fields = schema(tensors())
        sites = m.Resources([m.Capacity(8192)] * 3)
        for fn in (
            lambda: m.Capacity(2048),
            lambda: m.Capacity(4096, rate=0),
            lambda: m.Rule((1, 1)),
            lambda: m.Rule((None,), quantum=8),
            lambda: m.Rule(ranks=(1, 1)),
            lambda: m.Resources([m.Capacity(4096)], [t.Packing(), t.Packing()]),
            lambda: m.PartitionPlan(fields, sites, {"not_there": m.Rule()}),
            lambda: m.PartitionPlan(fields, sites, {"step": m.Rule()}),
            lambda: m.PartitionPlan(fields, sites, {"bias": m.Rule((0, -1))}),
            lambda: m.PartitionPlan(fields, sites, visits=1),
        ):
            with self.assertRaises((ValueError, TypeError)):
                fn()

    def test_partial_page_cannot_back_a_shard(self):
        sites = m.Resources([m.Capacity(8192, rate=100), m.Capacity(4096)],
                            [t.Packing(storage=4100), t.Packing()])
        spec = t.Schema({"values": t.Layout((1025,), "float32")})
        result = m.PartitionPlan(spec, sites)
        self.assertEqual(result.assignments[0].lengths, (1015, 10))
        sites = m.Resources([m.Capacity(8192, rate=2048), m.Capacity(4096)],
                            [t.Packing(storage=4100), t.Packing()])
        result = m.PartitionPlan(spec, sites)
        self.assertEqual(result.assignments[0].lengths, (1024, 1))
