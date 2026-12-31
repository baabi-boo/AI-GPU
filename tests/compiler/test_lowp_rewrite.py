# SPDX-License-Identifier: Apache-2.0
"""Regression coverage for approximate graph transformations and quality admission."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, dumps, loads
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.lowp import pack, product
from aigpu_cc.lowp.calibration import Search
from aigpu_cc.lowp.checkpoint import Archive, convert
from aigpu_cc.lowp.manifest import Request
from aigpu_cc.lowp.deployment import Deployment, Recipe
from aigpu_cc.lowp.drift import Thresholds, assess, difference
from aigpu_cc.lowp.rewrite import Options, Rule, plan, rewrite
from aigpu_cc.reference import Limits, evaluate
from aigpu_sdk.weights import open_weights


def projection(*, dtype="bf16", layout="column", activation="relu", bias=True):
    rng = np.random.default_rng(1701)
    b = Builder("projection")
    args = {
        "microscale_0": Tensor.from_array(rng.normal(size=(2, 3, 35)), dtype=dtype, layout=layout),
        "weight": Tensor.from_array(rng.normal(size=(5, 35)), dtype=dtype, layout=layout),
    }
    if bias:
        args["bias"] = Tensor.from_array(rng.normal(size=5), dtype="fp32")
    names = [b.input(key, value.type) for key, value in args.items()]
    b.op("matmul", *names, name="dead", transpose_b=True)
    out = b.op("matmul", *names, name="out", activation=activation, transpose_b=True)
    result = b.op("softmax", out, name="score", axis=-1)
    return b.finish(result), args


class Lowering(unittest.TestCase):
    rule = Rule("out", "mxfp8", "nvfp4")

    def test_dynamic_conversion(self):
        for dtype, activation in zip(("fp16", "bf16", "fp32"), ("none", "relu", "gelu"), strict=True):
            graph, args = projection(dtype=dtype, activation=activation, bias=activation != "none")
            change = rewrite(graph, [self.rule])
            self.assertEqual(change.selection.removed, frozenset())
            self.assertEqual(change.replay_inputs(args), args)
            self.assertNotIn("dead", change.graph.values)
            self.assertEqual(change.graph, loads(dumps(change.graph)))
            self.assertEqual(sum(n.kind == "dot_scaled" for n in change.graph.nodes), 1)
            self.assertEqual(change.selection.operands[0].origin, "dynamic")
            packed = [pack(args[a.original], a.blocks.format, a.blocks.axis) for a in change.selection.operands]
            p, q = change.pairs
            self.assertNotEqual(p.values, "microscale_0")
            self.assertIn(q.scales, change.graph.values)
            dot = next(n.name for n in change.graph.nodes if n.kind == "dot_scaled")
            tapped = change.graph.slice((dot, p.values, q.scales), keep_inputs=True)
            result = evaluate(tapped, args)
            self.assertEqual(result[p.values], packed[0].values)
            self.assertEqual(result[q.scales], packed[1].scales)
            self.assertEqual(result[dot], product(*packed))
            loose = assess(change, args)
            self.assertTrue(loose.accepted)
            self.assertEqual(loose.taps, ())
            strict = assess(change, args, taps=True, policy=Thresholds(max_abs=0))
            self.assertFalse(strict.accepted)
            self.assertEqual(strict.taps[0].name, "out")
            self.assertIn("max_abs", strict.taps[0].rejected)
            self.assertEqual(strict.describe()["execution"], "cpu_reference")
            self.assertEqual(strict.outputs[0].elements, 30)

    def test_calibrated_constants_and_pair_reuse(self):
        b = Builder()
        x = b.input("x", (2, 8), "fp32")
        w = b.constant("w", Tensor.from_array(np.arange(32).reshape(8, 4), dtype="fp32"))
        y = b.op("matmul", x, w, name="y")
        z = b.op("matmul", x, w, name="z", activation="silu")
        out = b.op("add", y, z)
        graph = b.finish(out)
        rules = [Rule("z", "mxfp4", "mxbf8"), Rule("y", "mxfp4", "mxbf8")]
        opts = Options(Search("mae", radius=3))
        selection = plan(graph, rules, options=opts)
        self.assertEqual([p.node for p in selection.products], ["y", "z"])
        self.assertEqual(len(selection.operands), 2)
        self.assertEqual(selection.work, 7*32)
        change = rewrite(graph, rules, options=opts)
        self.assertEqual(selection, change.selection)
        self.assertNotIn("w", change.graph.values)
        self.assertEqual(len(change.graph.constants), 2)
        self.assertEqual(len(change.reports), 1)
        args = {"x": Tensor.splat(b.type(x), 1.03125)}
        self.assertTrue(assess(change, args, taps=True).accepted)
        different = [replace(rules[0], lhs="mxbf8"), rules[1]]
        self.assertEqual(len(rewrite(graph, different).selection.operands), 3)
        for invalid in (replace(opts, max_calibration_work=selection.work-1),
                        replace(opts, max_packed_bytes=selection.nbytes-1)):
            with self.assertRaises(InvalidIR):
                rewrite(graph, rules, options=invalid)

    def test_exclusion(self):
        graph, args = projection()
        for rules in ([], [self.rule, self.rule], [replace(self.rule, node="dead")],
                      [replace(self.rule, node="score")], [replace(self.rule, node="weight")]):
            with self.assertRaises(InvalidIR):
                plan(graph, rules)
        with self.assertRaisesRegex(InvalidIR, "without a constant"):
            plan(graph, [self.rule], options=Options(Search(radius=1)))
        with self.assertRaisesRegex(InvalidIR, "embed"):
            rewrite(graph, [self.rule], options=Options(embed=True))
        with self.assertRaisesRegex(InvalidIR, "catalog"):
            rewrite(graph, [self.rule], weights={"weight": "model.weight"})
        change = rewrite(graph, [self.rule])
        with self.assertRaisesRegex(InvalidIR, "results budget"):
            assess(change, args, max_results_bytes=239)
        with self.assertRaises(InvalidIR):
            assess(change, args, limits=Limits(max_elements=10))

    def test_drift(self):
        a = np.ones((257, 257), dtype="f4")
        b = a.copy()
        b[256, 251] = -2
        original, after = (Tensor.from_array(x, dtype="bf16", layout="column") for x in (a, b))
        diff = difference("test", original, after, Thresholds(2, 0, 1))
        self.assertEqual(diff.max_position, (256, 251))
        self.assertEqual(diff.max_abs, 3.)
        self.assertEqual(diff.bitwise_changes, 1)
        self.assertEqual(diff.rejected, ("max_abs", "max_relative_l2", "min_cosine"))
        self.assertAlmostEqual(diff.relative_l2, 3/257)
        floating = lambda data: Tensor.from_array(data, dtype="fp32")
        zero = floating([0.])
        empty = difference("empty", zero, floating([-0.]), Thresholds(0., 0., 1.))
        self.assertEqual(empty.bitwise_changes, 1)
        self.assertTrue(empty.accepted)
        self.assertIsNone(empty.cosine)
        self.assertIsNone(empty.relative_l2)
        nonzero = difference("n", zero, floating([1.]), Thresholds(None, 10, -1))
        self.assertEqual(nonzero.rejected, ("max_relative_l2", "min_cosine"))
        bad = difference("bad", zero, floating([np.inf]), Thresholds())
        self.assertEqual(bad.rejected, ("nonfinite",))
        self.assertEqual(bad.nonfinite, 1)
        x = Tensor.from_array([1], dtype="u8")
        y = Tensor.from_array([2], dtype="u8")
        self.assertFalse(difference("int", x, y, Thresholds(8)).accepted)
        for value in (np.nan, np.inf, True, -1, 2**4096):
            with self.assertRaises(InvalidIR):
                Thresholds(max_abs=value)
        with self.assertRaises(InvalidIR):
            Thresholds(min_cosine=-2)


class Persisted(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.graph, self.baseline = projection()
        self.runtime = dict(self.baseline)
        w = self.runtime.pop("weight")
        self.key = "model.weight"
        write_checkpoint(self.root/"weights", {self.key: w})
        write_checkpoint(self.root/"runtime", self.runtime)
        with open_weights(self.root/"weights") as source:
            convert(source, self.root/"packed", [Request(self.key, "mxfp4")])
            convert(source, self.root/"changed", [Request(self.key, "mxfp4", search=Search(radius=1))])
        self.arc = self.enterContext(Archive(self.root/"packed"))
        self.changed = self.enterContext(Archive(self.root/"changed"))
        self.recipe = Recipe.parse({
            "rules": [{"node": "out", "lhs": "mxfp8", "rhs": "mxfp4"}],
            "weights": {"weight": self.key},
        })

    def test_packed_operand(self):
        for embed in (True, False):
            recipe = replace(self.recipe, options=Options(embed=embed))
            deployment = Deployment.build(self.graph, recipe, archive=self.arc)
            self.assertEqual(deployment.ordinary, tuple(self.runtime))
            self.assertEqual(len(deployment.change.external), 0 if embed else 2)
            archive = None if embed else self.arc
            if not embed:
                with self.assertRaisesRegex(InvalidIR, "original packed"):
                    deployment.bind(self.runtime)
            arguments = deployment.bind(self.runtime, archive=archive)
            self.assertEqual(arguments, deployment.read_inputs(self.root/"runtime", archive=self.arc))
            self.assertEqual(arguments, deployment.change.replay_inputs(self.baseline, archive=archive))
            with self.assertRaisesRegex(InvalidIR, "packed checkpoint"):
                deployment.bind(self.runtime, archive=self.changed)
            with self.assertRaisesRegex(InvalidIR, "ordinary"):
                deployment.bind(self.baseline, archive=archive)
            with self.assertRaisesRegex(InvalidIR, "runtime byte budget"):
                deployment.read_inputs(self.root/"absent", archive=archive, max_bytes=1)
            with self.assertRaisesRegex(InvalidIR, "differs from the checkpoint source"):
                tampered = dict(self.baseline, weight=Tensor.splat(self.baseline["weight"].type, 0.))
                assess(deployment.change, tampered, archive=archive)
            current = evaluate(deployment.graph, arguments)
            if embed:
                expected = current
            else:
                self.assertEqual(current, expected)
            target = self.root/str(embed)
            deployment.write(target)
            rebuilt = Deployment.read(target, expected_sha256=deployment.digest(), archive=self.arc)
            self.assertEqual(deployment, rebuilt)
            with self.assertRaises(FileExistsError):
                deployment.write(target)
            with self.assertRaisesRegex(InvalidIR, "supplied digest"):
                Deployment.read(target, expected_sha256="0"*64, archive=self.arc)
            with self.assertRaisesRegex(InvalidIR, "local limits"):
                Deployment.read(target, max_packed_bytes=3, archive=self.arc)
            with self.assertRaisesRegex(InvalidIR, "canonical"):
                Deployment.read(target, archive=self.changed)
            for name, expected_error in (("graph", "transformed"), ("original", "source digest"),
                                         ("rewrite", "canonical")):
                path = target/(name + ".json")
                before = path.read_bytes()
                path.write_bytes(before+b" ")
                with self.assertRaisesRegex(InvalidIR, expected_error):
                    Deployment.read(target, archive=self.arc)
                path.write_bytes(before)

    def test_invalid_binding(self):
        for key in ("missing", "bias", "score"):
            with self.assertRaises(InvalidIR):
                Deployment.build(self.graph, replace(self.recipe, bindings=((key, self.key),)), archive=self.arc)
        with self.assertRaisesRegex(InvalidIR, "format"):
            rule = replace(self.recipe.rules[0], rhs="nvfp4")
            Deployment.build(self.graph, replace(self.recipe, rules=(rule,)), archive=self.arc)
        b = Builder()
        x = b.input("x", (3, 35), "bf16")
        weight = b.input("weight", (5, 35), "bf16")
        copy = b.op("copy", weight)
        out = b.op("matmul", x, weight, name="out", transpose_b=True)
        with self.assertRaisesRegex(InvalidIR, "unpacked operand"):
            Deployment.build(b.finish(out, copy), self.recipe, archive=self.arc)
        with self.assertRaisesRegex(InvalidIR, "live graph"):
            Deployment.build(b.finish(out, weight), self.recipe, archive=self.arc)
        for invalid in ({}, {"rules": []}, {"rules": ["x"]}, {"rules": [], "pending": True},
                        {**self.recipe.describe(), "options": {"search": {"invalid": 3}}}):
            with self.assertRaises(InvalidIR):
                Recipe.parse(invalid)
