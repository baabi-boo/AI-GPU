# SPDX-License-Identifier: Apache-2.0
"""Small synthetic fixtures. No build, network, simulation, or GitHub needed."""
import json
import unittest

from check_footer import Footer, InvalidReceipt, nominal, read_json, verify_record

P2, ROUTER = "p2_sva_integration", "noc_router"
P = "[tb_p2_sva_integration] CHECKS_PASSED=64 CHECKS_FAILED=0 SVA_FAILURES=0 cycles=1218"
R = "[tb_noc_router] CHECKS_PASSED=3531 CHECKS_FAILED=0 SVA_FAILURES=0 cycles=4"


def p2_report():
    return {
        "schema_version": 1, "lint_only": False, "overall_verdict": "PASS", "total_checks_passed": 64,
        "total_checks_failed": 0, "total_sva_failures": 0, "targets": [{
            "target": P2, "top": "VX_p2_coh_sva_wrap", "mode": "sim", "assertions_enabled": True,
            "returncode": 0, "verdict": "PASS", "checks_passed": 64, "checks_failed": 0,
            "sva_failures": 0, "stdout_lines": [P],
        }],
    }


class Positives(unittest.TestCase):
    def test_exact_p2_and_router(self):
        self.assertEqual(nominal(P2, P, "", 0, pin=True), Footer(P2, 64, 1218))
        self.assertEqual(nominal(ROUTER, R, "", 0, pin=True), Footer(ROUTER, 3531, 4))

    def test_benign_preamble_and_crlf(self):
        self.assertEqual(nominal(P2, "sim startup\r\n" + P + "\r\n\r\n", "runtime ready\r\n", 0),
                         Footer(P2, 64, 1218))

    def test_nonpinned_positive_counts(self):
        self.assertEqual(nominal(P2, P.replace("=64 ", "=1 ").replace("=1218", "=1"), "", 0),
                         Footer(P2, 1, 1))

    def test_maximum_counter_values(self):
        self.assertEqual(nominal(P2, P.replace("=64 ", "=2147483647 ").replace("=1218", "=18446744073709551615"),
                                 "", 0), Footer(P2, 2**31 - 1, 2**64 - 1))

    def test_p2_report(self):
        self.assertEqual(verify_record(read_json(json.dumps(p2_report())), P2, P, "", 0, pin=True), Footer(P2, 64, 1218))

    def test_router_report(self):
        obj = p2_report()
        obj["total_checks_passed"] = 3531
        obj["targets"][0].update(target=ROUTER, top="VX_noc_router_top", checks_passed=3531, stdout_lines=[R])
        self.assertEqual(verify_record(obj, ROUTER, R, "", 0, pin=True), Footer(ROUTER, 3531, 4))


class NegativeControls(unittest.TestCase):
    pass


def add(name, fun):
    def test(self):
        with self.assertRaises(InvalidReceipt):
            fun()
    setattr(NegativeControls, "test_" + name, test)


for name, line in {
    "missing": "", "only_banner": "sim running", "wrong_target": R, "tag_prefix": P.replace("integration]", "integration_v2]"),
    "wrong_case": P.upper(), "prefix": "echo " + P, "indent": " " + P, "suffix": P + " extras",
    "duplicate_identical": P + "\n" + P, "duplicate_different": P.replace("=64 ", "=3 ") + "\n" + P,
    "competing_target": R + "\n" + P, "malformed_shadow": "[tb_p2_sva_integration] CHEKS_PA55=64\n" + P,
    "shadow_missing_tag": "checks_passed=1\n" + P, "duplicate_field": P + " cycles=1218",
    "missing_passed": P.replace("CHECKS_PASSED=64 ", ""), "missing_failed": P.replace("CHECKS_FAILED=0 ", ""),
    "missing_sva": P.replace("SVA_FAILURES=0 ", ""), "missing_cycles": P.replace(" cycles=1218", ""),
    "negative_checks": P.replace("=64 ", "=-1 "), "zero_passed": P.replace("=64 ", "=0 "),
    "nonzero_failed": P.replace("FAILED=0", "FAILED=1"), "nonzero_sva": P.replace("SVA_FAILURES=0", "SVA_FAILURES=1"),
    "zero_cycles": P.replace("=1218", "=0"), "negative_cycles": P.replace("=1218", "=-2"),
    "sign": P.replace("=64 ", "=+64 "), "decimal": P.replace("=1218", "=1.0"),
    "unicode_decimal": P.replace("=1218", "=１２１８"), "leading_zero": P.replace("=1218", "=01218"),
    "oversize_cycles": P.replace("=1218", "=18446744073709551616"), "oversize_checks": P.replace("=64 ", "=2147483648 "),
    "very_long_decimal": P.replace("=1218", "=" + "9" * 200),
    "swapped_fields": P.replace("CHECKS_FAILED=0 SVA_FAILURES=0", "SVA_FAILURES=0 CHECKS_FAILED=0"),
    "trailing_run_output": P + "\nnext job", "carriage_overwrite": "noise\r" + P,
    "ansi_escape": "\x1b[31m" + P, "non_lf_separator": "\u2028" + P,
    "stdout_failure": "[tb_p2_sva_integration] FAIL: credit\n" + P,
    "stdout_canary": "[tb_p2_sva_integration] P2_SVA_CANARY_ARMED watchdog_limit=1\n" + P,
    "stdout_alarm": "[tb_p2_sva_integration] WATCHDOG_ALERT cycle=4\n" + P,
}.items():
    add(name, lambda line=line: nominal(P2, line, "", 0))

for name, err in {
    "stderr_footer": R, "stderr_duplicate": P, "stderr_error": "[20] %Error: sample.sv:5: bad assertion",
    "stderr_verilog_error": "$error at example.sv:5", "stderr_fatal": "$fatal",
    "stderr_canary": "[tb_p2_sva_integration] P2_SVA_CANARY_ARMED watchdog_limit=1",
}.items():
    add(name, lambda err=err: nominal(P2, P, err, 0))

for name, rc in (("nonzero_rc", 1), ("timeout", 124), ("signal", -6), ("bool_rc", False), ("string_rc", "0")):
    add(name, lambda rc=rc: nominal(P2, P, "", rc))
add("unknown_target", lambda: nominal("router", R, "", 0))
add("pin_wrong_checks", lambda: nominal(P2, P.replace("=64 ", "=1 "), "", 0, pin=True))
add("pin_wrong_cycles", lambda: nominal(ROUTER, R.replace("cycles=4", "cycles=5"), "", 0, pin=True))
add("duplicate_json_key", lambda: read_json('{"targets":[],"targets":[]}'))
add("json_nan", lambda: read_json('{"total_checks_failed":NaN}'))
add("bad_json", lambda: read_json("{"))


def mutated_record(row, key, value):
    obj = p2_report()
    dest = obj["targets"][0] if row else obj
    if value is None:
        del dest[key]
    else:
        dest[key] = value
    return verify_record(obj, P2, P, "", 0)


for group, row, cases in [
    ("target", True, {"target": ROUTER, "top": "VX_wrong", "mode": "lint", "verdict": "FAIL", "returncode": False,
                      "assertions_enabled": 1, "checks_passed": 1, "checks_failed": 1, "sva_failures": None,
                      "stdout_lines": [P, P]}),
    ("overall", False, {"schema_version": True, "overall_verdict": "FAIL", "lint_only": True,
                        "total_checks_passed": 1, "total_checks_failed": False, "total_sva_failures": 1,
                        "targets": []}),
]:
    for key, val in cases.items():
        add(f"{group}_{key}", lambda row=row, key=key, val=val: mutated_record(row, key, val))
add("duplicate_target_record", lambda: mutated_record(False, "targets", p2_report()["targets"] * 2))
add("stdout_report_vs_process", lambda: verify_record(p2_report(), P2, R, "", 0))
add("green_report_failed_process", lambda: verify_record(p2_report(), P2, P, "", 1))
add("green_report_failed_stderr", lambda: verify_record(p2_report(), P2, P, "%Error: bad", 0))


if __name__ == "__main__":
    unittest.main()
