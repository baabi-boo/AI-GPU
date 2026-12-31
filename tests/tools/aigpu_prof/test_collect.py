# SPDX-License-Identifier: Apache-2.0
from dataclasses import replace
from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_pmu import STAMP, MEMORY, _core, text
from tools.aigpu_prof import ProfileError
from tools.aigpu_prof.charts import Axis, balance, roofline
from tools.aigpu_prof.collector import Build, Request, _environment, _run, matching_stamps
from tools.aigpu_prof.pmu import Source, capture
from tools.aigpu_prof.report import html_report
from tools.aigpu_prof.roofline import Work


class Collector(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_options(self):
        def joined(first=STAMP, second=STAMP):
            return b"\n".join((first, second, b"-L/tmp -lvortex", b""))

        cfg = matching_stamps(STAMP, joined())
        self.assertEqual(cfg.cores, 2)
        for line in (
            joined(first=STAMP.replace(b"THREADS=8", b"THREADS=1")),
            joined(second=STAMP.replace(b"PERF_ENABLE", b"MISSING")),
            joined(first=STAMP + b" -DVX_CFG_OTHER=1"),
            joined(second=STAMP + b" -UVX_PROFILE"),
            joined().replace(b"-lvortex", b"-lother"),
            joined() + b"extra\n",
        ):
            with self.subTest(line=line), self.assertRaises(ProfileError):
                matching_stamps(STAMP, line)

    def test_request_preconditions(self):
        first = Request(Build(self.root, "demo"), self.root / "new", (0, 1), ("-n", "16"))
        first.validate()
        self.assertEqual(first.label, "demo -n 16")
        for invalid in (
            replace(first, modes=(1, 1)), replace(first, directory=self.root),
            replace(first, modes=(2,)), replace(first, arguments=("invalid\n",)),
            replace(first, data=(Path("kernel.vxbin"),)), replace(first, data=(Path("a"), Path("b/a"))),
            replace(first, detail=0), replace(first, timeout=3601), replace(first, timeout=True),
            replace(first, work=Work(10, 64)), replace(first, modes=()),
        ):
            with self.assertRaises(ProfileError):
                invalid.validate()
        for name in ("../demo", "../", "app/subprogram", "a\nb"):
            with self.assertRaises(ProfileError):
                Build(self.root, name).validate()

    def test_environment(self):
        with patch.dict(os.environ, {"VORTEX_DRIVER": "xrt", "VORTEX_PROFILING": "4",
                                     "VORTEX_STALE": "1", "LD_LIBRARY_PATH": "/other"}):
            env = _environment(Build(self.root, "demo"), 11, 61)
        self.assertNotIn("VORTEX_STALE", env)
        self.assertEqual(env["VORTEX_DRIVER"], "simx")
        self.assertEqual(env["LD_LIBRARY_PATH"], str(self.root / "sw/runtime"))
        self.assertEqual(env["VORTEX_PROFILING"], "11")
        self.assertEqual(env["VORTEX_CP_POLL_TIMEOUT_S"], "30")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux-only process ownership")
    def test_child_lifecycle(self):
        def run(code, name="log", timeout=15):
            return _run((sys.executable, "-I", "-S", "-c", code), dict(os.environ),
                        self.root, self.root / name, timeout)
        ns = run('import sys; print("application"); print("notes", file=sys.stderr)')
        self.assertGreater(ns, 0)
        self.assertEqual(set((self.root / "log").read_text().splitlines()), {"application", "notes"})
        with self.assertRaisesRegex(ProfileError, "exited with 9"):
            run("raise SystemExit(9)", "failure")
        with patch("tools.aigpu_prof.collector.LOG_LIMIT", 10), self.assertRaisesRegex(ProfileError, "log limit"):
            run("print('a' * 10000)", "large")
        with self.assertRaisesRegex(ProfileError, "timed out"):
            run("import time; time.sleep(60)", "slow", 1)
        self.assertGreater(run("pass", "later"), 0)

    def test_artwork(self):
        stamp = self.root / "runtime.stamp"
        stamp.write_bytes(STAMP)
        core = self.root / "core.log"
        mem = self.root / "mem.log"
        core.write_bytes(text(_core()))
        mem.write_bytes(text([*MEMORY, _core()[-1]]))
        profile = capture([Source(1, core, stamp), Source(7, mem, stamp)], workload="two cores",
                          driver="simx", work=Work(2560, 64, 32, 16))
        self.assertIn("2 operations per byte", roofline(profile))
        self.assertIn("Core 1", balance(profile))
        self.assertEqual(html_report(profile).count(b"<svg "), 2)
        axis = Axis.covering((1/8, 256), 20, 260)
        self.assertEqual(axis.project(1), axis.point(0))
        self.assertLess(axis.project(2), axis.project(8))
        self.assertLessEqual(len(list(axis.ticks(6))), 7)
        self.assertEqual(list(Axis(-4, 3, 0, 100).ticks(2))[0][1], "0.0625")


if __name__ == "__main__":
    unittest.main()
