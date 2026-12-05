# SPDX-License-Identifier: Apache-2.0
"""Exercise real run_dv command construction without running Verilator."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("wave15_dv_runner", Path(__file__).with_name("run_dv.py"))
dv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dv)


class BuildCaptured(Exception):
    pass


class ConfigDirTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = self.root / "generated headers"
        self.config.mkdir()
        for name in ("VX_config.vh", "VX_types.vh"):
            (self.config / name).write_text("// generated test header\n")
        self.out = self.root / "results"
        self.build = self.root / "build"

    def args(self, mode, *extra):
        return ["run_dv.py", mode, "--test", "noc_router", "--build-dir", str(self.build),
                "--out-dir", str(self.out), *extra]

    def capture_call(self, mode, *extra):
        with patch.object(sys, "argv", self.args(mode, *extra)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            if mode == "--lint-only":
                stub = subprocess.CompletedProcess([], 75, "", "")
                with patch.object(dv.subprocess, "run", return_value=stub) as called:
                    self.assertEqual(dv.main(), 75)
            else:
                with patch.object(dv.subprocess, "Popen", side_effect=BuildCaptured) as called:
                    with self.assertRaises(BuildCaptured):
                        dv.main()
            self.assertEqual(called.call_count, 1)
            return called.call_args

    def capture(self, mode, *extra):
        return self.capture_call(mode, *extra).args[0]

    def test_driver_override_is_consumed_by_argv_not_child_environment(self):
        driver = str(self.root / "selected compiler")
        parent = {"VERILATOR_BIN": driver, "VERILATOR_ROOT": "tool fixture",
                  "MAKEFLAGS": "-j8", "PATH": "path fixture"}
        for mode in ("--lint-only", "--sim-only"):
            with self.subTest(mode=mode), patch.dict(os.environ, parent, clear=True):
                called = self.capture_call(mode)
                self.assertEqual(called.args[0][0], driver)
                expected = {key: value for key, value in parent.items() if key != "VERILATOR_BIN"}
                if mode == "--sim-only":
                    expected.pop("MAKEFLAGS")
                self.assertEqual(dict(called.kwargs.get("env", os.environ)), expected)
                self.assertEqual(dict(os.environ), parent)

    def test_explicit_relative_directory_both_modes(self):
        old_cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, old_cwd)
        for mode in ("--lint-only", "--sim-only"):
            with self.subTest(mode=mode):
                cmd = self.capture(mode, "--config-dir", self.config.name)
                flags = [arg for arg in cmd if arg.startswith("-I")]
                self.assertEqual(flags[0], f"-I{self.config}")
                self.assertEqual(flags.count(f"-I{self.config}"), 1)
                self.assertNotIn(f"-I{dv.BUILD_CFG_HW}", cmd)
                self.assertIn("--assert", cmd)
                self.assertIn("-DASSERTIONS", cmd)

    def test_omission_retains_legacy_argv_and_does_not_prevalidate_default(self):
        with patch.object(dv, "_generated_config_dir", side_effect=AssertionError("unexpected default validation")):
            for mode in ("--lint-only", "--sim-only"):
                with self.subTest(mode=mode):
                    cmd = self.capture(mode)
                    self.assertEqual(next(a for a in cmd if a.startswith("-I")), f"-I{dv.BUILD_CFG_HW}")

    def test_explicit_option_replaces_only_one_argument(self):
        for mode in ("--lint-only", "--sim-only"):
            with self.subTest(mode=mode):
                before = self.capture(mode)
                after = self.capture(mode, "--config-dir", str(self.config))
                self.assertEqual(before.count(f"-I{dv.BUILD_CFG_HW}"), 1)
                self.assertEqual(after, [f"-I{self.config}" if x == f"-I{dv.BUILD_CFG_HW}" else x for x in before])

    def assert_invalid(self, value):
        for mode in ("--lint-only", "--sim-only"):
            with self.subTest(mode=mode, value=value), \
                    patch.object(sys, "argv", self.args(mode, "--clean", "--config-dir", str(value))), \
                    patch.object(dv, "_resolve_verilator", side_effect=AssertionError("tool selected")), \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                with self.assertRaises(SystemExit) as cm:
                    dv.main()
                self.assertEqual(cm.exception.code, 2)
                self.assertIn("--config-dir", err.getvalue())
                self.assertFalse(self.out.exists())
                self.assertFalse(self.build.exists())

    def test_absent_path_file_and_explicit_empty_argument_are_invalid(self):
        for value in (self.root / "absent", self.config / "VX_types.vh", ""):
            self.assert_invalid(value)

    def test_incomplete_header_pair_is_invalid(self):
        for name in ("VX_config.vh", "VX_types.vh"):
            with self.subTest(name=name):
                p = self.config / name
                p.unlink()
                self.assert_invalid(self.config)
                p.write_text("// restored fixture\n")

    def test_empty_or_nonfile_header_is_invalid(self):
        h = self.config / "VX_types.vh"
        h.write_bytes(b"")
        self.assert_invalid(self.config)
        h.unlink()
        h.mkdir()
        self.assert_invalid(self.config)


if __name__ == "__main__":
    unittest.main()
