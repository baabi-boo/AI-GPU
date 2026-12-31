# SPDX-License-Identifier: Apache-2.0
import itertools
import json
import unittest

import numpy as np

from aigpu_serve import InvalidModel, InvalidRequest, ModelConfig, ResourceLimit
from aigpu_serve.inventory import HEAD
from aigpu_serve.parallel.mesh import (Coordinate, Group, Interval, Mesh, balance_stages,
                                       distribute_experts, explicit_stages, partition)
from aigpu_serve.parallel.placement import Layout
from model_fixture import arrays, base


def decoder(family="deepseek_v2", **kwargs):
    return ModelConfig.from_dict(base(family, **kwargs))


def make_layout(config, mesh, pages=8, **kwargs):
    return Layout(config, mesh, config.geometry(page_size=3, dtype="bf16"), pages=pages, **kwargs)


class ParallelLayoutTests(unittest.TestCase):
    def test_ranges(self):
        self.assertEqual([len(i) for i in partition(12, 4, unit=3)], [3]*4)
        self.assertEqual([len(i) for i in partition(5, 8)], [1]*5+[0]*3)
        for n in range(36):
            for count in range(1, 8):
                intervals = partition(n, count)
                self.assertEqual([x for i in intervals for x in range(i.start, i.stop)], list(range(n)))
                self.assertLessEqual(len(intervals[0]) - len(intervals[-1]), 1)
        a, b = Interval(2, 6), Interval(4, 7)
        self.assertEqual(a.intersect(b), Interval(4, 6))
        self.assertEqual(a.intersect(b).relative(2), Interval(2, 4))
        self.assertFalse(a.intersect(Interval(8, 12)))
        with self.assertRaises(InvalidRequest):
            partition(8, 3, unit=3)

    def test_permutations(self):
        rng = np.random.default_rng(123)
        for sizes in ((1, 1, 1), (2, 3, 4), (7, 1, 2), (4, 8, 4)):
            order = rng.permutation(np.prod(sizes))
            mesh = Mesh(*sizes, ordering=order)
            for s, e, t in itertools.product(range(mesh.pipeline), range(mesh.expert), range(mesh.tensor)):
                rank = mesh.rank(s, e, t)
                self.assertEqual(mesh.locate(rank), Coordinate(s, e, t))
                self.assertEqual(mesh.tensors(s, e).local(rank), t)
                self.assertEqual(mesh.experts(s, t).world(e), rank)
                self.assertEqual(mesh.stages(e, t).local(rank), s)
            for axis in "world", "tensor", "expert", "pipeline":
                ranks = [r for group in mesh.groups(axis) for r in group.ranks]
                self.assertEqual(sorted(ranks), list(range(mesh.size)))
        for invalid in (
            lambda: Mesh(tensor=1, ordering=[0, 0]), lambda: Mesh(tensor=2, ordering=[1, 1]),
            lambda: Mesh(9, 5, 4), lambda: Mesh(expert=0), lambda: Mesh(True),
            lambda: Group("pipeline", (2, 2)), lambda: Mesh().groups("unknown"),
            lambda: Mesh().rank(1), lambda: Mesh().world.local(2),
        ):
            with self.assertRaises(InvalidRequest):
                invalid()

    def test_optimal_stages(self):
        rng = np.random.default_rng(514)
        for length in range(1, 11):
            for _ in range(8):
                costs = list(map(int, rng.integers(0, 30, length)))
                for ranks in range(1, length + 1):
                    options = itertools.combinations(range(1, length), ranks - 1)
                    optimum = min(max(sum(costs[l:r]) for l, r in zip((0, *cuts), (*cuts, length)))
                                  for cuts in options)
                    actual = balance_stages(costs, ranks)
                    self.assertEqual(len(actual), ranks)
                    self.assertEqual(max(sum(costs[x.slice]) for x in actual), optimum)
                    self.assertEqual(explicit_stages(list(map(len, actual)), length, ranks), actual)
        self.assertEqual(sum(map(len, balance_stages([0]*200, 16))), 200)

    def test_expert_placement(self):
        counts = [100, 99, 5, 2, 1, 1]
        assignment = distribute_experts(counts, 2)
        loads = np.bincount(assignment, weights=counts)
        self.assertLessEqual(abs(loads[0] - loads[1]), 3)
        rng = np.random.default_rng(34)
        for size in range(1, 64):
            n = int(rng.integers(1, size+1))
            loads = rng.integers(0, 4, size)
            owners = distribute_experts(loads, n)
            spans = np.bincount(owners)
            self.assertEqual(len(spans), n)
            self.assertLessEqual(spans.max() - spans.min(), 1)
            self.assertEqual(owners, distribute_experts(loads, n))

    def test_reassembly(self):
        for family, owners in (("llama", 1), ("qwen2_moe", 2), ("deepseek_v3", 3)):
            cfg = decoder(family, num_hidden_layers=4, tie_word_embeddings=True, mlp_bias=family == "llama")
            weights = arrays(cfg)
            plan = make_layout(cfg, Mesh(3, owners, 2), layer_costs=(8, 2, 2, 1))
            self.assertEqual(plan.stages[0].layers.stop, 1)
            pieces = {}
            for rank in range(plan.mesh.size):
                fragments = list(plan.local(rank))
                stats = plan.residency[rank]
                self.assertEqual(stats.expanded_bytes, sum(f.expanded_bytes for f in fragments))
                self.assertEqual(stats.weight_slices, len(fragments))
                for shard in fragments:
                    pieces.setdefault(shard.name, []).append(shard)
            for weight in plan.inventory:
                value = weights[plan.inventory.canonical(weight.name)]
                target, visits = np.empty_like(value), np.zeros_like(value)
                for shard in pieces[weight.name]:
                    self.assertEqual(value[shard.region].shape, shard.local_shape)
                    target[shard.region] = value[shard.region]
                    visits[shard.region] += 1
                    coord = plan.mesh.locate(shard.rank)
                    if weight.expert is not None:
                        self.assertEqual(coord.owner, plan.owners[weight.layer][weight.expert])
                np.testing.assert_array_equal(target, value)
                self.assertTrue(np.all(visits == 1))
            record = json.loads(json.dumps(plan.as_record(include_placement=True)))
            self.assertTrue(record["tied_cross_stage_copy"])
            self.assertEqual(record["total_weight_bytes"],
                             sum(i.expanded_bytes for i in plan.inventory))
            self.assertEqual(record["total_kv_bytes"], sum(r.kv_bytes for r in plan.residency))
            self.assertEqual(plan.peak_bytes, record["largest_rank_bytes"])

    def test_single_stage_alias(self):
        cfg = decoder("llama", tie_word_embeddings=True)
        plan = make_layout(cfg, Mesh(3))
        self.assertFalse(any(x.name == HEAD for x in plan.local(0)))
        self.assertEqual(plan.as_record()["total_weight_bytes"], plan.inventory.summarize().expanded_bytes)
        self.assertEqual(len(plan.slices(HEAD)), 3)
        with self.assertRaises(ResourceLimit):
            make_layout(cfg, Mesh(3), per_rank_limit=plan.peak_bytes-1)

    def test_invalid(self):
        cfg = decoder()
        for mesh in (Mesh(1, 1, 3), Mesh(1, 5), Mesh(13)):
            with self.assertRaises(InvalidModel):
                make_layout(cfg, mesh)
        with self.assertRaises(InvalidModel):
            make_layout(decoder("llama"), Mesh(2, 2))
        for options in (dict(stage_lengths=(1,)), dict(stage_lengths=(0, 2)),
                        dict(layer_costs=(1,)), dict(history={0: (1, 2, 3, 4)}),
                        dict(history={1: (1,)}), dict(history={1: (1, 2, 3, -1)})):
            with self.assertRaises(InvalidRequest):
                make_layout(cfg, Mesh(2, 2, 2), **options)
