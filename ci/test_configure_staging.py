# SPDX-License-Identifier: Apache-2.0
"""Real build description staging with a small stand-in for header generation."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class BuildDescriptions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="configure staging ")
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.source = self.base / "source"
        self.source.mkdir()
        self.build = self.base / "separate build"
        for item in ("configure", "VERSION"):
            shutil.copy2(ROOT / item, self.source)
        for item in ("VX_config", "VX_types", "vortex_opae"):
            self.write(item + ".toml", "")
        self.write("ci/gen_config.py", "#!/bin/bash\nexit 0\n", executable=True)
        self.write("ci/testcases/general.yaml", "name: example\n")
        self.write("ci/testcases/group/first.yaml", "name: grouped\n")

    def write(self, name, contents, *, executable=False):
        path = self.source / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(contents)
        if executable:
            path.chmod(0o755)
        return path

    def run_configure(self, *, cwd=None, xlen=64, expect_success=True):
        path = self.build if cwd is None else cwd
        path.mkdir(exist_ok=True, parents=True)
        env = {"PATH": str(Path(sys.executable).parent) + os.pathsep + os.defpath,
               "HOME": str(self.base), "LC_ALL": "C", "PYTHONDONTWRITEBYTECODE": "1", "PWD": str(path)}
        result = subprocess.run(
            [str(self.source / "configure"), "--xlen=" + str(xlen), "--osversion=ubuntu/focal",
             "--tooldir=" + str(self.base / "tools & libraries")],
            cwd=path, env=env, check=False, text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode == 0, expect_success, result.stderr)
        return path

    def test_file_selection_and_permissions(self):
        self.write("Makefile", "all:\n")
        self.write("ci/tool.py", "#!/usr/bin/python3\n", executable=True)
        self.write("ci/internal/other.py", "raise Exception\n")
        self.write("perf/input.dat", "data\n")
        self.write("hw/unit/extra.mk", "X=1\n")
        self.write("sw/space in directory/unit.mk", "Y=1\n")
        self.write("sim/path/source.cpp", "")
        self.write("tests/new/.ignored.mk", "")
        self.write("tests/new/Makefile", "all: hello\n")
        self.write("third_party/name/Makefile", "")
        self.write("doc/Makefile", "")
        target = self.run_configure()
        for path in ("Makefile", "ci/tool.py", "perf/input.dat", "ci/testcases/general.yaml",
                     "ci/testcases/group/first.yaml", "hw/unit/extra.mk", "sw/space in directory/unit.mk",
                     "tests/new/Makefile"):
            self.assertEqual((self.source / path).read_bytes(), (target / path).read_bytes())
            self.assertEqual(stat.S_IMODE((self.source / path).stat().st_mode),
                             stat.S_IMODE((target / path).stat().st_mode))
        for path in ("ci/internal", "sim/path/source.cpp", "tests/new/.ignored.mk", "third_party", "doc"):
            self.assertFalse((target / path).exists())

    def test_template_expansion_incremental_copy_and_literal_paths(self):
        self.write("ci/launch.in", "#!/bin/bash\n# @XLEN@ @TOOLDIR@ @BUILDDIR@ @VORTEX_HOME@\n")
        fragment = self.write("tests/box/unit.mk", "value := first\n")
        target = self.run_configure()
        script = target / "ci/launch"
        self.assertTrue(os.access(script, os.X_OK))
        self.assertEqual(script.read_text(),
                         f"#!/bin/bash\n# 64 {self.base / 'tools & libraries'} {target} {self.source}\n")
        copied = target / "tests/box/unit.mk"
        self.assertEqual(fragment.stat().st_mtime_ns, copied.stat().st_mtime_ns)
        before = script.stat().st_mtime_ns, copied.stat().st_mtime_ns
        self.run_configure()
        self.assertEqual(before, (script.stat().st_mtime_ns, copied.stat().st_mtime_ns))
        self.write("tests/box/unit.mk", "value := second\n")
        self.run_configure(xlen=32)
        self.assertIn("# 32 ", script.read_text())
        self.assertEqual(copied.read_text(), "value := second\n")

    def test_in_tree_templates_and_nested_build(self):
        self.write("sim/model/config.in", "width @XLEN@\n")
        original = self.write("sim/model/Makefile", "U=1\n")
        identity = original.stat().st_ino, original.stat().st_mtime_ns
        self.run_configure(cwd=self.source)
        self.assertEqual(identity, (original.stat().st_ino, original.stat().st_mtime_ns))
        self.assertEqual((self.source / "sim/model/config").read_text(), "width 64\n")
        nested = self.source / "tests/app/build"
        self.run_configure(cwd=nested)
        self.run_configure(cwd=nested)
        self.assertTrue((nested / "sim/model/Makefile").is_file())
        self.assertFalse((nested / "tests/app/build").exists())

    def test_newer_in_tree_outputs_cannot_replace_another_profile(self):
        for relative in ("config.mk", "sim/model/Makefile", "ci/tool"):
            self.write(relative + ".in", "target=@XLEN@\n")
        self.run_configure(xlen=64)
        self.run_configure(xlen=32, cwd=self.source)
        for relative in ("config.mk", "sim/model/Makefile", "ci/tool"):
            item = self.source / relative
            self.assertEqual(item.read_text(), "target=32\n")
            newer = max(item.stat().st_mtime_ns, (self.build / relative).stat().st_mtime_ns) + 5_000_000_000
            os.utime(item, ns=(newer, newer))
        self.run_configure(xlen=64)
        for relative in ("config.mk", "sim/model/Makefile", "ci/tool"):
            self.assertEqual((self.build / relative).read_text(), "target=64\n")

    def test_logical_alias_for_a_nested_build_is_pruned(self):
        self.write("Makefile.in", "target=@BUILDDIR@\n")
        self.write("sim/path/Makefile", "all:\n")
        nested = self.source / "tests/app/build"
        nested.mkdir(parents=True)
        alias = self.base / "shortcut"
        alias.symlink_to(nested, target_is_directory=True)
        self.run_configure(cwd=alias)
        self.run_configure(cwd=alias)
        self.assertEqual((alias / "Makefile").read_text(), f"target={alias}\n")
        self.assertTrue((alias / "sim/path/Makefile").is_file())
        self.assertFalse((nested / "tests/app/build").exists())

    def test_inaccessible_destination_stops_configuration(self):
        self.write("sw/module/Makefile", "all:\n")
        self.build.mkdir()
        (self.build / "sw").write_text("not a directory")
        self.run_configure(expect_success=False)
        self.assertFalse((self.build / "hw").exists())


if __name__ == "__main__":
    unittest.main()
