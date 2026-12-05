# SPDX-License-Identifier: Apache-2.0
"""Native assertion integration tests. No solver launches; receipts are synthetic."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import run_noc_coh_formal as runner
from w15_native_assertion_fixture import synthetic_native

BASE, SEQ = "yosys_sat", "yosys_sat_seq"


def spec(mode, depth=2, **kw):
    return runner.FormalHarnessSpec("probe", "probe_top", depth, 2, (),
                                    assert_mode=mode, run_cover=False, **kw)


def replay_assertion(harness, text, *, returncode=0, timed_out=False):
    """Replay just native assertion stdout + explicit launch metadata, never cover/SMTBMC."""
    assert not harness.run_cover and harness.assert_mode in (BASE, SEQ)
    calls = []
    def fake(cmd, **_kwargs):
        calls.append(cmd)
        return dict(command=cmd[-1], returncode=returncode, timed_out=timed_out,
                    elapsed_sec=0.0, stdout=text, stderr="")
    with TemporaryDirectory() as directory, patch.object(runner, "run_subprocess", fake):
        root = Path(directory)
        result = runner.run_formal_harness(harness, root, root, "yosys", "smtbmc", "solver", 1, False, {})
    if len(calls) != 1 or calls[0][:2] != ["yosys", "-p"]:
        raise AssertionError(f"Expected exactly one native assertion call: {calls!r}")
    return result


class NativeIntegrationTests(unittest.TestCase):
    def test_distinct_commands_and_evidence(self):
        for mode, flags in ((BASE, "-tempinduct-baseonly -maxsteps 2"), (SEQ, "-verify -seq 2")):
            with self.subTest(mode=mode):
                s = spec(mode, expected_native_assertions_per_frame=1,
                         expected_native_assumptions_per_frame=1)
                result = replay_assertion(s, synthetic_native(mode, 2))
                bmc = result["bmc"]; native = bmc["native_receipt"]
                self.assertIn(flags, bmc["command"])
                self.assertIn("-prove-asserts -verify", bmc["command"])
                self.assertIn("-set-assumes", bmc["command"])
                self.assertEqual((result["assertion_verdict"], bmc["status"], bmc["steps_checked"]),
                                 ("PASS", "PASS", 2))
                self.assertEqual((native["frames_seen"], native["assertion_imports"], native["assumption_imports"]),
                                 ([1, 2], [1, 1], [1, 1]))
                self.assertEqual(native["base_cases_proven"], [1, 2] if mode == BASE else [])
                self.assertEqual(native["mode"], mode)
                self.assertNotIn("cover_verdict", result)
                self.assertNotIn("cover", result)

    def test_recorded_native_detector_sections(self):
        # Real Yosys 0.69 sections (not complete run receipts): bytes from the
        # SAT header to EOF of a reduced two-detector model. No workspace paths,
        # no live tools. JSON preserves trailing banner whitespace losslessly.
        path = Path(__file__).with_name("testdata") / "native_sat_sections.json"
        samples = json.loads(path.read_text(encoding="utf-8"))
        s = spec(SEQ, 5, expected_native_assertions_per_frame=2, expected_native_assumptions_per_frame=3)
        for kind, sha, status, steps in (
            ("assertion", "bc2bc20522b0acc2ac9c585669b71bf4e540084516edf38d0f931743ec60c15c", "PASS", 5),
            ("cover", "edbe14d123366814b995459e1efc066357c8c89986a85baf3187f7179c520218", "FAIL", 0),
        ):
            with self.subTest(kind=kind):
                text = "\n".join(samples[kind]["section_lines"]) + "\n"
                self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), sha)
                result = replay_assertion(s, text)
                self.assertEqual((result["assertion_verdict"], result["bmc"]["steps_checked"]), (status, steps))
                if kind == "assertion":
                    native = result["bmc"]["native_receipt"]
                    self.assertEqual((native["assertion_imports"], native["assumption_imports"]), ([2]*5, [3]*5))
                    self.assertNotIn("cover", result)

    def test_success_substrings_counterexamples_cross_modes_and_partial_receipts_fail(self):
        for mode, other in ((BASE, SEQ), (SEQ, BASE)):
            good = synthetic_native(mode, 2)
            terminal = next(line for line in good.splitlines() if line.endswith("SUCCESS!"))
            for name, text in (
                ("generic success", "SUCCESS!\n"),
                ("success in diagnostic", good.replace(terminal, "diagnostic: " + terminal)),
                ("wrong mode", synthetic_native(other, 2)),
                ("wrong depth", synthetic_native(mode, 3)),
                ("failed terminal", good.replace(terminal, "SAT proof finished - model found: FAIL!")),
                ("cover witness", good.replace(terminal, "SAT solving finished - model found:")),
                ("SMTBMC status", "## Status: PASSED\n"),
                ("all frames partial", good[:good.index(terminal)]),
                ("missing frame", good.replace("Setting up time step 2:", "")),
                ("empty assertion inventory", good.replace(r"Import proof for assert: \property when \enable.", "")),
                ("changed premise", good.replace(r"\premise when", r"\other when", 1)),
                ("duplicate terminal", good.replace(terminal, terminal + "\n" + terminal)),
                ("truncated footer", good[:good.index("Time spent:")]),
                ("trailing junk", good + "ERROR: abort\n"),
            ):
                with self.subTest(mode=mode, name=name):
                    result = replay_assertion(spec(mode), text)
                    self.assertEqual((result["verdict"], result["assertion_verdict"], result["bmc"]["steps_checked"]),
                                     ("FAIL", "FAIL", 0))
                    self.assertNotEqual(result["bmc"]["native_receipt"]["reason"], "validated native bounded proof")

    def test_metadata_and_independent_counts_fail_closed(self):
        for mode in (BASE, SEQ):
            text = synthetic_native(mode, 2)
            for kwargs in ({"returncode": 1}, {"returncode": None}, {"returncode": False},
                           {"timed_out": True}, {"timed_out": None}):
                with self.subTest(mode=mode, kwargs=kwargs):
                    result = replay_assertion(spec(mode), text, **kwargs)
                    self.assertEqual((result["verdict"], result["bmc"]["steps_checked"]), ("FAIL", 0))
            for kwargs in ({"expected_native_assertions_per_frame": 2},
                           {"expected_native_assumptions_per_frame": 0}):
                with self.subTest(mode=mode, kwargs=kwargs):
                    result = replay_assertion(spec(mode, **kwargs), text)
                    self.assertEqual((result["verdict"], result["bmc"]["steps_checked"]), ("FAIL", 0))

    def test_unknown_mode_cannot_run_an_unintended_solver(self):
        with TemporaryDirectory() as directory, patch.object(runner, "run_subprocess") as run:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "Unsupported assertion mode"):
                runner.run_formal_harness(spec("unknown"), root, root, "yosys", "smtbmc", "solver", 1, False, {})
            run.assert_not_called()

    def test_smtbmc_assertion_and_cover_remain_separate(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            s = replace(spec("smtbmc_unroll"), run_cover=True, cover_mode="smtbmc_unroll", min_expected_covers=1)
            def fake(cmd, **_):
                if cmd[0] == "yosys":
                    if "dump -o" in cmd[-1]:
                        (root / "probe" / "probe_cover.il").write_text("  cell $cover $1\n")
                    stdout = ""
                elif "-c" in cmd:
                    stdout = "## Reached cover statement\n## Status: PASSED\n"
                else:
                    stdout = "## Checking assertions in step 0\n## Checking assertions in step 1\n## Status: PASSED\n"
                return dict(command=str(cmd), returncode=0, timed_out=False, elapsed_sec=0.0, stdout=stdout, stderr="")
            with patch.object(runner, "run_subprocess", side_effect=fake) as call, \
                 patch.object(runner, "parse_native", side_effect=AssertionError("not a native assertion")):
                result = runner.run_formal_harness(s, root, root, "yosys", "smtbmc", "solver", 1, False, {})
        self.assertEqual(call.call_count, 4)
        self.assertEqual((result["verdict"], result["assertion_verdict"], result["cover_verdict"],
                          result["bmc"]["steps_checked"], result["cover"]["covers_reached"]),
                         ("PASS", "PASS", "PASS", 2, 1))
        self.assertNotIn("native_receipt", result["bmc"])


if __name__ == "__main__":
    unittest.main()
