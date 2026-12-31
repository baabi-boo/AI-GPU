# SPDX-License-Identifier: Apache-2.0
"""Actual independent worker pairs, warmups and cross-topology restart."""

from dataclasses import replace
from fractions import Fraction
import json
import os

from aigpu_ccl import checkpoint as cp, rankbench as b, rankcheck as c

from paired_case import POLICY, SESSIONS, SMALL, STUDY, Work


class Live(Work):
    def test_placed(self):
        protocol = c.Protocol(partitions=4, first="proposed", epoch=80)
        job = c.plan(STUDY, SESSIONS, policy=POLICY, protocol=protocol)
        self.assertTrue(job.advice.phases[0].changed)
        report = job.execute(self.output)
        self.assertIs(type(report), c.Report)
        replayed = c.audit(self.output, self.sessions, expected=report.sha256)
        self.assertEqual(report.json(), replayed.json())
        recorded = report.as_dict()
        self.assertEqual((self.output / "summary.json").read_text(), report.json())
        budget = sum(item.stat().st_size for item in self.output.glob("*.json"))
        self.assertEqual(budget, recorded["receipt_bytes"] + len(report.json()))
        pair, = recorded["pairs"]
        self.assertTrue(pair["checkpoints_equal"])
        self.assertTrue(all(row["quality"] and row["state"] and row["answers"]
                            for row in pair["phases"]))
        self.assertEqual(report.passed, all(row["steps"] for row in pair["phases"]))
        self.assertTrue(report.passed)
        self.assertEqual(pair["first"], "proposed")
        self.assertNotEqual(pair["baseline"]["vault_id"], pair["proposed"]["vault_id"])
        self.assertEqual([item["updates"] for item in pair["phases"]], [2, 3, 3])
        evidence = json.loads((self.output / "000-comparison.json").read_text())
        self.assertEqual(pair["comparison_reads"], sum(cp["io"] for cp in evidence["checkpoints"]))
        self.assertGreater(pair["comparison_reads"], recorded["checkpoint_bytes"])
        self.assertEqual(len(evidence["checkpoints"]), 2)
        self.assertTrue(all(len(item["reads"]) == 4 for item in evidence["checkpoints"]))
        self.assertLessEqual(pair["comparison_arrays"], protocol.arrays)
        self.assertEqual(pair["changed_elements"], 0)
        self.assertEqual(recorded["checkpoint_bytes"],
                         sum(pair[side]["checkpoint_bytes"] for side in ("baseline", "proposed")))
        self.assertLessEqual(recorded["checkpoint_bytes"], job.envelope.checkpoint_bytes)
        pids = set()
        for key in ("baseline", "proposed"):
            result = json.loads((self.output / f"000-{key}.json").read_text())
            slots = [stage["epoch"] for stage in result["phases"]]
            self.assertEqual(slots, [80, 81, 82] if key == "proposed" else [83, 84, 85])
            metrics = pair[key]["metrics"]
            for name in ("wire_bytes", "elapsed_ns", "job_sum_ns", "checkpoint_reads", "calls"):
                self.assertEqual(metrics[name], {"numerator": result["summary"][name], "denominator": 1})
            native = 0
            for phase, detail in zip(result["phases"], evidence["owners"][key], strict=True):
                self.assertEqual(detail["wire_bytes"], phase["wire_bytes"])
                self.assertTrue(all(owner["slack"] >= 0 for owner in detail["owners"]))
                pids.update(worker["pid"] for worker in phase["workers"])
                native += sum(item["native_sum_ns"] for item in phase["operations"].values())
            self.assertEqual(metrics["native_sum_ns"]["numerator"], native)
        self.assertNotIn(os.getpid(), pids)
        self.assertGreaterEqual(len(pids), 3)
        self.assertEqual(set(recorded["statistics"]["first"]), {"proposed"})

    def test_warmups(self):
        protocol = c.Protocol(warmups=1, pairs=2)
        report = c.run(SMALL, SESSIONS, self.output, protocol=protocol)
        self.assertTrue(report.passed)
        rows = report.as_dict()["pairs"]
        self.assertEqual([entry["first"] for entry in rows], ["baseline", "proposed", "baseline"])
        self.assertTrue(all(entry["trajectory_equal"] for entry in rows))
        self.assertEqual([entry["warmup"] for entry in rows], [True, False, False])
        self.assertEqual(len({row[key]["vault_id"] for row in rows for key in ("baseline", "proposed")}), 6)
        summary = report.as_dict()["statistics"]
        self.assertEqual(summary["all"]["pairs"], 2)
        self.assertEqual(summary["all"]["metrics"]["wire_bytes"]["zero_baseline"], 2)
        self.assertIsNone(summary["all"]["metrics"]["wire_bytes"]["ratio"])
        times = []
        for entry in rows[1:]:
            first = summary["first"][entry["first"]]
            self.assertEqual(first["pairs"], 1)
            values = [entry[side]["metrics"]["elapsed_ns"]["numerator"]
                      for side in ("baseline", "proposed")]
            times.append(values[1] - values[0])
            measured = first["metrics"]["elapsed_ns"]["difference"]
            self.assertEqual(measured["median"]["numerator"], times[-1])
        overall = summary["all"]["metrics"]["elapsed_ns"]["difference"]["median"]
        self.assertEqual(Fraction(**overall), Fraction(sum(times), 2))
        self.assertEqual(c.audit(self.output, SESSIONS), report)

    def test_restart_from_retained_entry(self):
        # The second source publication must not enter either arm.
        seed = replace(SMALL, phases=(b.Phase(1, 2), b.Phase(1, 1)))
        result = b.run(seed, SESSIONS, self.root / "prior")
        boundary = b.Boundary(**result.as_dict()["phases"][0]["after"]["boundary"])
        vault = cp.Vault(self.root / "prior")
        origin = vault.snapshot(1, generation=2)
        cursor = c.Restart(origin, 2, boundary)
        study = replace(SMALL, phases=(b.Phase(2, 0), b.Phase(2, 1, (0, 31))))
        job = c.plan(study, SESSIONS, start=cursor)
        self.assertEqual(c.Origin.from_record(job.origin.as_dict()), job.origin)
        for invalid in (None, replace(cursor, boundary=None)):
            with self.assertRaises(cp.Conflict):
                job.execute(self.output, start=invalid)
        with self.assertRaises(ValueError):
            job.execute(vault.path / "archive", start=cursor)
        self.assertFalse(self.output.exists())
        report = job.execute(self.output, start=cursor)
        pair = report.as_dict()["pairs"][0]
        self.assertTrue(pair["checkpoints_equal"])
        self.assertEqual(pair["baseline"]["revision"], 2)
        for side in ("baseline", "proposed"):
            run = json.loads((self.output / f"000-{side}.json").read_text())
            previous = run["phases"][0]["before"]["boundary"]
            self.assertEqual(b.Boundary(**previous), boundary)
            target = cp.Vault(self.output / f"000-{side}")
            self.assertEqual(target.catalog().lookup(1), origin.entry)
            self.assertEqual(target.catalog().lookup(2).label, vault.catalog().lookup(2).label)
            self.assertNotEqual(target.catalog().lookup(2).nonce, vault.catalog().lookup(2).nonce)
            self.assertTrue(vault.snapshot().compare(target.snapshot()).equal)
        self.assertEqual(vault.catalog().generation, 2)
        vault.compact(generation=2)
        with self.assertRaises(cp.Conflict):
            origin.inspect()
        with self.assertRaises(cp.Conflict):
            job.execute(self.root / "stale", start=cursor)
        self.assertEqual(c.audit(self.output, SESSIONS), report)

    def test_read_only(self):
        prior = self.root / "source"
        result = b.run(SMALL, SESSIONS, prior)
        vault = cp.Vault(prior)
        policy = cp.Retention(10, 1 << 25)
        vault.resize(policy, generation=1)
        start = c.Restart(vault.snapshot(), 1, result.boundary)
        check = replace(STUDY, phases=(b.Phase(1, 0),))
        with self.assertRaises(cp.Conflict):
            c.plan(check, SESSIONS, start=replace(start, updates=2))
        self.assertEqual(start.point.generation, 2)
        job = c.plan(check, SESSIONS, start=start, protocol=c.Protocol(updates=0))
        self.assertEqual(job.envelope.checkpoint_bytes, 2 * vault.catalog().bytes)
        self.assertEqual(job.envelope.groups, 2)
        report = job.execute(self.output, start=start)
        self.assertTrue(report.passed)
        observed = report.as_dict()["pairs"][0]
        self.assertEqual(observed["baseline"]["generation"], 1)
        self.assertEqual(observed["baseline"]["metrics"]["checkpoint_published"]["numerator"], 0)
        self.assertEqual(observed["proposed"]["metrics"]["train_max_sum_ns"]["numerator"], 0)
        prior.rename(self.root / "moved")
        self.assertEqual(c.audit(self.output, SESSIONS), report)
