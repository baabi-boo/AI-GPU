# SPDX-License-Identifier: Apache-2.0
"""Exercise explicitly selected engines over a real rankbench command line."""

from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from aigpu_ccl import checkpoint, owner, rankbench as b, rankcheck, ranker, rankplan, sparse
from bench_case import Directory
from test_jobs import observe


SESSIONS = ((1, 3, 2, 3), (2, 3, 7, 1))
CORPUS = ranker.Sessions.from_sequences(SESSIONS, 8)


def experiment(policy):
    return b.Study(
        b.Model(8, 4, dtype="float16", padding=0),
        (b.Phase(1, 1, scoring=b.Scoring("host")),
         b.Phase(2, 1, permutation=(1, 0), scoring=policy),
         b.Phase(3, 0, (1, 7, 0))),
        ranker.Options(context=ranker.Context(2), batch_size=2, negatives=2, seed=1),
        sparse.Policy(sparse.AdamW(), rate=.05),
        block_rows=4, capacity=2, cutoffs=(1, 2),
        limits=b.Limits(call_ms=420000, phase_ms=1200000))


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Workers(Directory):
    def command(self, study):
        config = self.base / "config.json"
        data = self.base / "user sessions"
        config.write_text(b.serialize(study))
        data.write_text("\n".join(" ".join(map(str, row)) for row in SESSIONS))
        result = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-X", "faulthandler", "-m",
             "aigpu_ccl.rankbench", "run", config, data, self.path],
            check=False, text=True, capture_output=True, timeout=1800)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.strip().splitlines()), 1)
        return json.loads(result.stdout)

    def check_transition(self, policy):
        study = experiment(policy)
        report = self.command(study)
        self.assertEqual(b.parse(json.dumps(report["study"])), study)
        first, second, probe = report["phases"]
        self.assertEqual(first["scoring"]["installation"]["backend"], "host")
        self.assertEqual(second["scoring"]["installation"]["backend"], policy.backend)
        self.assertNotIn("scoring", probe)
        for member in probe["workers"]:
            self.assertNotIn("scans", member)
        self.assertEqual(first["after"], second["before"])
        self.assertEqual(second["after"], probe["before"])
        self.assertEqual(probe["revision"], 2)
        vault = checkpoint.Vault(self.path)
        self.assertEqual(vault.catalog().latest, 2)
        receipt = report["cursor"]
        recorded = b.Result(receipt["updates"], receipt["revision"], receipt["generation"],
                            b.Boundary(**receipt["boundary"]), json.dumps(report))
        # An unscored one-rank restore recomputes independent logical
        # observations of every state slot and prediction bit.
        boundary = observe(study, CORPUS, vault, recorded)
        self.assertEqual(asdict(boundary), receipt["boundary"])
        checks = second["scoring"]["stages"]
        for row in checks.values():
            counts = row["profile"]["counters"]
            self.assertEqual(counts["filtered"], row["exclusions"] + 2)
            self.assertEqual(row["compared"], 8)
            self.assertEqual(counts["products"], counts["considered"] * 4)
        return report

    def test_host(self):
        result = self.check_transition(b.Scoring("host", verify=True))
        data = result["summary"]["scoring"]["host"]
        self.assertEqual((data["phases"], data["samples"], data["active"]), (2, 9, 9))
        self.assertEqual(data["compared"], 24)
        self.assertEqual(data["counters"]["launches"], 0)
        self.assertEqual(data["installation"]["library_sha256"],
                         sha256(os.environ["AIGPU_OWNER_LIBRARY"]))

    @unittest.skipUnless(os.environ.get("AIGPU_TEST_OWNER_SIMX") == "1", "select RV64 owner kernel")
    def test_simx(self):
        # Every batch has two queries, four rows, two candidates and
        # two to six exclusions. 245 bytes require two launches.
        policy = b.Scoring("simx", verify=True, fit=True, block_threads=3,
                           limits=owner.Limits(device_bytes=245))
        result = self.check_transition(policy)
        data = result["summary"]["scoring"]["simx"]
        self.assertEqual(data["installation"]["image_sha256"], sha256(os.environ["AIGPU_OWNER_IMAGE"]))
        self.assertEqual(data["installation"]["library_sha256"], sha256(os.environ["AIGPU_OWNER_SIMX"]))
        self.assertEqual(data["samples"], 6)
        self.assertEqual(data["compared"], 24)
        self.assertLessEqual(data["device_peak"], 245)
        counters = data["counters"]
        self.assertEqual(counters["launches"], 12)
        self.assertEqual(counters["issued_threads"], 36)
        self.assertEqual(counters["download_bytes"], 6 * (80 + 64))
        records = result["phases"][1]
        excluded = sum(row["exclusions"] for row in records["scoring"]["stages"].values())
        self.assertEqual(counters["upload_bytes"], 6 * (32 + 80 + 64) + 8 * excluded)
        for member in records["workers"]:
            for record in member["scans"].values():
                self.assertEqual(record["adapted"], 1)
                self.assertIn(record["tile_peak"], (2, 3))
                self.assertGreater(record["attempts"], 1)
        print("Rankbench dual SimX owners", json.dumps(data, sort_keys=True), flush=True)

    @unittest.skipUnless(os.environ.get("AIGPU_TEST_OWNER_SIMX") == "1", "select RV64 owner kernel")
    def test_paired_simx(self):
        policy = b.Scoring("simx", block_threads=4)
        stage = b.Phase(2, 1, lengths=(7, 1), scoring=policy)
        study = replace(experiment(policy), phases=(stage,))
        job = rankcheck.plan(study, CORPUS, policy=rankplan.Policy(grain=1, slack_bps=0))
        self.assertNotEqual(job.advice.baseline, job.advice.proposed)
        report = job.execute(self.path)
        self.assertTrue(report.passed)
        checked = rankcheck.audit(self.path, CORPUS, expected=report.sha256)
        self.assertEqual(checked.json(), report.json())
        result = report.as_dict()["scoring"]["simx"]
        total = 0
        for operation in ("train", "validate"):
            metrics = result[operation]["metrics"]
            self.assertEqual(metrics["products"]["tied"], 1)
            for name, program in (("baseline", job.advice.original), ("proposed", job.advice.prediction)):
                plan = program.phases[0].scoring
                series = plan.training if operation == "train" else plan.validation
                repeat = 1 if operation == "train" else 2
                launches = sum(entry.launches.low for entry in series) * repeat
                self.assertGreater(launches, 0)
                self.assertEqual(metrics["launches"][name]["median"], {"numerator": launches, "denominator": 1})
                self.assertEqual(metrics["issued_threads"][name]["minimum"]["numerator"], 4 * launches)
                self.assertEqual(metrics["compared"][name]["maximum"]["numerator"], 0)
                total += launches
        print("Paired SimX owner launches", total, "fresh archive audit passed", flush=True)
