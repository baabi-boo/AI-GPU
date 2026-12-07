# SPDX-License-Identifier: Apache-2.0
import importlib.util
from pathlib import Path
import unittest

RUNNER = Path(__file__).resolve().parents[2] / "hw/dv/noc_coherence/sim/run_dv.py"
SPEC = importlib.util.spec_from_file_location("wave15_sim_runner", RUNNER)
SIMULATION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SIMULATION)


class Wave15SimulationParserTest(unittest.TestCase):
    def test_accepts_one_complete_record(self):
        output = "[tb_p2] CHECKS_PASSED=64 CHECKS_FAILED=0 SVA_FAILURES=0 cycles=1218\n"
        self.assertEqual(SIMULATION._parse_check_counts(output),
                         {"checks_passed": 64, "checks_failed": 0, "sva_failures": 0})

    def test_does_not_infer_missing_failures(self):
        self.assertIsNone(SIMULATION._parse_check_counts("CHECKS_PASSED=1\n"))

    def test_rejects_malformed_counts_and_split_records(self):
        for output in ("CHECKS_PASSED=1 CHECKS_FAILED=-2 SVA_FAILURES=0",
                       "CHECKS_PASSED=1 CHECKS_FAILED=0\nSVA_FAILURES=0"):
            with self.subTest(output=output):
                self.assertIsNone(SIMULATION._parse_check_counts(output))

    def test_cannot_choose_a_pass_from_duplicate_records(self):
        output = ("CHECKS_PASSED=1 CHECKS_FAILED=0 SVA_FAILURES=0\n"
                  "CHECKS_PASSED=1 CHECKS_FAILED=1 SVA_FAILURES=0")
        self.assertIsNone(SIMULATION._parse_check_counts(output))


if __name__ == "__main__":
    unittest.main()
