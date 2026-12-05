#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ci/project/b2_program_tracker.py."""

from contextlib import redirect_stdout
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = str(Path(__file__).resolve().parent)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import b2_program_tracker as tracker


class TestB2ProgramTracker(unittest.TestCase):
    def test_committed_ledger_valid(self):
        ledger = json.loads(tracker.LEDGER_PATH.read_text(encoding="utf-8"))
        self.assertEqual(tracker.validate_ledger(ledger), [])
        total_planned = sum(w["target_prod_loc"] for w in ledger["waves"])
        self.assertGreaterEqual(total_planned, 500000)

    def test_ledger_rejects_foundry_signoff_or_silicon_claim(self):
        ledger = json.loads(tracker.LEDGER_PATH.read_text(encoding="utf-8"))
        bad = copy.deepcopy(ledger)
        bad["evidence_boundary"]["foundry_signoff"] = True
        bad["evidence_boundary"]["allowed_levels"].append("silicon_measured")
        errs = tracker.validate_ledger(bad)
        self.assertTrue(any("foundry_signoff" in e for e in errs))
        self.assertTrue(any("silicon_measured" in e for e in errs))

    def test_classify_path_separates_production_tests_and_docs(self):
        self.assertEqual(tracker.classify_path("hw/rtl/tcu/v2/VX_tcu_v2.sv"), "rtl_silicon")
        self.assertEqual(tracker.classify_path("sim/simx/b2/tmem.cpp"), "simx")
        self.assertEqual(tracker.classify_path("compiler/aigpu_cc/ir/ssa.cpp"), "compiler")
        self.assertEqual(tracker.classify_path("python/aigpu_triton/jit.py"), "compiler")
        self.assertEqual(tracker.classify_path("sw/libs/aigpu_blas/gemm_fp4.cpp"), "kernels")
        self.assertEqual(tracker.classify_path("sw/driver/aigpu_drm/drm_drv.c"), "driver_runtime")
        self.assertEqual(tracker.classify_path("sw/ccl/allreduce.cpp"), "driver_runtime")
        self.assertEqual(tracker.classify_path("python/aigpu_serve/engine.py"), "frameworks_tools")
        self.assertEqual(tracker.classify_path("hw/dv/tcu_v2/tb_tcu.cpp"), "verification_test")
        self.assertEqual(tracker.classify_path("tests/libs/aigpu_blas/test_gemm.cpp"), "verification_test")
        self.assertEqual(tracker.classify_path("ci/project/test_b2_program_tracker.py"), "verification_test")
        self.assertEqual(tracker.classify_path("docs/project/b2-commercial-master-plan.md"), "excluded")
        self.assertEqual(tracker.classify_path("third_party/foo/bar.cpp"), "excluded")

    def test_substantive_line_filters_comments_and_blanks(self):
        self.assertFalse(tracker.is_substantive_line("   ", ".cpp"))
        self.assertFalse(tracker.is_substantive_line("  // comment", ".sv"))
        self.assertFalse(tracker.is_substantive_line("  # py comment", ".py"))
        self.assertTrue(tracker.is_substantive_line("  assign y = a + b;", ".sv"))
        self.assertTrue(tracker.is_substantive_line("  return x * 2", ".py"))

    def test_anti_bloat_flags_repetitive_padding(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_file = Path(tmp) / "padded.py"
            bad_file.write_text("x = x + 1\n" * 300, encoding="utf-8")
            warnings = tracker.check_file_anti_bloat(bad_file)
            self.assertTrue(warnings)

            good_file = Path(tmp) / "real.py"
            good_file.write_text(
                "\n".join(f"def fn_{i}(a, b): return a * {i} + b" for i in range(300)) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(tracker.check_file_anti_bloat(good_file), [])


class TestTrackerGitHistory(unittest.TestCase):
    """Exercise real Git objects, independent of the depth of the project checkout."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "source"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Tracker fixture")
        self.git("config", "user.email", "tracker@example.test")
        self.git("config", "commit.gpgSign", "false")
        self.git("config", "gc.auto", "0")
        self.rel = "hw/rtl/example.sv"
        source = self.repo / self.rel
        source.parent.mkdir(parents=True)
        source.write_text("module example;\nendmodule\n", encoding="utf-8")
        self.git("add", self.rel)
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        source.write_text("module example;\nwire ready;\nendmodule\n", encoding="utf-8")
        self.git("commit", "-qam", "tip")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.repo, text=True, capture_output=True, check=True
        ).stdout.strip()

    def measure(self, base, *flags, repo=None):
        ledger = json.loads(tracker.LEDGER_PATH.read_text(encoding="utf-8"))
        ledger["base_commit"] = base
        path = self.root / "ledger.json"
        path.write_text(json.dumps(ledger), encoding="utf-8")
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            rc = tracker.main(["--repo-root", str(repo or self.repo), "--ledger", str(path),
                               "--json", *flags])
        return rc, json.loads(stdout.getvalue())

    def assert_unavailable(self, result, cause):
        rc, report = result
        self.assertEqual(rc, 1)
        self.assertFalse(report["ok"])
        self.assertIsNone(report["metrics"])
        self.assertTrue(any(cause in error for error in report["errors"]), report)

    def test_real_diff_empty_diff_and_500k_gate(self):
        for base, expected in ((self.base, 1), ("HEAD", 0)):
            with self.subTest(base=base):
                rc, report = self.measure(base, "--verify")
                self.assertEqual(rc, 0, report)
                self.assertTrue(report["ok"])
                self.assertEqual(report["metrics"]["changed_files_count"], expected)
                self.assertEqual(report["metrics"]["production_loc_by_bucket"]["rtl_silicon"], expected)
                self.assertEqual(report["metrics"]["net_production_loc"], expected)
        rc, report = self.measure(self.base, "--require-500k")
        self.assertEqual(rc, 1)
        self.assertEqual(report["metrics"]["target_min_production_loc"], 500000)
        self.assertTrue(any("target_min_production_loc" in err for err in report["errors"]))

    def test_unrepresentable_base_is_reported_as_unavailable(self):
        self.assert_unavailable(self.measure("bad\0ref", "--verify"), "Cannot verify ADR-007 base")

    def test_shallow_clone_missing_base_is_not_zero(self):
        shallow = self.root / "shallow"
        # Local transport only; no remote service or existing project history needed.
        self.git("clone", "-q", "--no-local", "--depth=1", str(self.repo), str(shallow))
        for flags in ((), ("--verify",), ("--require-500k",)):
            with self.subTest(flags=flags):
                self.assert_unavailable(self.measure(self.base, *flags, repo=shallow), self.base)
        # A shallow clone is not intrinsically invalid if the comparison is provable.
        rc, report = self.measure("HEAD", "--verify", repo=shallow)
        self.assertEqual(rc, 0, report)
        self.assertEqual(report["metrics"]["net_production_loc"], 0)

    def test_existing_unrelated_commit_is_not_a_baseline(self):
        # Same tree as HEAD, different root. A bare diff would appear to be zero.
        orphan = self.git("commit-tree", "HEAD^{tree}", "-m", "independent")
        self.assert_unavailable(self.measure(orphan, "--verify"), "ancestor of HEAD")

    def test_git_diff_errors_never_produce_partial_or_zero_metrics(self):
        # Hide first a tree (name-only diff fails), then a blob (path diff fails).
        for rev, stage in ((self.base + "^{tree}", "--name-only"), ("HEAD:" + self.rel, "-U0")):
            with self.subTest(stage=stage):
                oid = self.git("rev-parse", rev)
                obj = self.repo / ".git" / "objects" / oid[:2] / oid[2:]
                hidden = self.root / oid
                obj.rename(hidden)
                try:
                    self.assert_unavailable(self.measure(self.base, "--verify"), stage)
                finally:
                    hidden.rename(obj)


if __name__ == "__main__":
    unittest.main()
