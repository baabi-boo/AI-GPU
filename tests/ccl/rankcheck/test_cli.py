# SPDX-License-Identifier: Apache-2.0
"""Real CLI roundtrips, including offline audit without either runtime library."""

from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
import os
import subprocess
import sys

from aigpu_ccl import rankbench as b
from aigpu_ccl.rankcheck.__main__ import main
from paired_case import POLICY, SMALL, STUDY, Work


class Command(Work):
    def setUp(self):
        super().setUp()
        self.study = self.root / "spec.json"
        self.study.write_text(b.serialize(SMALL))
        self.config = self.root / "paired.json"
        self.config.write_text('{"pairs":1,"epoch":33,"first":"proposed"}')
        self.flags = ("--protocol", self.config)
        self.plan = ("plan", self.study, self.sessions)

    def cli(self, *argv, code=0, external=False, offline=False):
        args = list(map(str, argv))
        if external:
            env = os.environ.copy()
            if offline:
                for key in ("AIGPU_DRM_LIB", "AIGPU_CCL_LIBRARY"):
                    env.pop(key, None)
            result = subprocess.run([sys.executable, "-B", "-W", "error", "-m",
                                     "aigpu_ccl.rankcheck", *args],
                                    env=env, text=True, capture_output=True, timeout=360)
            status, out, err = result.returncode, result.stdout, result.stderr
        else:
            output, errors = StringIO(), StringIO()
            with redirect_stdout(output), redirect_stderr(errors):
                try:
                    status = main(args)
                except SystemExit as error:
                    status = error.code
            out, err = output.getvalue(), errors.getvalue()
        self.assertEqual(status, code, (argv, out, err))
        if code:
            self.assertFalse(out)
            self.assertTrue(err)
            return err
        self.assertFalse(err)
        return json.loads(out)

    def test_job_and_pinned_restart(self):
        planned = self.cli(*self.plan, *self.flags)
        result = self.cli("run", self.study, self.sessions, self.output, *self.flags, external=True)
        self.assertEqual(planned, json.loads((self.output / "plan.json").read_text()))
        self.assertTrue(result["passed"])
        rerun = self.cli("audit", self.output, self.sessions, external=True, offline=True)
        self.assertEqual(rerun, result)
        self.cli("audit", self.output, self.sessions, "--expected", "", code=1)
        branch = self.output / "000-proposed"
        observed = json.loads((self.output / "000-proposed.json").read_text())["cursor"]
        identity = observed["boundary"]
        retry = ("--source", branch, "--generation", observed["generation"],
                 "--revision", observed["revision"], "--updates", observed["updates"],
                 "--state", identity["state"], "--answers", identity["answers"])
        advanced = self.cli(*self.plan, *retry)
        self.assertEqual(advanced["origin"]["entry"]["number"], 1)
        self.assertEqual(advanced["origin"]["boundary"], identity)
        self.assertEqual(advanced["envelope"]["baseline"][-1]["updates"], 2)
        self.cli(*self.plan, *retry[:-2], code=2)
        self.cli(*self.plan, *retry, "--revision", 7, code=1)

    def test_validation(self):
        for flag in ("--revision", "--updates", "--answers", "--state", "--generation"):
            self.cli(*self.plan, flag, 1, code=2)
        self.cli(*self.plan, "--source", self.root, code=2)
        self.cli(*self.plan, "--source", self.root, "--generation", 5, code=2)
        for spec in ('{"warmups":0,"warmups":3}', '{"warmup":1}', '{"first":0}', '[]', '{}!'):
            self.config.write_text(spec)
            self.cli(*self.plan, *self.flags, code=1)
        self.config.write_bytes(b" " * 65537)
        self.cli(*self.plan, *self.flags, code=1)
        self.cli("run", self.study, self.sessions, self.output, code=1, external=True, offline=True)
        self.assertFalse(self.output.exists())

    def test_policy(self):
        self.study.write_text(b.serialize(STUDY))
        policy = self.root / "policy.json"
        policy.write_text(POLICY.json())
        report = self.cli(*self.plan, "--policy", policy, *self.flags)
        self.assertEqual(report["advice"]["policy"], json.loads(POLICY.json()))
        self.assertTrue(report["advice"]["phases"][0]["changed"])
        self.assertEqual(report["envelope"]["slots"][0]["epoch"], 33)
        self.assertEqual(report["envelope"]["slots"][0]["side"], "proposed")
        self.assertFalse(self.output.exists())
