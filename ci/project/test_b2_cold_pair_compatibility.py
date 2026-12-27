#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Offline checks of the original SOURCE-OFF inventory and the separate OFF journal."""

from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
OFF = runpy.run_path(str(ROOT / "sim/common/dxa_cold_kpair/replay_dxa_source_off.py"))
R = OFF["REPLAY"]["main"].__globals__


class TestCompatibility(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.config = Path(scratch.name).resolve()
        self.root = self.config / "off"
        self.root.mkdir()
        self.source = dict(config=str(self.config), profile="strict", verilator="/pinned/bin/verilator")
        self.references = OFF["REFERENCE"]["references"]()
        self.plan = OFF["off_plan"](self.references)

    def test_registered_dot_input_pins_match_product_roster(self):
        proof = runpy.run_path(str(ROOT / "hw/dv/hbm_de/registered_int8/prove.py"))
        roster = proof["ROSTER"]
        paths = [roster, proof["PKG"], proof["DUT"], *proof["HEADERS"]]
        files = {str(path): proof["digest"](ROOT / path) for path in paths}
        check = proof["check_registered_inputs"]
        check(ROOT, files)
        guide = (ROOT / "docs/designs/dxa_registered_int8_dot.md").read_text()
        self.assertIn(files[str(roster)], guide)
        for path in paths:
            with self.subTest(path=path):
                changed = files | {str(path): "0" * 64}
                reason = "unsupported cold K-pair product roster" if path == roster else "unexpected registered leaf inputs"
                with self.assertRaisesRegex(ValueError, reason):
                    check(ROOT, changed)

    def test_original_named_targets_and_proof_sizes(self):
        self.assertEqual([s.number for s in self.plan.stages],
                         [219, 224, 227, 228, 230, 231, 235, 236, 237, 238, 239, 240, 241])
        self.assertEqual(self.plan.stages[5].target, "wave16-dxa-guarded-cold-second-stock-lease")
        self.assertEqual(self.plan.stages[6].target, "wave16-dxa-guarded-cold-second-import")
        make = (ROOT / "Makefile.in").read_text()
        for stage in self.plan.stages:
            self.assertIn(stage.target + ":\n", make)
            command = stage.command(self.root, "/v", "serial-extended", None)
            self.assertIn("-j1", command)
            self.assertIn("W16_COLD_RUN_ROOT=" + str(self.root), command)
            self.assertIn("W16_COLD_PROFILE=serial-extended", command)
            self.assertFalse(any("_OFF_BINARY=" in arg for arg in command))
        self.assertEqual([(v["count"], len(v["raw"])) for v in self.references.values()],
                         [(2, 4), (6, 22)] + [(6, 18)] * 4 + [(3, 10)] * 2 + [(4, 13)] * 4
                         + [(7, 24), (9, 28), (22, 73), (21, 45), (16, 34)])
        self.assertEqual(len(self.references["selectable"]["extra"]["invalid_cli_invocations"]), 4)

    def test_zero_or_duplicate_success_markers_are_rejected(self):
        self.assertEqual(set(OFF["FILE_PASS"]), {p.number for p in OFF["EARLY"]})
        profile = OFF["EARLY"][0]
        run = self.root / self.plan.stages[0].target / "run.123ABC"
        run.mkdir(parents=True)
        heading = f"P219 test simulator: {run / R['ELF']}\n"
        marker = OFF["FILE_PASS"][219]
        for text in ("", "P219_WRONG_FILE_PASS cases=0", marker + "\n" + marker,
                     marker.replace("cases=2", "cases=1"), OFF["FILE_PASS"][224]):
            (self.root / "make.log").write_text(heading + text + "\n")
            with self.assertRaisesRegex(ValueError, "checker completion"):
                OFF["inspect"](self.root, profile, self.source, self.references[profile.key])

    def test_off_journal_cannot_replace_the_paid_chain(self):
        state = R["state_for"](self.root, self.source, False, self.plan)
        with self.assertRaises(ValueError):
            R["state_for"](self.root, self.source, True)
        self.assertEqual(state["accepted"], [])
        paid = self.config / "paid"
        paid.mkdir()
        R["state_for"](paid, self.source, False)
        verify = OFF["verify_paid"]
        with self.assertRaisesRegex(ValueError, "wrong paid replay state pin"):
            verify(paid, self.source, "f" * 64, self.references)
        with self.assertRaisesRegex(ValueError, "first replay"):
            verify(paid, self.source, R["sha"](paid / "state.json"), self.references)

    def test_earlier_checkers_cannot_be_omitted_or_double_counted(self):
        def result(profile):
            reference = self.references[profile.key]
            return dict(cases=reference["count"], raw_files=len(reference["raw"]),
                        elf_sha256=R["digest"](profile.key.encode()), actual_opens=139, commands=10)
        state = dict(accepted=list(range(13)), attempts=[dict(result=result(p)) for p in OFF["EARLY"]],
                     source=self.source)
        paid = {p.key: result(p) for p in OFF["PAID"]}
        compare = OFF["comparison"]
        self.assertEqual(compare(paid, state, self.references)["typed_cases"], 129)
        for field, bad in (("cases", 1), ("raw_files", 0), ("actual_opens", 138), ("commands", 9),
                           ("elf_sha256", paid["verify"]["elf_sha256"])):
            with mock.patch.dict(state["attempts"][0]["result"], {field: bad}), self.assertRaises(ValueError):
                compare(paid, state, self.references)
        with self.assertRaises(ValueError):
            compare(paid, state | {"accepted": state["accepted"][:-1]}, self.references)
        with self.assertRaises(ValueError):
            compare({k: v for k, v in paid.items() if k != "host"}, state, self.references)

    def test_typed_data_including_types_and_empty_cases(self):
        exact = self.references["write"]["cases"]
        match = OFF["matched_cases"]
        match(exact, exact)
        for bad in ({}, {"extra": {}}, exact | {"fresh": exact["fresh"] | {"exit_code": False}}):
            with self.assertRaises(ValueError):
                match(bad, exact)

    def test_resume_checks_the_same_off_targets_without_native_launches(self):
        # Only the orchestration is exercised. The injected journal results
        # are inert files in a temporary directory, with no ELF or model.
        calls = []

        def capture(argv, *, cwd, output, env, timeout, pass_fds):
            calls.append(output.parent.name)
            output.write_text("test\n")
            return (-15, "interrupted") if len(calls) == 3 else (0, None)

        def inspect(folder, stage, source, previous):
            return dict(run=str(folder), cases=1, inventory=R["tree"](folder))

        plan = replace(self.plan, inspect=inspect)
        with mock.patch.dict(R["BUILDER"], RUN_LOGGED=capture), mock.patch.dict(R, identity=lambda *_: self.source), \
                redirect_stdout(StringIO()):
            run = R["replay"]
            with self.assertRaisesRegex(ValueError, "interrupted"):
                run(self.root, self.source, "P241", None, False, plan=plan)
            state = run(self.root, self.source, "P241", None, False, plan=plan)
            self.assertEqual(state["accepted"], [0, 1] + list(range(3, 14)))
            self.assertEqual([c.split(".")[0] for c in calls[:4]], ["P219", "P224", "P227", "P227"])
            self.assertEqual(run(self.root, self.source, "P241", None, True, plan=plan), state)
            (self.root / calls[0] / "make.log").write_text("changed\n")
            with self.assertRaisesRegex(ValueError, "unverified predecessor"):
                run(self.root, self.source, "P241", None, True, plan=plan)
            self.assertEqual(len(calls), 14)


if __name__ == "__main__":
    unittest.main()
