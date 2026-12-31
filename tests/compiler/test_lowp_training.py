# SPDX-License-Identifier: Apache-2.0
"""Quantization objectives, measured format allocation and checked model I/O."""

from dataclasses import replace
from fractions import Fraction
from itertools import product
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import ArithmeticFault, InvalidIR, Tensor
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.lowp import Format, pack
from aigpu_cc.lowp.balance import Limits, Sweep, sweep
from aigpu_cc.lowp.calibration import Search, calibrate
from aigpu_cc.lowp.checkpoint import Archive, Budget, convert
from aigpu_cc.lowp.manifest import CATALOG, Catalog, Plan, Request
from aigpu_cc.lowp.quality import compare, distribution
from aigpu_sdk.weights import CheckpointError, open_weights


class Objective(unittest.TestCase):
    def test_brute_force(self):
        rng = np.random.default_rng(417)
        for kind in Format:
            shape = (2, 3, kind.group+3)
            x = Tensor.from_array(rng.normal(size=shape), dtype="fp32")
            importance = Tensor.from_array(rng.random(shape[-1]), dtype="bf16")
            for metric in ("mse", "mae", "max_abs"):
                search = Search(metric, radius=2)
                outcome = calibrate(x, kind, search=search, importance=importance)
                scores = []
                sf = outcome.packed.scales.array()
                for row in np.ndindex(*shape[:-1]):
                    for pos, first in enumerate(range(0, shape[-1], kind.group)):
                        arr = x.array()[row][first:first+kind.group]
                        weights = importance.array()[first:first+kind.group]
                        initial = kind.choose(float(np.max(np.abs(arr))))
                        candidates = []
                        for delta in search.offsets:
                            code = initial+delta
                            if not kind.scale.lowest <= code <= kind.scale.highest:
                                continue
                            factor = kind.scale.decode(code)
                            losses = []
                            for sample, weight in zip(arr, weights, strict=True):
                                codepoint = kind.element.encode(float(sample), factor)
                                after = kind.element.decode(codepoint, factor)
                                error = abs(float(sample) - after)
                                losses.append(float(weight)*(error**2 if metric == "mse" else error))
                            candidates.append((max(losses) if metric == "max_abs" else math.fsum(losses), code))
                        loss, best = min(candidates, key=lambda v: v[0])
                        self.assertEqual(best, sf[(*row, pos)])
                        scores.append(loss)
                measured = max(scores) if metric == "max_abs" else math.fsum(scores) / x.type.numel
                self.assertAlmostEqual(measured, outcome.report.loss)
                self.assertLessEqual(outcome.report.loss, outcome.report.baseline)
                self.assertEqual(outcome.report.importance_sha256, importance.digest())
                self.assertEqual(outcome.describe()["packed"], outcome.packed.describe())

    def test_error_report(self):
        rng = np.random.default_rng(716)
        for mode in Format:
            for axis in (0, 1):
                x = Tensor.from_array(rng.normal(size=(37, 11)), dtype="fp16", layout="column")
                baseline = pack(x, mode, axis)
                trial = calibrate(x, mode, axis, search=Search(radius=3))
                quality = compare(x, trial.packed)
                self.assertEqual(quality.distribution, distribution(trial.packed))
                self.assertEqual(quality.distribution.elements, x.type.numel)
                self.assertAlmostEqual(quality.mse, trial.report.loss)
                self.assertAlmostEqual(compare(x, baseline).mse, trial.report.baseline)
                a = x.array().astype("f8")
                b = trial.packed.unpack().array().astype("f8")
                delta = np.abs(a-b)
                expected = np.sum(a*b)/np.linalg.norm(a)/np.linalg.norm(b)
                self.assertAlmostEqual(expected, quality.cosine)
                self.assertAlmostEqual(delta.mean(), quality.mae)
                self.assertEqual(delta.max(), quality.maximum_absolute.error)
                self.assertEqual(delta[quality.maximum_absolute.position], delta.max())
                self.assertEqual(quality.exact, np.sum(delta == 0))
                self.assertTrue(math.isfinite(quality.sqnr_db))
                self.assertIsNotNone(quality.maximum_relative)
                self.assertAlmostEqual(quality.describe()["mse"], np.mean(delta**2))

    def test_invalid_settings(self):
        x = Tensor.from_array([0., -0., 0.], dtype="fp32")
        y = calibrate(x, "mxfp4", search=Search(radius=3))
        self.assertEqual(y.report.changed, 0)
        self.assertEqual(y.report.reduction, 0)
        result = compare(x, y.packed)
        self.assertEqual(result.distribution.signed_zeros, 1)
        self.assertEqual(result.distribution.zeros, 3)
        self.assertEqual(result.exact, 3)
        for metric in (result.sqnr_db, result.cosine, result.maximum_relative):
            self.assertIsNone(metric)
        with self.assertRaisesRegex(InvalidIR, "candidate"):
            calibrate(x, "mxfp4", search=Search(radius=3), max_work=20)
        for invalid in ([-1., 2., 3.], [1., np.nan, -1.], [0., 0., 0.]):
            weights = Tensor.from_array(invalid, dtype="fp32")
            with self.assertRaises(ArithmeticFault):
                calibrate(x, "mxfp4", importance=weights)
        with self.assertRaises(InvalidIR):
            calibrate(x, "mxfp4", importance=Tensor.from_array([2.], dtype="fp32"))
        with self.assertRaises(InvalidIR):
            Search("unknown")
        with self.assertRaises(InvalidIR):
            Search("mse", 33)


class Checkpoints(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        rng = np.random.default_rng(1009)
        self.values = {
            "w": Tensor.from_array(rng.normal(size=(11, 35)), dtype="fp32"),
            "model.β": Tensor.from_array(rng.normal(size=(6, 5, 7)), dtype="fp16"),
            "v": Tensor.from_array(rng.normal(size=(37, 2)), dtype="bf16"),
        }
        self.source = self.root / "base"
        self.encoded = self.root / "packed"
        self.decoded = self.root / "decoded"
        write_checkpoint(self.source, self.values)
        self.budget = Budget(chunk_bytes=300, shard_bytes=400)
        self.requests = [
            Request("w", "mxfp4", search=Search(radius=2), source_sha256=self.values["w"].digest()),
            Request("v", "mxfp6_e2m3", axis=0),
            Request("model.β", "nvfp4", axis=1, search=Search("max_abs", 3)),
        ]
        self.store = self.enterContext(open_weights(self.source))

    def test_stream(self):
        with patch.object(self.store, "raw", side_effect=AssertionError("premature read")):
            plan = Plan.build(self.store, self.requests, budget=self.budget)
            self.assertEqual(plan.input_bytes, self.store.nbytes)
            self.assertGreater(plan.work, sum(x.type.numel for x in self.values.values()))
        initial = convert(self.store, self.encoded, self.requests, budget=self.budget)
        digest = initial.catalog.digest()
        self.assertEqual(initial.catalog.nbytes, plan.output_bytes)
        self.assertGreater(len(initial.shards), 1)
        self.assertEqual(initial.catalog, Catalog.decode(initial.catalog.encode(), expected_sha256=digest))
        fresh = convert(self.store, self.root/"again", self.requests, expected_catalog_sha256=digest)
        self.assertEqual(fresh.catalog, initial.catalog)
        with Archive(self.encoded, expected_sha256=digest, budget=self.budget) as data:
            checked = data.verify(source=self.store)
            self.assertEqual(checked["verified_bytes"], plan.output_bytes)
            for key in self.requests:
                tensor = self.values[key.name]
                result = calibrate(tensor, key.format, key.axis, search=key.search)
                self.assertEqual(result.packed, data.load(key.name))
                metrics = initial.describe()["calibration"][key.name]
                self.assertAlmostEqual(metrics["loss"], result.report.loss)
                self.assertEqual(metrics["offsets"], result.report.offsets)
                with self.assertRaisesRegex(InvalidIR, "budget"):
                    data.load(key.name, max_bytes=3)
            with self.assertRaisesRegex(InvalidIR, "shard_bytes"):
                data.unpack(self.decoded)
        with self.assertRaisesRegex(InvalidIR, "closed"):
            data.verify()
        with Archive(self.encoded, budget=Budget(chunk_bytes=300)) as data:
            written = data.unpack(self.decoded)
            written.verify()
            with open_weights(self.decoded) as store:
                for name in self.values:
                    self.assertEqual(store.raw(name), data.load(name).unpack().data)

    def test_bounds_before_reads(self):
        with patch.object(self.store, "raw", side_effect=AssertionError("premature read")):
            for key in Budget.__slots__:
                with self.assertRaises(InvalidIR):
                    convert(self.store, self.encoded, self.requests, budget=Budget(**{key: 2}))
            for requests in ([], self.requests * 2, [Request("z", "mxbf8")]):
                with self.assertRaises(InvalidIR):
                    convert(self.store, self.encoded, requests)
            self.assertFalse(self.encoded.exists())

    def test_changed_source_and_bad_digest(self):
        bad = [replace(self.requests[0], source_sha256="0"*64)]
        with self.assertRaisesRegex(InvalidIR, "source digest"):
            convert(self.store, self.encoded, bad)
        with self.assertRaisesRegex(InvalidIR, "expected catalog"):
            convert(self.store, self.encoded, self.requests, expected_catalog_sha256="1"*64)
        self.assertFalse(self.encoded.exists())
        receipt = convert(self.store, self.encoded, self.requests)
        with self.assertRaisesRegex(InvalidIR, "supplied digest"):
            Archive(self.encoded, expected_sha256="2"*64)
        with self.assertRaises(FileExistsError):
            convert(self.store, self.encoded, self.requests)
        # A sign-preserving perturbation may preserve every packed bit.
        changed = self.values["w"].array().copy()
        changed[1, 2] = np.nextafter(changed[1, 2], np.float32(0.))
        write_checkpoint(self.root/"other", {**self.values, "w": Tensor.from_array(changed)})
        with Archive(self.encoded) as arc, open_weights(self.root/"other") as other:
            with self.assertRaisesRegex(InvalidIR, "source digest|recomputation"):
                arc.verify(source=other)
        content = receipt.catalog.encode()
        (self.encoded/CATALOG).write_bytes(content+b" ")
        with self.assertRaisesRegex(InvalidIR, "canonical"):
            Archive(self.encoded)

    def test_checked_file_extent(self):
        convert(self.store, self.encoded, self.requests)
        with open_weights(self.encoded) as store:
            info = store.region("w.packed")
        shard = self.encoded/info.shard
        with Archive(self.encoded) as archive:
            payload = bytearray(shard.read_bytes())
            payload[info.offset] ^= 1
            shard.write_bytes(payload)
            with self.assertRaisesRegex(CheckpointError, "changed"):
                archive.load("w")
        with Archive(self.encoded) as archive:
            with self.assertRaisesRegex(InvalidIR, "payload digest"):
                archive.load("w")
            with self.assertRaisesRegex(InvalidIR, "payload digest"):
                archive.unpack(self.decoded)
            self.assertFalse(self.decoded.exists())

    def test_precision_curve_optimality(self):
        jobs = [Sweep(name, weight=i+1) for i, name in enumerate(self.values)]
        for method in ("mse", "mae", "max_abs"):
            result = sweep(self.store, jobs, search=Search(method, radius=1))
            self.assertEqual(result.describe()["minimum_bytes"], result.states[0].nbytes)
            choices = []
            for combination in product(*result.groups):
                values = [v.score for v in combination]
                loss = max(values) if method == "max_abs" else sum(values, Fraction())
                choices.append((loss, sum(v.nbytes for v in combination)))
            for limit in sorted({pair[1] for pair in choices}):
                expected = min(pair for pair in choices if pair[1] <= limit)
                selection = result.choose(limit)
                self.assertEqual((selection.state.score, selection.state.nbytes), expected)
            with self.assertRaisesRegex(InvalidIR, "minimum"):
                result.choose(result.states[0].nbytes-1)
            chosen = result.choose(result.states[-1].nbytes)
            receipt = chosen.apply(self.store, self.root/method)
            self.assertEqual(receipt.catalog, chosen.catalog)
        with self.assertRaisesRegex(InvalidIR, "transition"):
            sweep(self.store, jobs, limits=Limits(transitions=3))
        with self.assertRaisesRegex(InvalidIR, "state"):
            sweep(self.store, jobs, limits=Limits(states=1))
        with self.assertRaisesRegex(InvalidIR, "max_work"):
            sweep(self.store, jobs, budget=Budget(max_work=450))
        with self.assertRaisesRegex(InvalidIR, "digest"):
            sweep(self.store, [replace(jobs[0], source_sha256="0"*64)])
        with self.assertRaises(InvalidIR):
            Sweep("v", ("mxfp4", "mxfp4"))
