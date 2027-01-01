# SPDX-License-Identifier: Apache-2.0
"""Reconcile native peer observations with isolated, rebalanced archive trials."""

from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aigpu_ccl import rankbench as b, rankcheck as c, rankplan as p
from aigpu_ccl.rankbench import scoring
from aigpu_ccl.rankbench.input import encode
from aigpu_ccl.rankcheck import owners, trial
from bench_case import CORPUS, STUDY


class Paired(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        root = TemporaryDirectory()
        cls.addClassCleanup(root.cleanup)
        cls.output = Path(root.name) / "archive"
        stages = (b.Phase(2, 4, (12, 3), (1, 0), scoring=b.Scoring("host", verify=True)),)
        cls.study = replace(STUDY, phases=stages, block_rows=2,
                            limits=b.Limits(call_ms=120000, phase_ms=600000))
        cls.protocol = c.Protocol(warmups=1, pairs=1, first="proposed")
        policy = p.Policy(reorder=True, grain=1, slack_bps=0)
        cls.job = c.plan(cls.study, CORPUS, policy=policy, protocol=cls.protocol)
        cls.report = cls.job.execute(cls.output)
        cls.slot = cls.job.envelope.slots[-1]
        cls.path = cls.output / cls.slot.name
        cls.observation = (cls.output / (cls.slot.name + ".json")).read_text()
        cls.loaded = trial.verify(cls.job, cls.slot, cls.path, cls.observation)
        cls.actual = cls.job.advice.prediction if cls.slot.optimized else cls.job.advice.original

    def phase(self):
        return json.loads(self.observation)["phases"][0]

    def check(self, row):
        return scoring.validate(self.study, self.actual.phases[0], row["workers"], row)

    def test_match_and_offline(self):
        self.assertTrue(self.report.passed)
        self.assertNotEqual(self.job.advice.baseline, self.job.advice.proposed)
        with patch.dict(os.environ, clear=True):
            again = c.audit(self.output, CORPUS, expected=self.report.sha256)
        self.assertEqual(self.report.json(), again.json())
        data = self.report.as_dict()["scoring"]
        self.assertEqual(set(data), {"host"})
        self.assertEqual(data["host"]["installation"], self.phase()["scoring"]["installation"])
        for kind in ("train", "validate"):
            section = data["host"][kind]
            self.assertEqual(section["pairs"], 1)
            metrics = section["metrics"]
            for field in ("products", "considered", "filtered", "exclusions"):
                self.assertEqual(metrics[field]["tied"], 1)
                self.assertEqual(metrics[field]["baseline"]["count"], 1)
            self.assertEqual(metrics["launches"]["zero_baseline"], 1)
            self.assertIsNone(metrics["launches"]["ratio"])
            self.assertGreater(metrics["compared"]["baseline"]["minimum"]["numerator"], 0)

    def test_slot_aggregates(self):
        # Recompute train latency and transfer summaries directly
        # from the measured non-warmup per-owner samples.
        records = self.report.as_dict()["scoring"]["host"]["train"]["metrics"]
        for slot in self.job.envelope.slots:
            if slot.warmup:
                continue
            row = json.loads((self.output / (slot.name + ".json")).read_bytes())["phases"][0]
            local = [member["scans"]["train"] for member in row["workers"]]
            blocked = row["scoring"]["stages"]["train"]["exclusions"]
            stage = [member["profile"] for member in local]
            self.assertEqual(sum(item["counters"]["filtered"] for item in stage),
                             blocked + row["training"]["counts"]["targets"])
            for key in ("products", "selected", "sentinels", "pushes", "execution_ns"):
                value = sum(item["counters"][key] for item in stage)
                self.assertEqual(records[key][slot.side]["median"], {"numerator": value, "denominator": 1})
            for key in ("host_peak", "device_peak", "longest_ns"):
                self.assertEqual(records[key][slot.side]["p95"]["numerator"],
                                 max(item[key] for item in stage))
            self.assertEqual(records["arrays_peak"][slot.side]["maximum"]["numerator"],
                             max(item["arrays_peak"] for item in local))

    def test_missing_sections(self):
        installation = self.check(self.phase())
        self.assertEqual(installation.backend, "host")
        for name in ("scoring", "installation", "stages", "scans", "train", "before", "after"):
            row = self.phase()
            if name == "scoring":
                del row[name]
            elif name in ("installation", "stages"):
                del row["scoring"][name]
            elif name == "scans":
                del row["workers"][0][name]
            else:
                del row["workers"][0]["scans"][name]
            with self.subTest(field=name), self.assertRaises(ValueError):
                self.check(row)
        row = self.phase()
        with self.assertRaisesRegex(ValueError, "unexpected native"):
            scoring.validate(self.study, replace(self.actual.phases[0], scoring=None),
                             row["workers"], row)

    def test_corrupt_public_receipts(self):
        for name, new in (("installation", {}), ("compared", 0), ("exclusions", -1),
                          ("backend", "simx"), ("verified", 1), ("samples", 5),
                          ("launches", True), ("products", -1)):
            data = json.loads(self.observation)
            report = data["phases"][0]["scoring"]
            stage = report["stages"]["before"]
            part = next(item for item in (report, stage, stage["profile"], stage["profile"]["counters"])
                        if name in item)
            part[name] = new
            with self.subTest(field=name), self.assertRaisesRegex(ValueError, "scoring"):
                trial.verify(self.job, self.slot, self.path, encode(data))

    def test_local_profile_and_domain(self):
        for name, value in (("samples", 0), ("active", 0), ("verified", 1), ("backend", "simx"),
                            ("arrays_peak", 0), ("host_peak", 0), ("device_peak", 10),
                            ("adapted", 1), ("attempts", 0), ("tile_peak", 10), ("tile_peak", None)):
            row = self.phase()
            owner = row["workers"][0]["scans"]["train"]
            part = owner if name in owner else owner["profile"]
            part[name] = value
            with self.subTest(field=name), self.assertRaisesRegex(ValueError, "scoring"):
                self.check(row)

    def test_common_counter_damage(self):
        # Alter both the local value and its peer aggregate. Internal
        # consistency alone would no longer detect these changes.
        for key in ("pushes", "launches", "issued_threads", "products", "norm_products",
                    "filtered", "considered", "selected", "sentinels", "upload_bytes",
                    "download_bytes", "replacements"):
            row = self.phase()
            work = row["workers"][0]["scans"]["after"]["profile"]
            shared = row["scoring"]["stages"]["after"]["profile"]
            for record in (work, shared):
                record["counters"][key] += 1 << 20
            with self.subTest(field=key), self.assertRaisesRegex(ValueError, "scoring"):
                self.check(row)
        row = self.phase()
        row["workers"][0]["scans"]["before"]["profile"]["counters"]["launches"] = False
        with self.assertRaisesRegex(ValueError, "unsigned counters"):
            self.check(row)

    def test_group_filtering(self):
        row = self.phase()
        stage = row["scoring"]["stages"]["train"]
        stage["exclusions"] -= 1
        with self.assertRaisesRegex(ValueError, "global filtering"):
            self.check(row)
        row = self.phase()
        row["workers"][0]["activity"]["candidates_sent"] += 1
        with self.assertRaisesRegex(ValueError, "reply slots"):
            self.check(row)

    def test_scan_duration_is_nested(self):
        row = self.phase()
        record = row["workers"][0]["scans"]["before"]["profile"]
        amount = row["workers"][0]["operations"]["before_evaluate"]["wall"]["total_ns"] + 1
        record["longest_ns"] = amount
        record["counters"]["execution_ns"] = amount
        with self.assertRaisesRegex(ValueError, "nested scan duration"):
            self.check(row)

    def test_group_deployment(self):
        rows = [self.phase(), self.phase()]
        rows[-1]["scoring"]["installation"]["library_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "deployment changed"):
            scoring.summarize(rows)
        original = self.loaded
        alternate = replace(original, phases=deepcopy(original.phases))
        changed = alternate.phases[0]["scoring"]
        changed["installation"]["library_sha256"] = "c" * 64
        with self.assertRaisesRegex(ValueError, "deployment changed"):
            owners.Comparison().add(original, alternate)
        changed["installation"] = original.phases[0]["scoring"]["installation"]
        changed["stages"]["after"]["profile"]["counters"]["products"] += 1
        with self.assertRaisesRegex(ValueError, "eligible"):
            owners.Comparison().add(original, alternate)

    def test_changed_summary(self):
        data = json.loads(self.observation)
        data["summary"]["scoring"]["host"]["compared"] += 1
        with self.assertRaisesRegex(ValueError, "summary totals"):
            trial.verify(self.job, self.slot, self.path, encode(data))
