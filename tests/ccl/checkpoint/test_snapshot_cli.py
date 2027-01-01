# SPDX-License-Identifier: Apache-2.0
"""Offline checkpoint commands and exit statuses against live owner files."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
import subprocess
import sys

import numpy as np

from aigpu_ccl.checkpoint.__main__ import main
import aigpu_ccl.managed as m
from managed_case import schema
from vault_case import Local


class Commands(Local):
    def setUp(self):
        super().setUp()
        self.start(2)
        values = {"x": np.arange(16, dtype="f4").reshape(4, 4)}
        plan = m.Placement.partition(schema(values), 2)
        self.save(plan, self.distribute(plan, values), label="initial")
        values["x"][3] += .001
        self.save(plan, self.distribute(plan, values), label="next", expected=1)
        self.a = self.vault.path
        self.b = self.path / "copy"

    def cli(self, *args, code=0, subprocess_mode=False):
        args = list(map(str, args))
        if subprocess_mode:
            env = {k: v for k, v in os.environ.items() if k not in {"AIGPU_CCL_LIBRARY", "AIGPU_DRM_LIB"}}
            run = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "aigpu_ccl.checkpoint", *args],
                                 env=env, capture_output=True, text=True, timeout=90)
            status, output, errors = run.returncode, run.stdout, run.stderr
        else:
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                try:
                    status = main(args)
                except SystemExit as exc:
                    status = exc.code
            output, errors = out.getvalue(), err.getvalue()
        self.assertEqual(status, code, (args, errors, output))
        if code in (0, 3):
            self.assertFalse(errors)
            return json.loads(output)
        self.assertTrue(errors)
        self.assertFalse(output)
        return errors

    def test_verify_and_branch(self):
        observed = self.cli("verify", self.a, "--label", "initial", "--generation", 2)
        self.assertEqual(observed["snapshot"]["number"], 1)
        self.assertEqual(observed["generation"], 2)
        self.assertEqual(observed["files"], 3)
        opts = ("--revision", 2, "--history", 2, "--retain", 5, "--bytes", 100000)
        plan = self.cli("plan", self.a, *opts)
        self.assertEqual(plan["policy"], {"entries": 5, "bytes": 100000})
        self.assertEqual(plan["files"], 6)
        self.assertEqual(plan["headroom"] + plan["bytes"], 100000)
        branch = self.cli("branch", self.a, self.b, *opts, subprocess_mode=True)
        self.assertNotEqual(branch["source"], branch["vault"])
        for key, value in plan.items():
            self.assertEqual(branch[key], value)
        result = self.cli("compare", self.a, self.b, "--label", "initial", "--other-label", "initial",
                          "--other-generation", 2, "--owners", 3, subprocess_mode=True)
        self.assertTrue(result["equal"] and result["passed"])
        self.assertEqual(result["other"], branch["vault"])
        self.assertEqual(len(result["reads"]), 3)

    def test_diagnostics(self):
        compare = ("compare", self.a, self.a, "--revision", 1, "--other-revision", 2)
        failure = self.cli(*compare, "--samples", 2, code=3)
        self.assertEqual(failure["failures"], 4)
        self.assertEqual(len(failure["fields"][0]["samples"]), 2)
        self.assertFalse(failure["passed"])
        for parameter, value in (("--absolute", .002), ("--relative", .001), ("--ulps", 2000)):
            passed = self.cli(*compare, "--numeric", parameter, value, "--signed-zero", "--equal-nan")
            self.assertFalse(passed["equal"])
            self.assertTrue(passed["passed"])
        self.cli(*compare, "--numeric", "--absolute", .002, "--exact", "x", code=3)
        self.cli(*compare, "--numeric", "--exact", "x", "--exact", "x", code=1)
        self.cli(*compare, "--numeric", "--absolute", "nan", code=1)
        self.cli(*compare, "--numeric", "--relative", "1e-999", code=2)
        self.cli(*compare, "--numeric", "--absolute", "0e-999", code=3)
        self.cli(*compare, "--arrays", 1, code=1)
        self.cli(*compare, "--equal-nan", code=2)
        self.cli(*compare, "--signed-zero", code=2)
        self.cli(*compare, "--absolute", 0, code=2)

    def test_failures(self):
        self.cli("verify", self.a, "--generation", 1, code=1)
        self.cli("verify", self.a, "--label", "absent", code=1)
        self.cli("verify", self.a, "--revision", 1, "--label", "initial", code=2)
        self.cli("plan", self.a, "--history", 3, code=1)
        self.cli("branch", self.a, self.b, "--bytes", 1, code=1)
        self.assertFalse(self.b.exists())
