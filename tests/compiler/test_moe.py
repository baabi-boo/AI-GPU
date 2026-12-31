# SPDX-License-Identifier: Apache-2.0
"""Routed expert graph semantics, transformations and CTA contracts."""

from dataclasses import asdict, replace
import itertools
import json
import math
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Builder, DType, InvalidIR, Tensor, TensorType, dumps, loads, moe, reference, rv64
from aigpu_cc.ir import ArithmeticFault
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.metrics import DeviceFault, Fault


def layer(b, prefix="", *, tokens=3, experts=4, width=5, hidden=11, outputs=19, k=2,
          kind="fp32", down_kind=None, layout="column", activation="silu", gated=True,
          residual=True, router="selected", direct=False, cache_operands=False, return_weights=False):
    def arg(name, shape, dtype="fp32"):
        return b.input(prefix+name, shape, dtype, layout if len(shape) > 1 else "row")

    x = arg("x", (tokens, width), kind)
    up = arg("up", (experts, width, hidden), kind)
    down = arg("down", (experts, hidden, outputs), down_kind or kind)
    gate = (up if cache_operands else arg("gate", (experts, width, hidden), kind)) if gated else None
    if router == "external":
        route = arg("ids", (tokens, k), "i32")
        weights = arg("weights", (tokens, k))
    else:
        route = arg("logits", (tokens, experts))
        weights = None
    skip = arg("skip", (outputs,)) if residual else None
    name = prefix+"out"
    if direct:
        extras = tuple(x for x in (gate, route, weights, skip) if x is not None)
        out = b.op("expert_mlp", x, up, down, *extras, name=name, activation=activation, k=k,
                   router=router, gated=gated, residual=residual)
    else:
        out = moe.expand(b, x, up, down, route, weights=weights, router=router, k=k,
                         gate=gate, activation=activation, residual=skip, name=name)
    if return_weights:
        return out, weights
    return out


def feeds(graph, seed=62):
    rng = np.random.default_rng(seed)
    bindings = {}
    for item in graph.inputs:
        t = item.type
        if item.name.endswith("ids"):
            experts = graph.types[item.name[:-3]+"down"].shape[0]
            data = rng.integers(0, experts, size=t.shape)
        elif item.name.endswith("logits"):
            data = rng.integers(-2, 3, size=t.shape)
            data[0] = 2
        else:
            data = rng.integers(-4, 5, size=t.shape)/8
        bindings[item.name] = Tensor.from_array(data, t)
    return bindings


def example(**opts):
    b = Builder("sparse")
    graph = b.finish(layer(b, **opts))
    return graph, feeds(graph)


def bind(program, data):
    return tuple(data[n] for n in program.problem.operation.inputs)


def compile_layer(graph, *, block=16, max_blocks=2, hidden_tile=7, **options):
    policy = moe.Policy(hidden_tile=hidden_tile, **options)
    return rv64.lower(graph, rv64.Options(block=block, max_blocks=max_blocks, moe=policy))


def mixed():
    b = Builder("moe_network")
    result = [
        layer(b, "a", kind="bf16", down_kind="fp16", outputs=39, router="selected"),
        layer(b, "b", kind="fp16", down_kind="bf16", outputs=35, router="full", activation="gelu"),
        layer(b, "c", kind="fp32", router="external", layout="row", activation="relu"),
        layer(b, "d", tokens=1, experts=1, k=1, width=1, hidden=1, outputs=1, gated=False,
              router="selected", residual=False, activation="none", direct=True),
    ]
    g = b.finish(*result)
    return g, feeds(g)



class Experts(unittest.TestCase):
    def test_projection_count_independent_of_output_chunks(self):
        from aigpu_cc.moe.arithmetic import _Operands

        graph, data = example(tokens=1, experts=2, k=2, router="external", hidden=3,
                              width=7, outputs=4097, activation="relu")
        expected = reference.evaluate(graph, data)
        fused = moe.fuse(graph).graph
        with patch.object(_Operands, "project", autospec=True, side_effect=_Operands.project) as count:
            actual = reference.evaluate(fused, data)
        self.assertEqual(count.call_count, 2)
        self.assertEqual(actual, expected)

    def test_expansion_fusion_and_reference(self):
        for router, kind, act in itertools.product(moe.Router, ("fp16", "bf16", "fp32"),
                                                    ("none", "relu", "silu", "gelu")):
            with self.subTest(router=router, kind=kind, activation=act):
                g, data = example(tokens=2, experts=4, width=3, hidden=7, outputs=5, k=3,
                                  router=router.value, kind=kind, activation=act,
                                  residual=act != "silu", gated=act != "relu")
                fused = moe.fuse(g)
                self.assertEqual(len(fused.graph.nodes), 1)
                m = fused.matches[0]
                self.assertEqual(m.router, router)
                self.assertGreater(m.removed_bytes, m.gathered_bytes)
                self.assertEqual(len(m.removed), len(g.nodes)-1)
                self.assertEqual(loads(dumps(fused.graph)), fused.graph)
                plan = compile_layer(g)
                self.assertEqual(plan.graph, fused.graph)
                self.assertEqual(rv64.Options.parse(json.loads(json.dumps(plan.options.describe()))),
                                 plan.options)
                expected = reference.evaluate(g, data)["out"]
                actual = reference.evaluate(fused.graph, data)["out"]
                np.testing.assert_allclose(actual.array(), expected.array(), rtol=3e-5, atol=1e-6)
                program = plan.stages[0].moe
                self.assertEqual(program.problem.activation, act)
                self.assertIn(f"route.{router.value}", program.text())
                value = rv64.replay_scheduled(plan, data)
                self.assertEqual(value.outputs["out"], actual)
                self.assertEqual(value.experts[0].receipt.stores, 10)
                self.assertEqual(value.ordinary_nodes, 0)
                self.assertEqual(value.describe()["reference"], "scheduled-experts-replay")
                json.dumps(fused.describe(), allow_nan=False)

    def test_duplicate_external_routes(self):
        g, data = example(tokens=2, experts=2, k=4, router="external",
                          width=1, hidden=1, outputs=1, direct=True,
                          activation="none", residual=False, gated=False, layout="row")
        for n, value in {"ids": [[1, 0, 0, 1], [1, 1, 1, 1]],
                         "weights": [[.5, .25, -.25, .5], [1., 0., -1., .25]],
                         "x": [[2], [-3]], "up": [[[2]], [[4]]], "down": [[[1]], [[-3]]]}.items():
            data[n] = Tensor.from_array(value, g.types[n])
        program = rv64.lower(g).stages[0].moe
        args = bind(program, data)
        self.assertEqual(moe.execute(program.problem, args).array().tolist(), [[-24], [9]])
        routes = moe.Routes(program.problem, args)
        row = routes.at(0)
        self.assertEqual(row.describe()["distinct_experts"], 2)
        stats = moe.balance(routes)
        self.assertEqual(stats.distinct_pairs, 3)
        self.assertEqual(stats.hottest, 1)
        self.assertEqual(stats.hottest_routes, 6)
        self.assertEqual(stats.histogram, ((2, 1), (6, 1)))
        self.assertEqual(stats.zero_weights, 1)
        self.assertEqual(stats.peak_to_mean, 1.5)
        self.assertEqual(stats.route_sha256, moe.replay(program, args).receipt.route_sha256)
        self.assertGreater(stats.entropy_bits, 0)

    def test_ordered_logits(self):
        for router in ("selected", "full"):
            g, data = example(tokens=3, experts=4, k=2, router=router, residual=False,
                              gated=False, outputs=2, hidden=1, activation="none")
            program = compile_layer(g).stages[0].moe
            scores = [[-0., 0., -0., 0.], [1e32, 1., -np.inf, 2.], [-1., 3., 2., 2.]]
            data["logits"] = Tensor.from_array(scores, g.types["logits"])
            routes = moe.Routes(program.problem, bind(program, data))
            first, second, third = routes.rows()
            self.assertEqual([c.expert for c in first.choices], [0, 1])
            self.assertEqual(sum(c.weight for c in first.choices), 1 if router == "selected" else .5)
            self.assertEqual([c.expert for c in second.choices], [0, 3])
            self.assertEqual(second.choices[0].weight, 1.)
            self.assertEqual([c.expert for c in third.choices], [1, 2])
            self.assertEqual(third.describe()["first_excluded"], 3)
            self.assertEqual(third.describe()["cutoff_margin"], 0)
            self.assertEqual(moe.balance(routes).tied_cutoffs, 2)
            self.assertEqual(moe.balance(routes).active, 4)
            for extreme in (np.inf, -np.inf):
                data["logits"] = Tensor.splat(g.types["logits"], extreme)
                unbounded = moe.Routes(program.problem, bind(program, data))
                self.assertEqual(moe.balance(unbounded).invalid_weights, 6)
                json.dumps(unbounded.at(0).describe(), allow_nan=False)
                self.assertTrue(np.isnan(reference.evaluate(g, data)["out"].array()).all())
                self.assertTrue(np.isnan(moe.execute(program.problem, bind(program, data)).array()).all())

    def test_diagnostic(self):
        g, data = mixed()
        plan = compile_layer(g)
        outputs = rv64.replay_scheduled(plan, data).outputs
        for stage in plan.stages:
            program = stage.moe
            p = program.problem
            args = bind(program, data)
            r = moe.explain(p, args, p.tokens-1, p.outputs-1, feature=p.hidden-1)
            self.assertEqual(r["output"], float(outputs[p.operation.name].array()[-1, -1]))
            self.assertEqual(r["combine"]["terms"], p.k)
            self.assertEqual(len(r["branches"]), p.k)
            for branch in r["branches"]:
                self.assertEqual(branch["up"]["terms"], p.width)
                self.assertEqual(branch["down"]["terms"], p.hidden)
                self.assertEqual(branch["gate"] is not None, p.gated)
            json.dumps(r, allow_nan=False)
            with self.assertRaisesRegex(InvalidIR, "product budget"):
                moe.explain(p, args, 0, 0, max_products=1)
            with self.assertRaises(InvalidIR):
                moe.explain(p, args, 0, 0, feature=p.hidden)

    def test_faults(self):
        for router, code in (("selected", Fault.UNORDERED), ("external", Fault.INDEX_BOUNDS)):
            g, data = example(router=router)
            plan = compile_layer(g)
            stage = plan.stages[0]
            program = stage.moe
            p = program.problem
            n = "logits" if router == "selected" else "ids"
            data[n] = Tensor.splat(g.types[n], np.nan if n == "logits" else p.experts)
            for graph in (g, plan.graph):
                with self.assertRaises(ArithmeticFault):
                    reference.evaluate(graph, data)
            with self.assertRaises(ArithmeticFault):
                rv64.replay_scheduled(plan, data)
            item = program.grid.item(p.tokens-1, 0)
            fault = DeviceFault(stage.ordinal, p.operation.name, item, item % stage.threads, code)
            self.assertEqual(fault.cooperative_item(plan).token, p.tokens-1)
            for invalid in (replace(fault, code=Fault.NONFINITE_CAST), replace(fault, thread=1),
                            replace(fault, item=item+1, thread=1)):
                with self.assertRaises(InvalidIR):
                    invalid.cooperative_item(plan)

    def test_public_router_and_activation(self):
        g, data = example(activation="relu")
        nodes = {node.kind: node for node in g.nodes}
        for kind in ("topk_indices", "softmax", "take_along_axis"):
            extra = replace(g, outputs=(*g.outputs, nodes[kind].name))
            fused = moe.fuse(extra)
            self.assertEqual(fused.matches[0].router, moe.Router.EXTERNAL)
            self.assertIn(nodes[kind], fused.graph.nodes)
            self.assertEqual(reference.evaluate(fused.graph, data), reference.evaluate(extra, data))
        for kind in ("gather", "matmul", "relu", "sum"):
            extra = replace(g, outputs=(*g.outputs, nodes[kind].name))
            self.assertEqual(moe.fuse(extra).graph, extra)
        keep = moe.fuse(g, moe.Policy(fuse_residual=False, fuse_router=False))
        self.assertEqual(keep.matches[0].router, moe.Router.EXTERNAL)
        self.assertIsNone(keep.matches[0].residual)
        self.assertEqual(keep.graph.nodes[-1].kind, "add")
        self.assertEqual(reference.evaluate(keep.graph, data), reference.evaluate(g, data))
        fused = moe.fuse(g)
        self.assertFalse(moe.fuse(fused.graph).matches)

    def test_reject_false_matches(self):
        g, data = example(tokens=2, experts=3, k=2, hidden=5, outputs=5, width=5)
        def attrs(node, **changes):
            return replace(node, attrs=tuple({**node.options, **changes}.items()))
        matrices = [n for n in g.nodes if n.kind == "matmul"]
        first, gate, down = matrices
        top = next(n for n in g.nodes if n.kind == "topk_indices")
        for old, new in ((first, attrs(first, transpose_b=True)),
                         (gate, attrs(gate, activation="relu")),
                         (down, attrs(down, activation="silu"))):
            graph = replace(g, nodes=tuple(new if n == old else n for n in g.nodes))
            self.assertFalse(moe.fuse(graph).matches)
            with self.assertRaisesRegex(InvalidIR, "fusible expert"):
                compile_layer(graph)
        graph = replace(g, nodes=tuple(attrs(n, largest=False) if n == top else n for n in g.nodes))
        self.assertEqual(moe.fuse(graph).matches[0].router, moe.Router.EXTERNAL)
        self.assertEqual(reference.evaluate(graph, data), reference.evaluate(moe.fuse(graph).graph, data))

    def test_arity_bounds_and_equal_projections(self):
        g, data = example(cache_operands=True)
        plan = compile_layer(g)
        p = plan.stages[0].moe.problem
        args = bind(plan.stages[0].moe, data)
        self.assertEqual(p.operation.inputs[1], p.operation.inputs[3])
        self.assertEqual(moe.Problem.from_graph(plan.graph, "out"), p)
        self.assertEqual(reference.evaluate(plan.graph, data)["out"], moe.execute(p, args))
        with self.assertRaisesRegex(InvalidIR, "aliased"):
            moe.execute(p, (*args[:3], Tensor.splat(args[3].type, 0), *args[4:]))
        for options in (dict(k=0), dict(experts=3, k=4), dict(k=17, router="external"),
                        dict(router="unknown"), dict(kind="i8"), dict(down_kind="i32")):
            with self.assertRaises(InvalidIR):
                example(**options)
        with self.assertRaises(InvalidIR):
            moe.Problem.from_graph(g, "missing")
        with self.assertRaises(InvalidIR):
            moe.Problem(replace(p.operation, type=TensorType((5,), DType.I32)), p.inputs)
        with self.assertRaises(InvalidIR):
            moe.balance(moe.Routes(p, args), max_routes=1)



class Placement(unittest.TestCase):
    def test_striped_outputs(self):
        g, data = example(tokens=5, hidden=23, outputs=129)
        plan = compile_layer(g, block=24, hidden_tile=9, columns=4)
        self.assertEqual(len(plan.stages), 1)
        stage = plan.stages[0]
        self.assertEqual(stage.grid, 2)
        self.assertEqual(stage.block, 24)
        self.assertEqual(stage.items, 240)
        self.assertEqual(stage.thread_work(9), 5)
        program = stage.moe
        grid = program.grid
        self.assertEqual(grid.bands, 3)
        self.assertEqual(grid.output_tail, 33)
        self.assertEqual(grid.hidden_tail, 5)
        self.assertEqual(grid.window(2), range(18, 23))
        self.assertEqual(stage.local_bytes, program.local_bytes)
        self.assertEqual(program.cost.barriers, grid.tiles*(1+2*3*2))
        owners = []
        for n in range(stage.items):
            task = grid.task(n)
            self.assertEqual(task.selects, task.worker == 0)
            for c in task.columns:
                owners.append((task.token, c))
                self.assertEqual(grid.item(task.token, c), n)
        self.assertEqual(sorted(owners), list(itertools.product(range(5), range(129))))
        report = moe.replay(program, bind(program, data))
        self.assertEqual(report.output, reference.evaluate(plan.graph, data)["out"])
        self.assertGreater(program.cost.repeated_products, 0)
        self.assertEqual(report.receipt.products, program.problem.products+program.cost.repeated_products)
        report.receipt.check(program)
        with self.assertRaises(InvalidIR):
            replace(report.receipt, stores=10).check(program)
        with self.assertRaisesRegex(InvalidIR, "launch descriptor"):
            replace(stage, items=stage.items-1)
        with self.assertRaisesRegex(InvalidIR, "work"):
            rv64.replay_scheduled(plan, data, limits=reference.Limits(max_work=plan.work-1))
        with self.assertRaisesRegex(InvalidIR, "work"):
            rv64.lower(g, replace(plan.options, max_work=plan.work-1))

    def test_local_regions(self):
        g, data = example()
        basis = compile_layer(g)
        problem = basis.stages[0].moe.problem
        variants = moe.search(problem, 16)
        self.assertEqual(len(variants), 2)
        a, b = variants
        self.assertFalse(a.storage.cache_tokens)
        self.assertTrue(b.storage.cache_tokens)
        self.assertLess(b.cost.traffic.tokens, a.cost.traffic.tokens)
        self.assertLess(a.cost.traffic.local_reads, b.cost.traffic.local_reads)
        self.assertEqual(a.cost.traffic.up, b.cost.traffic.gate)
        for variant in variants:
            local = variant.storage
            for region in local.regions:
                for index in range(region.words):
                    result = local.lookup(region.address(index)+3)
                    self.assertEqual(result, dict(region=region.name, index=index, byte_in_word=3))
            self.assertEqual(local.lookup(local.local_bytes-1)["region"], "padding")
            self.assertEqual(sum(e.phase.fence for e in moe.events(local)), 3)
            json.dumps(variant.describe(), allow_nan=False)
        self.assertEqual(moe.Policy.parse(asdict(moe.Policy())), moe.Policy())
        rejected = moe.search(problem, 64, moe.Policy(min_resident=2))
        self.assertTrue(all(c.rejected for c in rejected))
        with self.assertRaises(CapacityError):
            compile_layer(g, shared_limit=1)
        with self.assertRaises(CapacityError):
            compile_layer(g, block=64, min_resident=2)
        with self.assertRaises(InvalidIR):
            replace(basis.stages[0].moe, cost=replace(a.cost, estimate=3))
        for attrs in (dict(cache_tokens=1), dict(hidden_tile=True), dict(unknown_option=0),
                      dict(columns=9), dict(fuse_router=1), dict(min_resident=9)):
            with self.assertRaises(InvalidIR):
                moe.Policy.parse({**asdict(moe.Policy()), **attrs})

    def test_admission_and_sweep(self):
        from aigpu_cc.rv64.experiment import Design, select, sweep
        g, data = example()
        plan = compile_layer(g)
        p = plan.stages[0].moe.problem
        base = plan.options
        variants = sweep(base, widths=(8, 16), hidden_tiles=(2, 7),
                         expert_columns=(1, 2), cache_tokens=(False, True))
        choice = select(Design(g, variants))
        self.assertEqual(len(choice.predictions), 16)
        self.assertEqual(len(choice.measure), 4)
        self.assertEqual({x.products for x in choice.predictions}, {1})
        for options in (dict(widths=(8,)*2), dict(slots=(1,)), dict(hidden_tiles=()),
                        dict(hidden_tiles=tuple(range(1, 65)), cache_tokens=(True, False))):
            with self.assertRaises(InvalidIR):
                sweep(base, **options)
        with self.assertRaises(InvalidIR):
            Design(g, (base, replace(base, moe=moe.Policy(fuse_router=False))))
        with self.assertRaises(InvalidIR):
            moe.search(p, block=12)
        with self.assertRaises(InvalidIR):
            rv64.Options.parse({**json.loads(json.dumps(base.describe())), "moe": {"columns": 1}})
        with self.assertRaises(InvalidIR):
            rv64.Options(moe=True)

    def test_large_gather_avoided(self):
        b = Builder("bounded")
        v = layer(b, tokens=11, width=16, hidden=48, outputs=36, k=3)
        g = b.finish(v)
        data = feeds(g)
        baseline = rv64.lower(g)
        scheduled = compile_layer(g, block=24, columns=2, hidden_tile=17)
        self.assertLess(scheduled.scheduled.plan.nbytes, baseline.scheduled.plan.nbytes//2)
        limits = reference.Limits(max_elements=10000)
        with self.assertRaisesRegex(InvalidIR, "element limit"):
            reference.evaluate(g, data, limits=limits)
        replay = rv64.replay_scheduled(scheduled, data, limits=limits)
        self.assertEqual(len(replay.experts), 1)
        self.assertEqual(replay.outputs[v].type, g.types[v])
        self.assertTrue(rv64.emit_source(scheduled).count(b"__syncthreads()") == 3)


if __name__ == "__main__":
    unittest.main()
