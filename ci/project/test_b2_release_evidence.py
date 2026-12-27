# SPDX-License-Identifier: Apache-2.0
"""Synthetic file-integrity fixtures. These never supply an actual wave approval."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import b2_release_evidence as release  # noqa: E402
import b2_wave_gates as legacy  # noqa: E402


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(record):
    return json.dumps(record, sort_keys=True, allow_nan=False).encode()


class CommandLineTests(unittest.TestCase):
    def test_repeated_options_cannot_override_external_expectations(self):
        flags = {"--directory": "/fixture", "--revision": "a"*40, "--plan-sha256": "1"*64,
                 "--summary-sha256": "2"*64, "--review-sha256": "3"*64}
        command = [sys.executable, "-I", "-S", "-B", str(HERE / "b2_release_evidence.py")]
        for flag, value in flags.items():
            command.extend([flag, value])
        for flag, value in flags.items():
            other = "/other" if flag == "--directory" else "b" * len(value)
            for repeat in (value, other):
                with self.subTest(flag=flag, repeat=repeat):
                    proc = subprocess.run([*command, f"{flag}={repeat}"], capture_output=True, timeout=15)
                    self.assertEqual(proc.returncode, 2)
                    self.assertIn(flag.encode(), proc.stderr)
                    self.assertIn(b"exactly once", proc.stderr)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.source = root / "source"
        self.bundle = root / "external"
        self.source.mkdir()
        self.bundle.mkdir()
        self.git("init", "-q")
        self.git("commit", "-qm", "test base", "--allow-empty")
        ledger = json.loads(legacy.DEFAULT_LEDGER_PATH.read_bytes())
        ledger["base_commit"] = self.git("rev-parse", "HEAD")
        file = self.source / "docs/project/b2_program_ledger.json"
        file.parent.mkdir(parents=True)
        file.write_bytes(encoded(ledger))
        self.ledger = ledger
        self.git("add", "--", "docs")
        self.git("commit", "-qm", "test candidate")
        self.commit = self.git("rev-parse", "HEAD")
        self.common = dict(schema_version=1, wave_id="W16", source_commit=self.commit,
                           source_tree=self.git("rev-parse", "HEAD^{tree}"), ledger_sha256=digest(file.read_bytes()))
        self.gates = ("rtlsim_unit_pass", "verilator_lint_clean", "sva_zero_failures", "yosys_synth_clean")
        self.plan = dict(self.common, implementers=["example-author"],
                         populations={k: {"fixture-a": 4, "fixture-b": 1} for k in self.gates})
        self.summary = legacy.build_wave_evidence(
            "W16", status="complete", evidence_level="rtl_verified", reviewer="example-reviewer",
            source_commit=self.commit, ledger=ledger,
            gates={k: {"outcome": "pass"} for k in (*self.gates, "pro_rtl_review")})
        self.summary.update(self.common)
        self.summary["plan_sha256"] = self.put("plan.json", self.plan)
        self.records = {}
        for gate in self.gates:
            log = self.put(gate+".log", (gate+" fixture log\n").encode())
            row = dict(self.common, gate=gate, plan_sha256=self.summary["plan_sha256"],
                       argv=["/fixture/check", gate], cwd="/fixture", configuration="fixture-only",
                       tool_sha256=digest(b"fixture tool"), log_sha256=log, exit_code=0,
                       elapsed_ns=100, failures=0, skipped=0, counts=self.plan["populations"][gate].copy())
            self.records[gate] = row
        self.approval = dict(self.common, gate="pro_rtl_review", tier="pro", independent=True,
                             decision="approved", reviewer=self.summary["reviewer"], unresolved_findings=0,
                             report_sha256=self.put("review.md", b"Artificial review fixture for an isolated unit test."))
        self.pins = self.seal()

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                                       cwd=self.source, text=True).strip()

    def put(self, name, data):
        raw = data if isinstance(data, bytes) else encoded(data)
        (self.bundle / name).write_bytes(raw)
        return digest(raw)

    def seal(self, update_review=True):
        for gate, record in self.records.items():
            if gate in self.summary["gates"]:
                self.summary["gates"][gate]["record_sha256"] = self.put(gate+".json", record)
        manifest = self.put("summary.json", self.summary)
        if update_review:
            self.approval["summary_sha256"] = manifest
        return dict(revision=self.commit, plan_sha256=digest(encoded(self.plan)),
                    summary_sha256=manifest, review_sha256=self.put("review.json", self.approval))

    def check(self, **pins):
        return release.verify(self.source, self.bundle, **(self.pins | pins))

    def test_legacy_schema_does_not_supply_release_integrity(self):
        legacy_only = legacy.build_wave_evidence(
            "W16", status="complete", evidence_level="rtl_verified", ledger=self.ledger,
            gates={name: {"outcome": "pass"} for name in self.summary["gates"]})
        self.assertFalse(legacy.validate_wave_evidence(legacy_only, self.ledger))
        pin = self.put("summary.json", legacy_only)
        with self.assertRaises(ValueError):
            self.check(summary_sha256=pin)

    def test_complete_fixture_read_only(self):
        original = {f.name: f.read_bytes() for f in self.bundle.iterdir()}
        result = self.check()
        self.assertTrue(result["ok"])
        self.assertFalse(result["publication_authorized"])
        self.assertFalse(result["tests_executed"])
        self.assertEqual(result["ledger_status"], "in_progress")
        self.assertEqual(original, {f.name: f.read_bytes() for f in self.bundle.iterdir()})
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_external_identity_and_history(self):
        for key, value in (("revision", "HEAD"), ("revision", self.commit[:12]), ("revision", "b"*40),
                           ("summary_sha256", "1"*64), ("review_sha256", "2"*64), ("plan_sha256", "3"*64)):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                self.check(**{key: value})
        (self.source / "extra").write_text("not reviewed")
        with self.assertRaisesRegex(ValueError, "clean"):
            self.check()

    def test_hidden_index_edits_are_not_a_clean_candidate(self):
        name = "docs/project/b2_program_ledger.json"
        self.git("update-index", "--assume-unchanged", name)
        (self.source / name).write_bytes(b"{}\n")
        self.assertEqual(self.git("status", "--porcelain"), "")
        with self.assertRaisesRegex(ValueError, "index"):
            self.check()

    def test_committed_ledger_must_permit_the_evidence_level(self):
        path = self.source / "docs/project/b2_program_ledger.json"
        original = path.read_bytes()
        for key, value in (("allowed_levels", ["simulated"]), ("allowed_levels", "rtl_verified"),
                           ("forbidden_levels", ["rtl_verified"]), ("forbidden_levels", [True])):
            ledger = json.loads(original)
            ledger["evidence_boundary"][key] = value
            path.write_bytes(encoded(ledger))
            self.git("commit", "-qam", "synthetic evidence level policy")
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "level"):
                release.candidate(self.source, self.git("rev-parse", "HEAD"))

    def test_missing_program_ledger_is_not_optional(self):
        path = self.source / "docs/project/b2_program_ledger.json"
        path.unlink()
        self.git("commit", "-qam", "deliberately missing synthetic ledger")
        with self.assertRaisesRegex(ValueError, "ledger"):
            release.candidate(self.source, self.git("rev-parse", "HEAD"))

    def test_bad_summary_fields_fail_even_under_new_pins(self):
        for key, value in (("reviewer", "PENDING-review"), ("reviewer", "REPLACE_WITH_REVIEWER"),
                           ("reviewer", "not_reviewed"), ("generated_utc", False), ("notes", ["untrusted"]),
                           ("loc_metrics", {"silicon_measured": True}), ("source_commit", self.commit[:12]),
                           ("foundry_signoff", True), ("preserved_blockers", {}), ("status", "in_progress")):
            old = self.summary[key]
            self.summary[key] = value
            if key == "reviewer":
                self.approval[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.check(**self.seal())
            self.summary[key] = old
            self.approval["reviewer"] = self.summary["reviewer"]

    def test_plan_cannot_omit_required_measurements(self):
        gate = self.gates[2]
        for bad in ({}, {"lost": 0}, {"missing": False}):
            self.plan["populations"][gate] = bad
            self.summary["plan_sha256"] = self.put("plan.json", self.plan)
            self.records[gate]["counts"] = bad
            for record in self.records.values():
                record["plan_sha256"] = self.summary["plan_sha256"]
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.check(**self.seal())

    def test_inert_log_cannot_be_empty_even_with_its_exact_digest(self):
        gate = self.gates[0]
        for content in (b"", b"\0", b" \t\r\n", b"\xff\xfe", b"\x01\x02", "\u00a0\n".encode(),
                        b"a" * 65536 + b"\xe2\x82"):
            self.records[gate]["log_sha256"] = self.put(gate+".log", content)
            with self.subTest(prefix=content[:8], size=len(content)), self.assertRaisesRegex(ValueError, "log"):
                self.check(**self.seal())

    def test_malformed_invocation_or_missing_review_text(self):
        row = self.records[self.gates[0]]
        for key, bad in (("configuration", "\0"), ("cwd", "/bad\ud800"), ("argv", ["test", "\ud800"]),
                         ("argv", ["", "ok"]), ("argv", ["test", "--arg\0"])):
            old = row[key]
            row[key] = bad
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                self.check(**self.seal())
            row[key] = old
        for raw in (b"\0", b" \n", b"pending\n", b"\x01\x02", b"Review pending.\n", b"not_reviewed",
                    b"REPLACE_WITH_REVIEW\n"):
            self.approval["report_sha256"] = self.put("review.md", raw)
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.check(**self.seal())

    def test_ordinary_argv_and_case_names_round_trip(self):
        gate = self.gates[0]
        counts = {"tests/unit.py::name[0]": 8}
        self.summary["reviewer"] = self.approval["reviewer"] = "fixture_auditor_1"
        self.approval["report_sha256"] = self.put("review.md", b"Fixture reviewed. Publication is pending.")
        log = b"a" * 65535 + "\u2713\n".encode()
        self.records[gate]["log_sha256"] = self.put(gate+".log", log)
        self.plan["populations"][gate] = counts
        self.records[gate].update(argv=["/path with spaces/check", "--argument", ""], counts=counts)
        self.summary["plan_sha256"] = self.put("plan.json", self.plan)
        for record in self.records.values():
            record["plan_sha256"] = self.summary["plan_sha256"]
        self.assertTrue(self.check(**self.seal())["ok"])

    def test_refuse_resealed_unbound_review(self):
        self.records[self.gates[0]]["elapsed_ns"] += 1
        with self.assertRaisesRegex(ValueError, "reviewed summary"):
            self.check(**self.seal(update_review=False))

    def test_refuse_missing_gate_and_missing_observations(self):
        for gate in [*self.gates, "pro_rtl_review"]:
            row = self.summary["gates"].pop(gate)
            with self.subTest(gate=gate), self.assertRaises(ValueError):
                self.check(**self.seal())
            self.summary["gates"][gate] = row
        gate = self.gates[1]
        for key, bad in (("counts", {}), ("counts", {"fixture-a": 4}), ("counts", {"fixture-a": 4, "fixture-b": True}),
                         ("counts", {"fixture-a": 3, "fixture-b": 1}), ("skipped", 1), ("failures", 1),
                         ("argv", []), ("exit_code", False), ("exit_code", 1), ("elapsed_ns", 0),
                         ("source_commit", "HEAD"), ("source_tree", "0"*40), ("gate", self.gates[2]),
                         ("ledger_sha256", "0"*64), ("schema_version", True)):
            old = self.records[gate][key]
            self.records[gate][key] = bad
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                self.check(**self.seal())
            self.records[gate][key] = old

    def test_refuse_pending_unqualified_and_self_review(self):
        for key, bad in (("reviewer", "pending"), ("reviewer", "example-author"), ("independent", False),
                         ("decision", "pending"), ("tier", "unknown"), ("unresolved_findings", 1),
                         ("unresolved_findings", False), ("source_commit", self.ledger["base_commit"])):
            old = self.approval[key]
            self.approval[key] = bad
            if key == "reviewer":
                self.summary[key] = bad
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                self.check(**self.seal())
            self.approval[key] = old
            self.summary["reviewer"] = self.approval["reviewer"]

    def test_missing_changed_and_indirect_files(self):
        for name in ("review.md", "review.json", "plan.json", "summary.json",
                     self.gates[0]+".log", self.gates[2]+".json"):
            file = self.bundle / name
            orig = file.read_bytes()
            file.unlink()
            with self.subTest(file=name, case="missing"), self.assertRaises((OSError, ValueError)):
                self.check()
            other = self.bundle.parent / "other"
            other.write_bytes(orig)
            file.symlink_to(other)
            with self.subTest(file=name, case="symlink"), self.assertRaises((OSError, ValueError)):
                self.check()
            file.unlink()
            file.write_bytes(b"changed")
            with self.subTest(file=name, case="altered"), self.assertRaises(ValueError):
                self.check()
            file.write_bytes(orig)

    def test_bad_json_with_current_digest(self):
        raw = encoded(self.summary)
        for malformed in (b"\xff", raw[:-1], b'{"schema_version": 1,' + raw[1:],
                          b'{"unused":NaN,' + raw[1:]):
            with self.subTest(sample=malformed[:32]), self.assertRaises(ValueError):
                self.check(summary_sha256=self.put("summary.json", malformed))


if __name__ == "__main__":
    unittest.main()
