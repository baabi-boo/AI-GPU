# SPDX-License-Identifier: Apache-2.0
"""No external tools or real build cleanup: test the CLI's preflight boundary."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("wave15_overlap_runner", Path(__file__).with_name("run_dv.py"))
dv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dv)
HEADERS = ("VX_config.vh", "VX_types.vh")


class ConfigOverlapTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.build = self.base / "build"
        self.out = self.base / "out"

    def config(self, dest, links=None):
        dest.mkdir(parents=True, exist_ok=True)
        for name in HEADERS:
            p = dest / name
            if links and name in links:
                p.symlink_to(os.path.relpath(links[name], p.parent))
            else:
                p.write_text("// generated test header " + name + "\n")
        return dest

    def argv(self, config, flags, target):
        args = ["run_dv.py", "--build-dir", str(self.build), "--out-dir", str(self.out), "--test", target, *flags]
        return args if config is None else [*args, "--config-dir", str(config)]

    def rejected(self, config, flags=("--sim-only",), target="noc_router", reason="simulation cleanup root"):
        before = [(config / n).read_bytes() for n in HEADERS]
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(sys, "argv", self.argv(config, flags, target)))
            err = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            out = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            for obj, method in [(dv, "_resolve_verilator"), (dv, "run_lint"), (dv, "run_sim"),
                                (dv.shutil, "rmtree"), (dv.subprocess, "run"), (dv.subprocess, "Popen"),
                                (Path, "mkdir"), (Path, "write_text")]:
                stack.enter_context(patch.object(obj, method, side_effect=AssertionError(f"unexpected {method}")))
            with self.assertRaises(SystemExit) as failure:
                dv.main()
            self.assertEqual(failure.exception.code, 2)
            self.assertIn("--config-dir", err.getvalue())
            self.assertIn(reason, err.getvalue())
            self.assertEqual(out.getvalue(), "")
        self.assertEqual([(config / n).read_bytes() for n in HEADERS], before)
        self.assertFalse(self.out.exists())

    def accepted(self, config, flag="--sim-only", target="noc_router", clean=True):
        flags = [flag, "--clean"] if clean else [flag]
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(sys, "argv", self.argv(config, flags, target)))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stack.enter_context(patch.object(dv, "_resolve_verilator", return_value="mock"))
            for obj, method in [(dv.shutil, "rmtree"), (dv.subprocess, "run"), (dv.subprocess, "Popen")]:
                stack.enter_context(patch.object(obj, method, side_effect=AssertionError(f"unexpected {method}")))
            stack.enter_context(patch.object(Path, "mkdir"))
            stack.enter_context(patch.object(Path, "write_text"))
            lint = stack.enter_context(patch.object(dv, "run_lint", return_value={"returncode": 0}))
            sim = stack.enter_context(patch.object(dv, "run_sim", return_value={"returncode": 0, "verdict": "PASS"}))
            self.assertEqual(dv.main(), 0)
            requested, other = (lint, sim) if flag == "--lint-only" else (sim, lint)
            requested.assert_called_once()
            other.assert_not_called()
            self.assertEqual(requested.call_args.kwargs["config_dir"],
                             config.resolve(strict=True) if config is not None else dv.BUILD_CFG_HW)

    def test_equal_and_nested_on_stale_and_forced_clean(self):
        root = self.build / "noc_router"
        for config in [self.config(root), self.config(root / "configure" / "hw")]:
            for flags in [("--sim-only",), ("--sim-only", "--clean")]:
                with self.subTest(config=config, flags=flags):
                    self.rejected(config, flags)
        # The guard must not condition safety on today's binary timestamp.
        (root / "sim_noc_router").write_text("fixture; never executed")
        self.rejected(root)

    def test_last_selected_target_vetoes_all_before_even_lint(self):
        last = list(dv.SIM_TARGETS)[-1]
        self.assertNotEqual(last, list(dv.SIM_TARGETS)[0])
        config = self.config(self.build / last / "configure" / "hw")
        for flags in [(), ("--sim-only",), ("--lint-only", "--sim-only", "--clean")]:
            with self.subTest(flags=flags):
                self.rejected(config, flags, "all", reason=last)

    def test_each_external_header_symlink_into_cleanup_is_vetoed(self):
        backing = self.config(self.build / "noc_router" / "actual")
        for name in HEADERS:
            with self.subTest(header=name):
                config = self.config(self.base / ("external " + name), {name: backing / name})
                self.rejected(config)

    def test_header_chain_through_cleanup_to_external_file_is_vetoed(self):
        external = self.config(self.base / "external")
        middle = self.build / "noc_router" / "intermediate link"
        middle.parent.mkdir(parents=True)
        middle.symlink_to(os.path.relpath(external / HEADERS[0], middle.parent))
        config = self.config(self.base / "via intermediate", {HEADERS[0]: middle})
        self.assertEqual((config / HEADERS[0]).resolve(strict=True), external / HEADERS[0])
        self.rejected(config)

    def test_directory_aliases_and_cleanup_aliases(self):
        physical_build = self.base / "physical build"
        root = physical_build / "noc_router"
        config = self.config(root / "hw")
        self.build.symlink_to(physical_build, target_is_directory=True)
        external_alias = self.base / "external directory alias"
        external_alias.symlink_to(config, target_is_directory=True)
        self.rejected(external_alias)
        safe = self.config(self.base / "safe data")
        inside_link = root / "configuration alias"
        inside_link.symlink_to(safe, target_is_directory=True)
        outer = self.base / "outer alias"
        outer.symlink_to(inside_link, target_is_directory=True)
        self.rejected(outer)

    def test_selected_target_itself_is_directory_alias(self):
        backing = self.base / "real target"
        config = self.config(backing / "hw")
        self.build.mkdir()
        (self.build / "noc_router").symlink_to(backing, target_is_directory=True)
        self.rejected(config)

    def test_only_selected_sim_roots_are_destructive(self):
        # Same string prefix is not containment; ancestor of a target is not its child.
        for dest in [self.build / "noc_router_backup", self.build, self.build / "noc_mesh" / "hw"]:
            with self.subTest(dest=dest):
                self.accepted(self.config(dest))
        actually_nested = self.config(self.build / "noc_router" / "hw")
        self.accepted(actually_nested, flag="--lint-only")

    def test_disjoint_directory_and_header_aliases_work(self):
        backing = self.config(self.base / "real inputs")
        config = self.config(self.base / "external links", {n: backing / n for n in HEADERS})
        alias = self.base / "configuration alias"
        alias.symlink_to(config, target_is_directory=True)
        self.accepted(alias)
        self.accepted(alias, flag="--lint-only")

    def test_legacy_default_is_not_validated_but_explicit_same_value_is(self):
        nested = self.config(self.build / "noc_router" / "config")
        with patch.object(dv, "BUILD_CFG_HW", nested):
            with patch.object(dv, "_generated_config_dir", side_effect=AssertionError("validated default")), \
                    patch.object(dv, "_reject_config_cleanup_overlap", side_effect=AssertionError("guarded default")):
                self.accepted(None)
            self.rejected(nested)

    def test_unresolvable_cleanup_root_fails_closed(self):
        config = self.config(self.base / "outside")
        real_resolve = Path.resolve
        def deny_target(path, *args, **kwargs):
            if path == self.build / "noc_router":
                raise PermissionError("unreadable cleanup root")
            return real_resolve(path, *args, **kwargs)
        with patch.object(Path, "resolve", deny_target):
            self.rejected(config, reason="unreadable cleanup root")


if __name__ == "__main__":
    unittest.main()
