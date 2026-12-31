# SPDX-License-Identifier: Apache-2.0
"""Grouped-query blocking, online panel addressing and graph lowering."""

from dataclasses import asdict, replace
from itertools import product
import json
import unittest

import numpy as np

from aigpu_cc import Builder, DType, InvalidIR, Tensor, TensorType, flash, rv64, tile
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.audit import Inventory, category
from aigpu_cc.rv64.experiment import Design, select, sweep


def arguments(graph, seed=128):
    rng = np.random.default_rng(seed)
    inputs = {}
    for entry in graph.inputs:
        spec = entry.type
        data = rng.normal(0., .5, spec.shape)
        if spec.dtype == DType.BOOL:
            data = data > -.1
        inputs[entry.name] = Tensor.from_array(data, spec)
    return inputs


def example(batch=1, heads=6, kv=2, queries=3, keys=7, width=9, values=13, *, kind="fp32",
            order="row", mask="bool", **options):
    b = Builder("attention")
    q = b.input("query", (batch, heads, queries, width), kind, order)
    k = b.input("key", (batch, kv, keys, width), kind, order)
    v = b.input("value", (batch, kv, keys, values), kind, order)
    args = (q, k, v)
    if mask:
        size = (queries, keys) if mask == "bool" else (batch, 1, 1, keys)
        args += (b.input("mask", size, mask, order),)
    out = b.op("attention", *args, name="context", **options)
    graph = b.finish(out)
    return graph, arguments(graph)


def problem(**kwargs):
    return flash.Problem.from_graph(example(**kwargs)[0], "context")


def chain(*, mask="bool", output_probs=False, branch=False, bias=False, activation="none",
          kind="fp32", kv=1, value_transpose=False, inherited=False):
    b = Builder("expression")
    q = b.input("q", (1, 4, 5, 7), kind)
    k = b.input("k", (1, kv, 6, 7), kind)
    v = b.input("v", (1, kv, 9, 6) if value_transpose else (1, kv, 6, 9))
    inputs = (q, k)
    if bias:
        inputs += (b.input("bias", (6,)),)
    scores = b.op("matmul", *inputs, name="scores", transpose_b=True)
    if not inherited:
        scale = b.constant("scale", Tensor.splat(TensorType((), "fp32"), .125))
        scores = b.op("mul", scale, scores)
    if mask == "bool":
        m = b.input("mask", (5, 6), "bool")
        blocked = b.constant("blocked", Tensor.splat(TensorType((), "fp32"), -np.inf))
        scores = b.op("where", m, scores, blocked)
    elif mask:
        scores = b.op("add", scores, b.input("mask", (1, 6), mask))
    probabilities = b.op("softmax", scores, name="probabilities", axis=-1)
    result = b.op("matmul", probabilities, v, name="result", activation=activation,
                  transpose_b=value_transpose)
    outputs = [result]
    if output_probs:
        outputs.append(probabilities)
    if branch:
        outputs.append(b.op("neg", scores))
    graph = b.finish(*outputs)
    inputs = arguments(graph)
    if mask == "bool":
        data = inputs["mask"].array().copy()
        data[0] = False
        inputs["mask"] = Tensor.from_array(data)
    return graph, inputs


class Domain(unittest.TestCase):
    def test_intervals(self):
        for q, k, left, right in product((1, 3, 9), (1, 7, 9), (-1, 0, 2), (-1, 0, 4)):
            p = problem(queries=q, keys=k, window_left=left, window_right=right)
            count = 0
            for row in range(q):
                center = row+k-q
                indices = [i for i in range(k) if (left < 0 or center-left <= i)
                           and (right < 0 or i <= center+right)]
                region = p.interval(row)
                self.assertEqual(region.length, len(indices))
                self.assertEqual([i for i in range(k) if i in region], indices)
                count += len(indices)
            self.assertEqual(p.active_scores, count*p.heads*p.batch)
        causal = problem(causal=True, window_right=5)
        self.assertEqual(causal.right, 0)
        self.assertEqual(causal.interval(0).stop, 5)
        with self.assertRaises(InvalidIR):
            causal.interval(-1)

    def test_storage_offsets(self):
        graph, inputs = example(batch=2, order="column", mask="fp32", kind="fp16")
        p = flash.Problem.from_graph(graph, "context")
        self.assertEqual((p.group, p.rows, p.mask_kind), (3, 36, "additive"))
        for i in range(p.rows):
            row = p.row(i)
            self.assertEqual(p.number(row), i)
            offset = p.offset(flash.Operand.QUERY, row.point(6))
            item = np.frombuffer(inputs["query"].data, "<f2", count=1, offset=offset)
            self.assertEqual(item[0], inputs["query"].array()[row.point(6)])
            self.assertEqual(p.offset(flash.Operand.MASK, row.point(2)), 4*(row.batch*p.keys+2))
        self.assertEqual(len(p.arguments(inputs)), 4)
        for bad in ({}, {**inputs, "value": inputs["query"]}, {**inputs, "other": inputs["query"]}):
            with self.assertRaises(InvalidIR):
                p.arguments(bad)
        with self.assertRaises(InvalidIR):
            problem(mask=None).spec(flash.Operand.MASK)
        with self.assertRaises(InvalidIR):
            flash.Problem.from_graph(graph, "query")
        with self.assertRaises(InvalidIR):
            replace(p, inputs=p.inputs[:2])

    def test_owners_and_per_warp_utilization(self):
        p = problem(batch=2, queries=5, keys=3, window_right=0)
        for traversal in (tile.Traversal(), tile.Traversal("snake"), tile.Traversal("column"),
                          tile.Traversal("grouped", 2)):
            policy = flash.Policy(2, 1, 2, producers=1, traversal=traversal)
            program = flash.lower(p, 40, policy, max_blocks=3)
            grid = program.grid
            assignments = [grid.task(i) for i in range(grid.items)]
            counts = np.zeros((grid.shape.warps, 8), dtype=np.int64)
            seen = set()
            active = np.zeros(grid.shape.warps)
            for task in assignments:
                self.assertEqual(task.grid_thread, task.item % (grid.blocks*grid.block_size))
                if task.row is not None and task.lane == 0:
                    active[task.warp] += p.interval(task.row.query).length
                for dest in task.destinations:
                    self.assertEqual(grid.owner(task.row, dest.channel).task, task)
                    self.assertNotIn(dest.offset, seen)
                    seen.add(dest.offset)
                    counts[task.warp, task.lane] += 1
            self.assertEqual(len(seen), p.operation.type.numel)
            report = flash.balance(program)
            self.assertEqual([w.eligible_scores for w in report.warps], list(active))
            for w, row in enumerate(counts):
                self.assertEqual(tuple(row), report.warps[w].outputs)
            visits = [i for b in range(grid.blocks) for i in grid.work(b)]
            self.assertEqual(sorted(visits), list(range(grid.tiles)))
            self.assertLess(report.describe()["reader_utilization"], 1.)
            self.assertEqual(report.score_count, p.keys*p.rows*2)


class Panels(unittest.TestCase):
    def test_storage_inverse(self):
        for order, keys in product(("row", "column"), (1, 4, 8, 16)):
            p = problem(order=order, width=18, values=9, keys=33)
            program = flash.lower(p, 32, flash.Policy(keys, 1, 1, slots=2, producers=2))
            s = program.storage
            self.assertEqual(s.key.down, order == "column" and keys >= 8)
            self.assertEqual(s.workers.consumers.count, 2)
            for step in range(2):
                for panel in s.panels:
                    offsets = set()
                    for ordinal in range(panel.words):
                        row, col = panel.position(ordinal)
                        cell = s.cell(panel.operand, step, row, col)
                        self.assertEqual(s.lookup(cell.byte), cell)
                        self.assertEqual(cell.bank, (row^col)&7)
                        offsets.add(cell.byte)
                    for byte in range(panel.nbytes//4):
                        target = s.base(panel.operand, step)+4*byte
                        self.assertEqual(s.lookup(target) is None, target not in offsets)
            with self.assertRaises(InvalidIR):
                s.lookup(3)
            with self.assertRaises(InvalidIR):
                s.panel(flash.Operand.OUTPUT)

    def test_barrier_protocol(self):
        for count, slots in product((1, 2, 4, 29), (1, 2, 3)):
            pipeline = flash.Pipeline(count, slots)
            pipeline.verify()
            ring = flash.Ring(pipeline)
            commands = list(pipeline.commands())
            for command in commands:
                ring.execute(command)
            ring.finish()
            with self.assertRaises(InvalidIR):
                ring.execute(commands[-1])
            for bad in ([commands[0], commands[0]], [commands[-1]], commands[:-1],
                        [flash.Command(flash.Action.CONSUME, 0, 0)],
                        [flash.Command(flash.Action.FENCE, None, 0)]):
                trial = flash.Ring(pipeline)
                with self.assertRaises(InvalidIR):
                    for command in bad:
                        trial.execute(command)
                    trial.finish()
        flash.Pipeline((1 << 31)-1, 3).verify()

    def test_auto_search_and_limits(self):
        p = problem()
        selected = flash.search(p, 32, flash.Policy(slots=2, producers=1))
        self.assertGreater(len(selected.candidates), 5)
        self.assertEqual(selected.best.priority, min(c.priority for c in selected.candidates))
        self.assertEqual(len(selected.describe(3)["first"]), 3)
        for policy in (flash.Policy(shared_limit=1), flash.Policy(min_resident=4),
                       flash.Policy(32, 8, slots=3)):
            with self.assertRaises(CapacityError):
                flash.lower(p, 32, policy)
        with self.assertRaises(CapacityError):
            flash.lower(p, 16, max_work=1)
        with self.assertRaises(InvalidIR):
            flash.lower(problem(width=257), 24)
        tiny = problem(width=1, keys=1, queries=1, values=1)
        with self.assertRaises(CapacityError):
            flash.lower(tiny, 48, flash.Policy(keys=1, producers=4))
        chosen = flash.lower(tiny, 48, flash.Policy(producers=4))
        self.assertGreater(chosen.grid.shape.keys, 1)
        for fields in (dict(keys=7), dict(registers=9), dict(heads=0), dict(slots=4),
                       dict(fusion=0), dict(producers=True), dict(traversal="row")):
            with self.assertRaises(InvalidIR):
                flash.Policy(**fields)


class Plans(unittest.TestCase):
    def test_emission_and_metadata(self):
        graph, _ = example(order="column", window_left=1, window_right=2)
        policy = flash.Policy(keys=4, slots=3, producers=1)
        options = rv64.Options(block=24, flash=policy, max_blocks=2)
        plan = rv64.lower(graph, options)
        self.assertEqual(rv64.Options.parse(json.loads(json.dumps(options.describe()))), options)
        self.assertEqual(plan.describe()["backend"], "flash")
        stage = plan.stages[0]
        self.assertEqual(stage.flash.problem.operation, stage.operation)
        self.assertEqual(stage.local_bytes, stage.flash.storage.local_bytes)
        self.assertIn("shuffle.xor.add", flash.listing(stage.flash))
        self.assertEqual(rv64.emit_source(plan).count(b"vx_shfl_bfly"), 3)
        self.assertEqual(rv64.emit_source(plan).count(b"__syncthreads()"), 2)
        for changes in (dict(local_bytes=0), dict(items=1), dict(work=1), dict(grid=1)):
            with self.assertRaises(InvalidIR):
                replace(stage, **changes)
        with self.assertRaises(InvalidIR):
            replace(stage.flash.candidate, cost=replace(stage.flash.cost, work=1)).verify()
        with self.assertRaises(InvalidIR):
            flash.Policy.parse({**asdict(policy), "bad": 0})
        with self.assertRaises(InvalidIR):
            rv64.Options(block=16, flash=flash.Policy(heads=2, producers=1))
        self.assertNotIn("flash", rv64.Options().describe())
        with self.assertRaises(InvalidIR):
            rv64.Options(flash={})

    def test_inventory(self):
        shfl = (1 << 25) | (6 << 12) | 11
        self.assertEqual(category(shfl), "butterfly")
        entry = Inventory("head", (("butterfly", 3), ("barrier", 2)), 0, 0, 0, 0, 0,
                          butterfly_sites=tuple((pc, shfl) for pc in (8, 16, 24)))
        entry.check_attention()
        for malformed in (replace(entry, butterfly_sites=()), replace(entry, mix=(("butterfly", 3),)),
                          replace(entry, butterfly_sites=((8, 0), (16, shfl), (24, shfl)))):
            with self.assertRaises(InvalidIR):
                malformed.check_attention()

    def test_design(self):
        graph, _ = example()
        base = rv64.Options(block=24, flash=flash.Policy(producers=1))
        variants = sweep(base, slots=(1, 3), head_counts=(1, 2), key_tiles=(2, 4), value_registers=(1, 2))
        self.assertEqual(len(variants), 16)
        selection = select(Design(graph, variants))
        self.assertEqual(len(selection.measure), 4)
        self.assertTrue(all(p.products == 1 for p in selection.predictions))
        with self.assertRaises(InvalidIR):
            Design(graph, (base, replace(base, flash=flash.Policy(fusion=False))))
        with self.assertRaises(InvalidIR):
            sweep(base, staging=("both",))
        with self.assertRaises(InvalidIR):
            sweep(rv64.Options(tiling=tile.TilePolicy()), head_counts=(1,))
