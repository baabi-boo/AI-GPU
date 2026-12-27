# SPDX-License-Identifier: Apache-2.0
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest

RUNNER = Path(__file__).resolve().parents[2] / "hw/dv/noc_coherence/formal/run_noc_coh_formal.py"
sys.path.insert(0, str(RUNNER.parent))
SPEC = importlib.util.spec_from_file_location("wave15_formal_runner", RUNNER)
FORMAL = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = FORMAL
SPEC.loader.exec_module(FORMAL)


class Wave15FormalParserTest(unittest.TestCase):
    def test_lowercase_unsat_never_counts_as_a_reached_cover(self):
        output = """Solving problem with 5 variables and 9 clauses..
SAT solving finished - model found:
Solving problem with 7 variables and 16 clauses..
SAT solving finished - no model found.
"""
        self.assertEqual(FORMAL.parse_sat_cover_results(output), (2, 1))

    def test_uppercase_unsat_and_missing_result(self):
        output = """SAT solving finished - NO MODEL FOUND.
Solving problem with 7 variables and 16 clauses..
"""
        self.assertEqual(FORMAL.parse_sat_cover_results(output), (1, 0))

    def test_rtlil_comments_and_port_order(self):
        cover = """  cell $cover $priv@17311 # $10450
    connect \\EN $priv@2602 # \\EN $enable
    connect \\A $priv@2556 # \\A $predicate
  end
"""
        self.assertEqual(FORMAL.parse_rtlil_sat_covers(cover), [("$priv@17311", "$predicate", "$enable")])

    def test_missing_cover_enable_is_not_silently_ignored(self):
        cover = "  cell $cover $missing\n    connect \\A $pred\n  end\n"
        with self.assertRaisesRegex(ValueError, "no scalar A/EN connection"):
            FORMAL.parse_rtlil_sat_covers(cover)

    def test_rtlil_select_is_not_truncated_to_a_different_signal(self):
        cover = """  cell $cover $select
    connect \\A \\bus [1]
    connect \\EN \\enable
  end
"""
        with self.assertRaisesRegex(ValueError, "non-scalar"):
            FORMAL.parse_rtlil_sat_covers(cover)

    def test_rtlil_duplicate_ports_do_not_override_prior_connections(self):
        cover = """  cell $cover $duplicate
    connect \\A $first
    connect \\A $second
    connect \\EN $enable
  end
"""
        with self.assertRaisesRegex(ValueError, "duplicate"):
            FORMAL.parse_rtlil_sat_covers(cover)

    @unittest.skipUnless(os.environ.get("W15_TEST_YOSYS"),
                         "run the real elaboration test with a pinned slang-enabled Yosys")
    def test_a_target_with_a_cover_but_no_assertion_fails(self):
        yosys = str(Path(os.environ["W15_TEST_YOSYS"]).resolve(strict=True))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            design = root / "cover_only.sv"
            design.write_text(
                "module cover_only(input logic a, output logic y); "
                "assign y=a; always_comb cover(a); endmodule\n",
                encoding="utf-8",
            )
            for mode in ("yosys_sat_comb", "smtbmc_unroll"):
                with self.subTest(mode=mode):
                    spec = FORMAL.FormalHarnessSpec(
                        mode, "cover_only", 2, 2, (str(design),),
                        include_dirs=(), run_cover=False, assert_mode=mode,
                    )
                    # This valid cover-only design must elaborate before the
                    # missing-assertion gate rejects it on either proof path.
                    elaborated = FORMAL.run_formal_harness(
                        spec, root, root, yosys, "yosys-smtbmc", "z3", 30, True,
                        FORMAL.resolve_tool_env(yosys),
                    )
                    self.assertEqual(elaborated["verdict"], "PASS_ELAB_ONLY")
                    result = FORMAL.run_formal_harness(
                        spec, root, root, yosys, "yosys-smtbmc", "z3", 30, False,
                        FORMAL.resolve_tool_env(yosys),
                    )
                    self.assertEqual(result["verdict"], "FAIL")
                    self.assertEqual(result["yosys_returncode"], 1)
                    if mode == "smtbmc_unroll":
                        self.assertEqual(result["stage_failed"], "yosys_elaboration")
                        diagnostics = result["yosys_stderr_tail"]
                    else:
                        self.assertIs(result["bmc"]["timed_out"], False)
                        diagnostics = result["bmc"]["stderr_tail"]
                    self.assertIn("ERROR: Assertion failed: selection is empty: t:$assert", diagnostics)


if __name__ == "__main__":
    unittest.main()
