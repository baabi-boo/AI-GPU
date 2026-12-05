# SPDX-License-Identifier: Apache-2.0
import signal
import unittest

from check_p2_sva_canary import classify


NOMINAL = "[tb_p2_sva_integration] CHECKS_PASSED=64 CHECKS_FAILED=0 SVA_FAILURES=0 cycles=1218\n"
NEGATIVE = (
    "[tb_p2_sva_integration] P2_SVA_CANARY_ARMED watchdog_limit=1\n"
    "[tb_p2_sva_integration] WATCHDOG_ALERT cycle=23\n"
    "[0] %Error: VX_p2_coh_sva_wrap.sv:252: Assertion failed in TOP.VX_p2_coh_sva_wrap.a_soc_no_deadlock: "
    "VX_p2_coh_sva_wrap: SVA noc_deadlock_alert asserted\n"
    "%Error: /src/VX_p2_coh_sva_wrap.sv:252: Verilog $stop\n"
    "Aborting...\n"
)


class CanaryVerdictTests(unittest.TestCase):
    def test_accepts_real_shape_both_steps(self):
        self.assertEqual(classify("nominal", 0, NOMINAL), (True, {"checks_passed": 64, "cycles": 1218}))
        for rc in (1, -signal.SIGABRT):
            with self.subTest(rc=rc):
                matched, facts = classify("canary", rc, NEGATIVE)
                self.assertTrue(matched)
                self.assertEqual(facts["alarm_cycle"], 23)

    def test_rejects_unverified_nominal(self):
        for rc, log in ((1, NOMINAL), (0, ""), (0, NOMINAL.replace("64", "0")),
                        (0, NOMINAL.replace("FAILED=0", "FAILED=1")),
                        (0, NOMINAL.replace("cycles=1218", "cycles=0")),
                        (0, NOMINAL + NOMINAL), (0, "%Error: wrong\n" + NOMINAL),
                        (0, "[tb_p2_sva_integration] FAIL: check one\n" + NOMINAL),
                        (0, NOMINAL + NOMINAL.replace("FAILED=0", "FAILED=1")),
                        (0, NEGATIVE + NOMINAL)):
            with self.subTest(rc=rc, log=log):
                self.assertFalse(classify("nominal", rc, log)[0])

    def test_rejects_wrong_reason_for_death(self):
        for rc, log in ((0, NEGATIVE), (124, NEGATIVE), (-signal.SIGSEGV, NEGATIVE),
                        (1, ""), (1, NEGATIVE.replace("a_soc_no_deadlock", "a_other")),
                        (1, NEGATIVE.replace("TOP.", "NOTTOP.")),
                        (1, NEGATIVE.replace("SVA noc_deadlock_alert asserted", "unrelated")),
                        (1, NEGATIVE.replace("P2_SVA_CANARY_ARMED", "NOT_ARMED")),
                        (1, NEGATIVE.replace("WATCHDOG_ALERT", "NO_WATCHDOG_ALERT")),
                        (1, NEGATIVE.replace("cycle=23", "cycle=0")),
                        (1, NEGATIVE.replace("Verilog $stop", "some other error")),
                        (1, "%Error: unrelated error\n" + NEGATIVE),
                        (1, NEGATIVE + NOMINAL.replace("FAILED=0", "FAILED=1")),
                        (1, NEGATIVE + NOMINAL),
                        (1, "\n".join(reversed(NEGATIVE.splitlines())))):
            with self.subTest(rc=rc, log=log):
                self.assertFalse(classify("canary", rc, log)[0])


    def test_line_endings(self):
        for newline in ("\n", "\r\n", "\r"):
            with self.subTest(newline=newline):
                nominal = NOMINAL.replace("\n", newline)
                negative = NEGATIVE.replace("\n", newline)
                self.assertEqual(classify("nominal", 0, nominal), (True, {"checks_passed": 64, "cycles": 1218}))
                self.assertEqual(classify("canary", 1, negative), (
                    True, {"assertion": "TOP.VX_p2_coh_sva_wrap.a_soc_no_deadlock", "alarm_cycle": 23}
                ))

    def test_rejects_prior_testbench_failure(self):
        failure = "[tb_p2_sva_integration] FAIL: earlier directed check\n"
        arm, remainder = NEGATIVE.split("\n", 1)
        for log in (failure + NEGATIVE, arm + "\n" + failure + remainder, "  " + failure + NEGATIVE):
            for newline in ("\n", "\r\n"):
                with self.subTest(log=log, newline=newline):
                    self.assertEqual(classify("canary", 1, log.replace("\n", newline)), (False, {}))

    def test_requires_same_assertion_and_stop_source_line(self):
        relocated = NEGATIVE.replace(".sv:252", ".sv:307")
        for basename_prefix, stop_prefix in (
            ("", "/a/build path/"), ("../rtl/", "c:\\work tree\\dv\\"),
            ("/opt/src/", "../rtl/"),
        ):
            with self.subTest(basename_prefix=basename_prefix, stop_prefix=stop_prefix):
                rendered = relocated.replace("%Error: VX_p2_", f"%Error: {basename_prefix}VX_p2_")
                rendered = rendered.replace("%Error: /src/VX_p2_", f"%Error: {stop_prefix}VX_p2_")
                self.assertTrue(classify("canary", 1, rendered)[0])
                mismatch = rendered.replace(".sv:307: Verilog", ".sv:308: Verilog")
                self.assertEqual(classify("canary", 1, mismatch), (False, {}))
                wrong_file = rendered.replace("VX_p2_coh_sva_wrap.sv:307: Verilog",
                                              "VX_p2_coh_sva_wrap_other.sv:307: Verilog")
                self.assertEqual(classify("canary", 1, wrong_file), (False, {}))

    def test_malformed_and_duplicate_protocol_markers_are_not_ignored(self):
        arm, alarm, *_ = NEGATIVE.splitlines()
        for marker in (
            arm, arm.replace("=1", "=0"), alarm, alarm.replace("=23", "=0"),
            alarm.replace("=23", "="), alarm.replace("23", "9" * 5000),
        ):
            with self.subTest(marker=marker[:100]):
                self.assertEqual(classify("nominal", 0, marker + "\n" + NOMINAL), (False, {}))
                self.assertEqual(classify("canary", 1, marker + "\n" + NEGATIVE), (False, {}))
        huge_summary = NOMINAL.replace("PASSED=64", "PASSED=" + "9" * 5000)
        self.assertEqual(classify("nominal", 0, huge_summary), (False, {}))


if __name__ == "__main__":
    unittest.main()
