#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the real stage supervisor with short commands and process trees."""

import hashlib
import inspect
import json
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


BUILDER = Path(__file__).with_name("build_dxa_cold_kpair_sim.py")
BUILD = runpy.run_path(str(BUILDER))
PROCESS = runpy.run_path(str(BUILD["SUPERVISOR"]))
PYTHON = [sys.executable, "-I", "-S", "-B", "-c"]
HOLD = """
import os, signal, time, sys
from pathlib import Path
if sys.argv[1] == "detach":
    os.setsid()
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print("worker entered", flush=True)
Path("worker").write_text(str(os.getpid()))
time.sleep(60)
"""


class StageTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.out = Path(scratch.name)
        self.commands = {}

    def stage(self, args, limit=3):
        return BUILD["run_stage"](self.out, self.commands, "test", args, limit, "strict")

    def failed(self, args, expected, limit=3):
        with self.assertRaisesRegex(RuntimeError, expected):
            self.stage(args, limit)
        self.assertFalse((self.out / "build-receipt.json").exists())
        record = json.loads((self.out / "build-failure.json").read_bytes())
        self.assertEqual(record["stage"], "test")
        self.assertEqual(record["commands"], self.commands)
        self.assertEqual(record["resource_profile"], "strict")
        self.assertEqual(self.commands["test"]["argv"], args)
        self.assertFalse(PROCESS["has_children"]())

    def test_success_must_finish_within_the_recorded_limit(self):
        # Keep a genuine short child but control only the measured boundary.
        argv = PYTHON + ["print('done')"]
        clock = mock.Mock()
        with mock.patch.dict(BUILD["run_stage"].__globals__, time=clock):
            clock.monotonic_ns.side_effect = (7, 3_000_000_007)
            self.assertEqual(self.stage(argv), b"done\n")
            (self.out / "test.log").unlink()
            clock.monotonic_ns.side_effect = (7, 3_000_000_008)
            self.failed(argv, "within the stage deadline")
        self.assertEqual(self.commands["test"]["exit_code"], 0)
        self.assertEqual(self.commands["test"]["elapsed_ns"], 3_000_000_001)

    def test_profiles(self):
        self.assertEqual(BUILD["COMPILE_LIMIT"], {"strict": 900, "serial-extended": 1350})
        self.assertEqual(BUILD["TRANSLATE_LIMIT"], 230)
        signature = inspect.signature(BUILD["build"])
        self.assertEqual(signature.parameters["resource_profile"].default, "strict")
        result = subprocess.run([*PYTHON[:-1], BUILDER, "--resource-profile", "unlimited"],
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"invalid choice", result.stderr)

    def test_revocation_requires_the_failure_profile_before_translation(self):
        signature = inspect.signature(BUILD["build"])
        self.assertIs(signature.parameters["second_source_error_revoke"].default, False)
        with self.assertRaisesRegex(ValueError, "paid second read failure"):
            BUILD["build"](self.out, self.out, self.out, self.out, False, False, False, 0,
                           False, False, False, False, second_source_error_revoke=True)
        with self.assertRaisesRegex(ValueError, "paired second source windows"):
            BUILD["build"](self.out, self.out, self.out, self.out, False, False, False, 0,
                           False, False, False, False, second_read_failure=True, second_source_error_revoke=True)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_foreign_supervisor(self):
        BUILD["verify_supervisor"](BUILDER.resolve().parents[3])
        copy = self.out / "sw/common/dxa_process.py"
        copy.parent.mkdir(parents=True)
        copy.write_bytes(BUILD["SUPERVISOR"].read_bytes())
        roles = copy.with_name("dxa_cold_product.py")
        roles.write_bytes(BUILD["HOST_PATH"].read_bytes())
        with self.assertRaisesRegex(ValueError, "exact product source"):
            BUILD["verify_supervisor"](self.out)
        shadow = self.out / "sim/common/dxa_cold_kpair" / BUILDER.name
        shadow.parent.mkdir(parents=True)
        shadow.write_bytes(BUILDER.read_bytes())
        verify = runpy.run_path(str(shadow))["verify_supervisor"]
        verify(self.out)
        stale = shadow.with_name("builder-copy.py")
        stale.write_bytes(shadow.read_bytes())
        with self.assertRaisesRegex(ValueError, "loaded builder"):
            runpy.run_path(str(stale))["verify_supervisor"](self.out)
        shadow.write_bytes(shadow.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "loaded builder"):
            verify(self.out)
        shadow.write_bytes(BUILDER.read_bytes())
        roles.write_bytes(roles.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "loaded host role table"):
            verify(self.out)
        roles.write_bytes(BUILD["HOST_PATH"].read_bytes())
        verify(self.out)
        copy.write_bytes(copy.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "exact product source"):
            verify(self.out)

    def test_receipt(self):
        output = self.stage(PYTHON + ["print('ok')"])
        self.assertEqual(output, b"ok\n")
        record = self.commands["test"]
        self.assertEqual(record["output_sha256"], hashlib.sha256(output).hexdigest())
        self.assertEqual(record["exit_code"], 0)
        self.assertGreater(record["elapsed_ns"], 0)
        self.assertEqual(record["timeout_seconds"], 3)
        self.assertFalse((self.out / "build-failure.json").exists())

    def test_nonzero_exit(self):
        self.failed(PYTHON + ["raise SystemExit(19)"], "exited 19")

    def test_ignored_sigchld_cannot_hide_nonzero_exit(self):
        before = signal.signal(signal.SIGCHLD, signal.SIG_IGN)
        try:
            self.failed(PYTHON + ["raise SystemExit(19)"], "default SIGCHLD")
            self.assertIsNone(self.commands["test"]["exit_code"])
            self.assertEqual(signal.getsignal(signal.SIGCHLD), signal.SIG_IGN)
        finally:
            signal.signal(signal.SIGCHLD, before)

    def test_launch_error(self):
        self.failed([str(self.out / "absent")], "No such file")
        self.assertIsNone(self.commands["test"]["exit_code"])

    def test_leader_ignores_termination(self):
        self.failed(PYTHON + [HOLD, "hold"], "timed out", 1)
        self.assertEqual(self.commands["test"]["exit_code"], -signal.SIGKILL)
        self.check_worker()

    def check_worker(self):
        pid = int((self.out / "worker").read_text())
        self.assertFalse(Path(f"/proc/{pid}").exists())
        self.assertIn(b"worker entered", (self.out / "test.log").read_bytes())

    def test_detached_child_outlives_zero_exit(self):
        launch = """
import subprocess, sys, time
from pathlib import Path
subprocess.Popen(sys.argv[1:])
while not Path("worker").exists():
    time.sleep(0.01)
"""
        self.failed(PYTHON + [launch, *PYTHON, HOLD, "detach"], "left child processes")
        self.assertEqual(self.commands["test"]["exit_code"], 0)
        self.check_worker()

    def test_nested_sessions_are_reaped_past_an_already_exited_leader(self):
        launch = """
import os, signal, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
for depth in range(4):
    if os.fork():
        if depth:
            os.wait()
        break
    os.setsid()
    Path(str(depth)).write_text(str(os.getpid()))
else:
    print("deepest entered", flush=True)
    time.sleep(60)
while not Path("3").exists():
    time.sleep(0.01)
"""
        self.failed(PYTHON + [launch], "left child processes")
        for depth in range(4):
            pid = int((self.out / str(depth)).read_text())
            self.assertFalse(Path(f"/proc/{pid}").exists())

    def test_input_pipe_keeps_default_command_ownership(self):
        with PROCESS["supervised"](PYTHON + ["import sys; print(sys.stdin.read())"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE) as (process, signals):
            stdout, _ = process.communicate(b"received", timeout=3)
        self.assertEqual(stdout, b"received\n")
        self.assertEqual((process.returncode, signals), (0, []))
        self.assertFalse(PROCESS["has_children"]())

    def test_timeout_below_make(self):
        (self.out / "hold.py").write_text(HOLD)
        (self.out / "Makefile").write_text(f"all:\n\t{sys.executable} -I -S -B hold.py hold\n")
        self.failed(["/usr/bin/make", "-j1"], "timed out", 1)
        self.check_worker()

    def test_signal_is_latched_and_handlers_restored(self):
        before = signal.getsignal(signal.SIGTERM)
        with PROCESS["supervised"](PYTHON + ["import time; time.sleep(60)"], cwd=self.out) as (process, signals):
            os.kill(os.getpid(), signal.SIGTERM)
            self.assertEqual(signals, [signal.SIGTERM])
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)
        self.assertIsNotNone(process.returncode)
        self.assertFalse(PROCESS["has_children"]())

    def test_never_adopts_an_existing_child(self):
        with subprocess.Popen(PYTHON + ["import time; time.sleep(60)"]) as other:
            try:
                with self.assertRaisesRegex(RuntimeError, "exclusive child ownership"):
                    with PROCESS["supervised"](["/usr/bin/true"]):
                        self.fail("unexpected shared owner")
                self.assertIsNone(other.poll())
            finally:
                other.kill()


if __name__ == "__main__":
    unittest.main()
