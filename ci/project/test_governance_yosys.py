# SPDX-License-Identifier: Apache-2.0
"""Negative governance Yosys tests and tiny synthetic releases for runner fixtures."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

import governance_env
import governance_yosys as yosys


BINARY = b"#!/bin/sh\nexit 97\n"
DATA = b"synthetic simcells data\n"
ROWS = [["simcells.v", len(DATA), hashlib.sha256(DATA).hexdigest()]]
PIN = {
    "toolchain_revision": "1" * 40, "archive_sha256": "2" * 64, "version": "synthetic Yosys",
    "sha256": hashlib.sha256(BINARY).hexdigest(), "size_bytes": len(BINARY),
    "data_files": 1, "data_size_bytes": len(DATA),
    "data_sha256": hashlib.sha256(json.dumps(ROWS, separators=(",", ":")).encode()).hexdigest(),
}


def copy_validator(script):
    """Copy the actual validator, using a test-only pin in the tiny Git fixture."""
    shutil.copyfile(Path(yosys.__file__), script.with_name("governance_yosys.py"))
    script.with_name("governance_yosys_release.py").write_text("PIN = " + repr(PIN) + "\n")


def add_records(report, path, *, pin):
    report["schema_version"] = 2
    report["environment"][yosys.VARIABLE] = path
    report["yosys_selection"] = dict(yosys.expected(path), **pin)
    report.setdefault("probes", {})["w15_yosys"] = True
    for command in report["commands"]:
        if command.get("name") and command["name"] != "create-venv":
            command["environment"][yosys.VARIABLE] = path
    proof = (f"1. Executing Verilog-2005 frontend: {Path(path).parent}/../share/yosys/simcells.v\n"
             "2. Executing SLANG frontend.\nBuild succeeded: 0 errors, 0 warnings\n"
             "Found and reported 0 problems.\nImport proof for assert: $5y when 1'1.\n"
             "SAT proof finished - no model found: SUCCESS!\n")
    for (name, argv), (code, stdout, stderr) in zip(yosys.commands(path), (
            (0, pin["version"] + "\n", ""), (0, proof, ""), (1, "", yosys.MISSING_ASSERT)), strict=True):
        report["commands"].append({"name": name, "argv": argv, "cwd": report["output_dir"],
            "environment": deepcopy(report["environment"]), "timed_out": False,
            "returncode": code, "stdout": stdout, "stderr": stderr})


def prepare_workspace(base, receipt):
    binary = base / "fixture-yosys/bin/yosys"
    data = base / "fixture-yosys/share/yosys/simcells.v"
    binary.parent.mkdir(parents=True)
    data.parent.mkdir(parents=True)
    binary.write_bytes(BINARY)
    binary.chmod(0o700)
    data.write_bytes(DATA)
    receipt["output_dir"] = str(base)
    add_records(receipt, str(binary), pin=PIN)


class GovernanceYosysTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="governance-yosys-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.output = self.root / "prepare"
        self.output.mkdir()
        self.binary = self.root / "fixture-yosys/bin/yosys"
        self.data = self.root / "fixture-yosys/share/yosys"
        prepare_workspace(self.root, {"environment": {}, "commands": []})
        self.environment = governance_env.clean_environment("/usr/bin/python3", self.output)
        self.environment[yosys.VARIABLE] = str(self.binary)
        self.report = {"environment": self.environment, "commands": [], "probes": {}, "output_dir": str(self.output)}

    def prepare(self):
        governance_env.yosys_probes(self.report, self.output, self.environment)

    def test_missing_path_missing_file_and_wrong_binary_block_before_execution(self):
        with mock.patch.object(governance_env, "command", side_effect=AssertionError("unexpected execution")):
            for value in (None, "", "relative/bin/yosys", str(self.root / "absent/bin/yosys"),
                          str(self.binary), str(self.root) + "/other/../bin/yosys"):
                with self.subTest(value=value), self.assertRaises((OSError, ValueError)):
                    self.environment[yosys.VARIABLE] = value
                    self.prepare()
        self.assertEqual(self.report["commands"], [])
        self.assertNotIn("w15_yosys", self.report["probes"])

    def test_canonical_path_and_exact_resource_inventory_are_required(self):
        with mock.patch.object(yosys, "PIN", PIN):
            yosys.live_identity(str(self.binary))
            alias = self.root / "alias"
            alias.symlink_to(self.binary.parents[1])
            with self.assertRaisesRegex(ValueError, "symlink"):
                yosys.live_identity(str(alias / "bin/yosys"))
            extra = self.data / "extra"
            extra.write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "data inventory"):
                yosys.live_identity(str(self.binary))
            extra.unlink()
            payload = self.data / "simcells.v"
            payload.rename(self.root / "external")
            with self.assertRaisesRegex(ValueError, "data inventory"):
                yosys.live_identity(str(self.binary))
            payload.symlink_to(self.root / "external")
            with self.assertRaisesRegex(ValueError, "unsafe"):
                yosys.live_identity(str(self.binary))

    def test_empty_proof_with_correct_version_and_missing_assertion_message_is_insufficient(self):
        # Trust only this synthetic release in this test. A matching binary
        # digest, exit code and expected negative diagnostic must still fail
        # if the positive SAT result is absent.
        body = (b'#!/bin/sh\ncase "$1" in\n'
                b'  -V) echo "synthetic Yosys" ;;\n'
                b"  -q) printf '%s' '" + yosys.MISSING_ASSERT.encode() + b"' >&2; exit 1 ;;\n"
                b'  *) echo "SUCCESS!" ;;\nesac\n')
        self.binary.write_bytes(body)
        pin = dict(PIN, size_bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
        with mock.patch.object(yosys, "PIN", pin), self.assertRaisesRegex(ValueError, "did not prove"):
            self.prepare()
        self.assertEqual([row["returncode"] for row in self.report["commands"]], [0, 0, 1])
        self.assertNotIn("w15_yosys", self.report["probes"])


if __name__ == "__main__":
    unittest.main()
