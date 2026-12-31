# SPDX-License-Identifier: Apache-2.0
"""Independent numerical checks for classification and whole-model selection."""

from dataclasses import asdict, replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.lowp.classes import Classification, classify
from aigpu_cc.lowp.deployment import Deployment, Recipe
from aigpu_cc.lowp.drift import Thresholds
from aigpu_cc.lowp.qualification import Batch, Bounds, Gates, admit, qualify
from aigpu_cc.lowp.rewrite import Rule
from aigpu_cc.lowp.selection import Comparison, Variant, compare


def softmax(values):
    exp = np.exp(values - values.max(axis=-1, keepdims=True))
    return exp / exp.sum(axis=-1, keepdims=True)


class Prediction(unittest.TestCase):
    def test_small_tail(self):
        x = Tensor.from_array([0., -60.], dtype="fp32")
        y = Tensor.from_array([0., -40.], dtype="fp32")
        config = Classification("logits", max_tv=0., max_mean_kl=0., max_loss_increase=0.)
        report = classify(x, y, config, labels=Tensor.from_array(0, dtype="i32"))
        a, b = math.exp(-60.), math.exp(-40.)
        delta = math.log1p(b) - math.log1p(a)
        self.assertEqual(report.rejected, ("max_mean_kl", "max_tv", "max_loss_increase"))
        self.assertAlmostEqual(report.mean_kl/(delta-20*a), 1.)
        self.assertAlmostEqual(report.max_tv/(b-a), 1.)
        self.assertAlmostEqual(report.labeled.loss_increase/delta, 1.)

    def test_nearby_distributions(self):
        x = Tensor.from_array([0., 0.], dtype="fp32")
        y = Tensor.from_array([0., 1e-20], dtype="fp32")
        step = float(y.array()[1])
        result = classify(x, y, Classification("y"), labels=Tensor.from_array(0, dtype="i32"))
        self.assertAlmostEqual(result.mean_kl/(step**2/8), 1.)
        self.assertAlmostEqual(result.max_tv/(step/4), 1.)
        self.assertAlmostEqual(result.labeled.loss_increase/(step/2), 1.)

    def test_stability(self):
        rng = np.random.default_rng(938)
        first = rng.normal(size=(32, 9, 257))
        second = first + rng.normal(size=first.shape) * .3
        x, y = (Tensor.from_array(v, dtype="bf16", layout="column") for v in (first, second))
        a, b = (v.array().astype("f8") for v in (x, y))
        labels = rng.integers(0, 257, size=a.shape[:-1], dtype=np.int32)
        labels[::3, 2:] = -100
        target = Tensor.from_array(labels)
        config = Classification("logits", top_k=13, min_match=1., min_overlap=1., max_mean_kl=0., max_tv=0.)
        result = classify(x, y, config, labels=target)
        mask = labels != -100
        p = softmax(a[mask])
        q = softmax(b[mask])
        tv = .5*np.abs(p-q).sum(-1)
        kl = (p * np.log(p/q)).sum(-1)
        i, j = np.nonzero(mask)
        index = int(tv.argmax())
        self.assertAlmostEqual(tv[index], result.max_tv)
        self.assertEqual(result.max_tv_position, (i[index], j[index]))
        self.assertAlmostEqual(kl.mean(), result.mean_kl)
        self.assertEqual(result.ignored, np.sum(~mask))
        self.assertEqual(result.rows, np.sum(mask))
        self.assertEqual(result.rejected, ("min_match", "min_overlap", "max_mean_kl", "max_tv"))
        k = config.top_k
        top_a, top_b = (np.argsort(-v, axis=-1, kind="stable")[:, :k] for v in (p, q))
        overlap = sum(len(set(u) & set(v)) for u, v in zip(top_a, top_b, strict=True))
        self.assertEqual(result.top_k_intersection, overlap)
        self.assertEqual(result.top_one_retained, np.count_nonzero(top_a[:, :1] == top_b))
        self.assertEqual(result.top_one_equal, np.count_nonzero(top_a[:, 0] == top_b[:, 0]))
        self.assertAlmostEqual(result.overlap, overlap/top_a.size)
        self.assertEqual(result.labeled.baseline_correct, np.sum(top_a[:, 0] == labels[mask]))
        self.assertEqual(result.labeled.converted_correct, np.sum(top_b[:, 0] == labels[mask]))
        self.assertEqual(result.labeled.baseline_top_k_correct, np.sum(top_a == labels[mask, None]))
        self.assertEqual(result.labeled.converted_top_k_correct, np.sum(top_b == labels[mask, None]))
        rows = np.arange(len(top_a))
        self.assertAlmostEqual(result.labeled.baseline_loss, -np.log(p[rows, labels[mask]]).mean())
        self.assertAlmostEqual(result.labeled.converted_loss, -np.log(q[rows, labels[mask]]).mean())
        self.assertEqual(result.describe()["labeled"], asdict(result.labeled))
        self.assertTrue(classify(x, x, config).accepted)

    def test_ties_and_extremes(self):
        config = Classification("scores", 2, max_loss_increase=0., max_accuracy_drop=0.)
        x = Tensor.from_array([5., 5., 5.], dtype="fp16")
        y = Tensor.from_array([5., 7., 5.], dtype="fp16")
        target = Tensor.from_array(0, dtype="i32")
        report = classify(x, y, config, labels=target)
        self.assertEqual(report.top_one_equal, 0)
        self.assertEqual(report.top_one_retained, 1)
        self.assertEqual(report.overlap, 1)
        self.assertEqual(report.rejected, ("max_accuracy_drop", "max_loss_increase"))
        self.assertEqual(report.max_tv_position, ())
        a = np.full(70_000, -1.e30, dtype="f4")
        a[0] = 1.e30
        result = classify(Tensor.from_array(a), Tensor.from_array(a[::-1]), Classification("tail"))
        self.assertEqual(result.match, 0)
        self.assertGreater(result.mean_kl, 1.e30)
        self.assertEqual(result.max_tv, 1)
        self.assertIsNone(result.labeled)
        nonfinite = Tensor.from_array([0., np.nan, np.inf], dtype="fp16")
        result = classify(x, nonfinite, Classification("scores"))
        self.assertEqual(result.nonfinite, 1)
        self.assertEqual(result.rejected, ("nonfinite",))

    def test_reject(self):
        for kwargs in ({"top_k": 0}, {"max_accuracy_drop": 2.}, {"min_match": np.nan},
                       {"max_mean_kl": np.inf}, {"ignore_index": 0}, {"min_overlap": True}):
            with self.assertRaises(InvalidIR):
                Classification("scores", **kwargs)
        x = Tensor.from_array([[2., 3.]], dtype="fp32")
        with self.assertRaisesRegex(InvalidIR, "labels"):
            classify(x, x, Classification("x", max_loss_increase=2.))
        with self.assertRaisesRegex(InvalidIR, "at least"):
            classify(x, x, Classification("x", top_k=3))
        with self.assertRaisesRegex(InvalidIR, "class limit"):
            classify(x, x, Classification("x"), max_classes=1)
        for labels in ([-100], [2], [-101], [0, 1]):
            with self.assertRaises(InvalidIR):
                classify(x, x, Classification("x"), labels=Tensor.from_array(labels, dtype="i32"))


def classifier():
    b = Builder("classifier")
    x = b.input("x", (4, 9), "fp32")
    w = b.input("w", (9, 12), "fp32")
    v = b.input("v", (12, 7), "fp32")
    y = b.op("matmul", x, w, name="hidden", activation="silu")
    return b.finish(b.op("matmul", y, v, name="scores"))


def examples(rng):
    return {key.name: Tensor.from_array(rng.normal(size=key.type.shape), spec=key.type)
            for key in classifier().inputs}


class Validation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.graph = classifier()
        self.batches = []
        rng = np.random.default_rng(238)
        for name in ("first", "second"):
            case = self.root/name
            labels = self.root/(name + "_labels")
            write_checkpoint(case, examples(rng))
            write_checkpoint(labels, {"labels": Tensor.from_array([0, -100, 6, 2], dtype="i32")})
            self.batches.append(Batch(name, case, labels))
        self.variants = []
        for mode in ("mxfp4", "mxfp6_e3m2", "mxfp8"):
            recipe = Recipe(tuple(Rule(key, mode, mode) for key in ("hidden", "scores")))
            self.variants.append(Variant(mode, Deployment.build(self.graph, recipe)))
        self.deployment = self.variants[0].deployment
        self.gates = Gates(Thresholds(min_cosine=0.), Classification("scores", top_k=3), taps=True)

    def test_evidence(self):
        result = qualify(self.deployment, self.batches, gates=self.gates)
        self.assertTrue(result.accepted)
        self.assertEqual(result.admission.result_bytes, 2*4*4*(12+7))
        self.assertEqual(result.observations[0].numeric.taps[0].name, "hidden")
        self.assertEqual(result.observations[0].classification.rows, 3)
        record = result.describe()
        self.assertEqual(record["admission"]["compared"], ("scores", "hidden"))
        self.assertEqual(Gates.parse(record["policy"]), self.gates)
        path = self.root/"evidence"
        result.write(path)
        with self.assertRaises(FileExistsError):
            result.write(path)
        repeated = qualify(self.deployment, result.cases(), gates=self.gates)
        repeated.check(path, expected_sha256=result.digest())
        with self.assertRaisesRegex(InvalidIR, "supplied digest"):
            result.check(path, expected_sha256="0"*64)
        other = qualify(self.deployment, self.batches[::-1], gates=self.gates)
        with self.assertRaisesRegex(InvalidIR, "recomputation"):
            other.check(path)
        shifted = list(result.cases())
        shifted[0] = replace(shifted[0], inputs=self.batches[-1].inputs)
        with self.assertRaisesRegex(InvalidIR, "input digest"):
            qualify(self.deployment, shifted, gates=self.gates)
        strict = replace(self.gates, numeric=Thresholds(max_abs=0))
        bad = qualify(self.deployment, self.batches, gates=strict)
        self.assertFalse(bad.accepted)
        self.assertEqual(bad.rejected, ("first", "second"))

    def test_preflight(self):
        with patch.object(Batch, "load", side_effect=AssertionError("admit must precede I/O")):
            for key in ("max_batches", "max_read", "max_results", "max_total_work", "max_records", "max_classes"):
                with self.assertRaises(InvalidIR):
                    qualify(self.deployment, self.batches, gates=self.gates, bounds=Bounds(**{key: 1}))
            for batches in ([], self.batches*2, [Batch("empty", None)], [self.batches[0], Batch("z", "inputs")]):
                with self.assertRaises(InvalidIR):
                    qualify(self.deployment, batches, gates=self.gates)
            with self.assertRaisesRegex(InvalidIR, "classification"):
                qualify(self.deployment, self.batches)
            with self.assertRaisesRegex(InvalidIR, "output"):
                qualify(self.deployment, self.batches, gates=Gates(classification=Classification("hidden")))
            for invalid in ({"taps": 1}, {"classification": {}}, {"numeric": {"ignored": 1}}, []):
                with self.assertRaises(InvalidIR):
                    Gates.parse(invalid)
        bad = [replace(b, labels=b.inputs) for b in self.batches]
        with self.assertRaisesRegex(InvalidIR, "single labels"):
            qualify(self.deployment, bad, gates=self.gates)
        write_checkpoint(self.root/"bad", {"labels": Tensor.from_array([0], dtype="i32")})
        bad = [replace(b, labels=self.root/"bad") for b in self.batches]
        with self.assertRaisesRegex(InvalidIR, "expected labels"):
            qualify(self.deployment, bad, gates=self.gates)

    def test_selection(self):
        comparison = compare(self.variants, self.batches, gates=self.gates)
        self.assertGreater(len(comparison.frontier), 1)
        self.assertEqual(comparison.choose(criterion="size").name, "mxfp4")
        for variant in comparison.trials:
            best = min((v.rms, v.nbytes) for v in comparison.trials if v.nbytes <= variant.nbytes)
            self.assertEqual(comparison.choose(capacity=variant.nbytes).rms, best[0])
            self.assertGreaterEqual(variant.maximum, variant.rms)
            self.assertIsNotNone(variant.min_agreement)
        self.assertEqual(comparison.describe()["frontier"][-1], comparison.choose().name)
        with self.assertRaisesRegex(InvalidIR, "no accepted"):
            comparison.choose(capacity=1)
        for variants in ([], self.variants*2, [self.variants[0], replace(self.variants[0], name="test")]):
            with self.assertRaises(InvalidIR):
                compare(variants, self.batches, gates=self.gates)
        trial = comparison.trials[0]
        swapped = replace(trial.evidence, observations=trial.evidence.observations[::-1])
        with self.assertRaisesRegex(InvalidIR, "digests"):
            Comparison((replace(trial, evidence=swapped), comparison.trials[1]))
        single = Recipe((self.deployment.recipe.rules[1],))
        only = Variant("single", Deployment.build(self.graph, single))
        with self.assertRaisesRegex(InvalidIR, "identical intermediate"):
            compare([only, self.variants[0]], self.batches, gates=self.gates)
        bound = max(admit(v.deployment, self.batches, gates=self.gates).total_work for v in self.variants)
        with self.assertRaisesRegex(InvalidIR, "corpus work"):
            compare(self.variants, self.batches, gates=self.gates, bounds=Bounds(max_total_work=bound))

    def test_constant_graph(self):
        graph = self.graph.specialize(examples(np.random.default_rng(17)))
        model = Deployment.build(graph, self.deployment.recipe)
        result = qualify(model, [Batch("frozen", None)])
        self.assertEqual(result.admission.read_bytes, 0)
        self.assertTrue(result.accepted)
