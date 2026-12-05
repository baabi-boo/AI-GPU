# SPDX-License-Identifier: Apache-2.0
"""Exercise the launch boundary, not just a regex: every running control is a child."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from receipt_run import REJECT, VALID, execute

HERE = Path(__file__).resolve().parent
ROUTER = "noc_router"
P2 = "p2_sva_integration"


def footer(target=ROUTER, checks=None, cycles=None):
    counts = (3531, 4) if target == ROUTER else (64, 1218)
    return f"[tb_{target}] CHECKS_PASSED={checks or counts[0]} CHECKS_FAILED=0 SVA_FAILURES=0 cycles={cycles or counts[1]}\n".encode()


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="controls-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.build = self.root / "build"
        self.build.mkdir()
        self.out = self.root / "receipt"

    def fixture(self, target, out, err=b"", status=0, tail=""):
        path = self.build / target / f"sim_{target}"
        path.parent.mkdir()
        script = (
            f"#!{sys.executable}\nimport os, sys, time, signal\n"
            f"assert len(sys.argv) == 1 and os.path.basename(sys.argv[0]) == 'sim_{target}'\n"
            "assert sorted(os.listdir('.')) == [os.path.basename(sys.argv[0])]\n"
            f"os.write(1, {out!r}); os.write(2, {err!r}); {tail or 'pass'}\n"
            f"sys.exit({status})\n"
        )
        path.write_text(script)
        path.chmod(0o700)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def check_process(self, target, out, err=b"", status=0, *, pin=False, tail="", timeout=4):
        digest = self.fixture(target, out, err, status, tail)
        result = execute(target, self.build, digest, self.out, pin=pin, timeout=timeout)
        self.assertEqual(result, json.loads((self.out / "receipt.json").read_bytes()))
        self.assertEqual(result["staged_executable_sha256"], digest)
        for key, want in (("stdout", out), ("stderr", err)):
            b = (self.out / result["streams"][key]["file"]).read_bytes()
            self.assertEqual(b, want)
            self.assertEqual(result["streams"][key]["sha256"], hashlib.sha256(b).hexdigest())
        self.assertFalse(any(self.out.glob("child-*")), "no staged executable left behind")
        return result

    def test_pinned_router(self):
        result = self.check_process(ROUTER, footer(), pin=True)
        self.assertEqual((result["verdict"], result["checks_passed"], result["cycles"], result["child_returncode"]), (VALID, 3531, 4, 0))
        self.assertEqual(result["sva_field"], "literal_zero_not_an_assertion_event_count")

    def test_pinned_p2(self):
        result = self.check_process(P2, footer(P2), pin=True)
        self.assertEqual((result["verdict"], result["checks_passed"], result["cycles"]), (VALID, 64, 1218))

    def test_crlf_byte_identity(self):
        self.assertEqual(self.check_process(ROUTER, footer().replace(b"\n", b"\r\n"), pin=True)["verdict"], VALID)

    def test_normal_footer_bad_real_exit(self):
        r = self.check_process(ROUTER, footer(), status=9)
        self.assertEqual((r["verdict"], r["child_returncode"], r["timed_out"]), (REJECT, 9, False))

    def test_actual_signal_rejected(self):
        r = self.check_process(ROUTER, footer(), tail="os.kill(os.getpid(), signal.SIGTERM)")
        self.assertEqual((r["verdict"], r["child_returncode"]), (REJECT, -15))

    def test_duplicate_stdout(self):
        self.assertEqual(self.check_process(ROUTER, footer() * 2)["verdict"], REJECT)

    def test_stdout_and_stderr_both_hold_footer(self):
        self.assertEqual(self.check_process(ROUTER, footer(), footer())["verdict"], REJECT)

    def test_stderr_only(self):
        self.assertEqual(self.check_process(ROUTER, b"", footer())["verdict"], REJECT)

    def test_wrong_harness(self):
        self.assertEqual(self.check_process(P2, footer(ROUTER))["verdict"], REJECT)

    def test_marker_in_stderr(self):
        self.assertEqual(self.check_process(P2, footer(P2), b"[tb_p2_sva_integration] P2_SVA_CANARY_ARMED watchdog_limit=1\n")["verdict"], REJECT)

    def test_wrong_failure_counter(self):
        self.assertEqual(self.check_process(ROUTER, footer().replace(b"CHECKS_FAILED=0", b"CHECKS_FAILED=1"))["verdict"], REJECT)

    def test_failure_field_missing(self):
        self.assertEqual(self.check_process(ROUTER, footer().replace(b"SVA_FAILURES=0 ", b""))["verdict"], REJECT)

    def test_plain_banner_even_when_valid_footer(self):
        self.assertEqual(self.check_process(ROUTER, b"an unexpected simulator line\n" + footer())["verdict"], REJECT)

    def test_unknown_stderr_rejected(self):
        self.assertEqual(self.check_process(ROUTER, footer(), b"unknown hardware diagnostic\n")["verdict"], REJECT)

    def test_lone_CR_is_not_normalized_into_LF(self):
        self.assertEqual(self.check_process(ROUTER, footer()[:-1] + b"\r")["verdict"], REJECT)

    def test_invalid_utf8_does_not_get_replaced(self):
        self.assertEqual(self.check_process(ROUTER, footer(), b"\xff")["verdict"], REJECT)

    def test_valid_but_different_counts_without_pin(self):
        self.assertEqual(self.check_process(ROUTER, footer(checks=3540))["verdict"], VALID)

    def test_valid_but_different_counts_with_pin(self):
        self.assertEqual(self.check_process(ROUTER, footer(checks=3540), pin=True)["verdict"], REJECT)

    def test_timeout_after_good_footer(self):
        r = self.check_process(ROUTER, footer(), tail="time.sleep(10)", timeout=0.55)
        self.assertEqual((r["verdict"], r["timed_out"]), (REJECT, True))
        self.assertLess(r["child_returncode"], 0)

    def test_wrong_digest_never_launches(self):
        self.fixture(ROUTER, footer())
        r = execute(ROUTER, self.build, "0" * 64, self.out)
        self.assertEqual((r["verdict"], r["child_returncode"], r["streams"]), (REJECT, None, {}))

    def test_missing_binary_fails_without_running(self):
        r = execute(ROUTER, self.build, "0" * 64, self.out)
        self.assertEqual((r["verdict"], r["child_returncode"]), (REJECT, None))

    def test_stale_out_refused_and_not_overwritten(self):
        self.out.mkdir()
        prior = self.out / "receipt.json"
        prior.write_bytes(b"old file")
        with self.assertRaises(FileExistsError):
            execute(ROUTER, self.build, "0" * 64, self.out)
        self.assertEqual(prior.read_bytes(), b"old file")

    def test_refuse_output_under_build_before_write(self):
        with self.assertRaises(ValueError):
            execute(ROUTER, self.build, "0" * 64, self.build / "would-disappear-on-clean")
        self.assertEqual(list(self.build.iterdir()), [])

    def test_cli_exit_and_no_shortcut_flag(self):
        digest = self.fixture(ROUTER, footer() * 2)
        cmd = [sys.executable, "-B", str(HERE / "receipt_run.py"), "--target", ROUTER, "--build-dir", str(self.build),
               "--binary-sha256", digest, "--out-dir", str(self.out)]
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 1)
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)
        self.assertEqual(subprocess.run(cmd + ["+p2-sva-watchdog-canary"], capture_output=True).returncode, 2)

    def test_late_duplicate_from_inherited_stdout(self):
        # Parent exits 0 with a valid line, forked child emits a duplicate 0.08s later.
        line = footer()
        tail = f"pid=os.fork(); (time.sleep(.08), os.write(1,{line!r}), os._exit(0)) if pid == 0 else None"
        digest = self.fixture(ROUTER, line, tail=tail)
        r = execute(ROUTER, self.build, digest, self.out, timeout=3)
        self.assertEqual((r["verdict"], r["child_returncode"], r["stream_capture_complete"]), (REJECT, 0, True))
        self.assertEqual((self.out/"stdout.bin").read_bytes(), line*2)

    def test_output_bound_fails_closed(self):
        from receipt_run import STREAM_LIMIT
        digest = self.fixture(ROUTER, footer(), tail=f"os.write(1, b'x' * {STREAM_LIMIT + 1000})")
        r = execute(ROUTER, self.build, digest, self.out)
        self.assertEqual((r["verdict"], r["stream_capture_complete"], r["streams"]["stdout"]["bytes"]),
                         (REJECT, False, STREAM_LIMIT + 1))

    def test_validator_pin_refuses_to_launch(self):
        from unittest.mock import patch
        digest = self.fixture(ROUTER, footer())
        with patch("receipt_run.VALIDATOR_SHA256", "0" * 64):
            r = execute(ROUTER, self.build, digest, self.out)
        self.assertEqual((r["verdict"], r["child_returncode"], r["streams"]), (REJECT, None, {}))

    def test_unbounded_timeout_refused_before_writes(self):
        for t in [0, float("nan"), float("inf"), 121]:
            with self.subTest(timeout=t), self.assertRaises(ValueError):
                execute(ROUTER, self.build, "0" * 64, self.out, timeout=t)
        self.assertFalse(self.out.exists())
