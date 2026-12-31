# SPDX-License-Identifier: Apache-2.0
"""File-based search requests, external safetensors, and offline CLI validation."""

import contextlib
import io
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_triton import tuning as t
from aigpu_triton.tuning import cli
from test_tuning_simx import command, design_files


def failed(*args, status=1):
    standard = io.StringIO()
    error = io.StringIO()
    with contextlib.redirect_stdout(standard), contextlib.redirect_stderr(error):
        observed = cli.main(list(map(str, args)))
    if observed != status:
        raise AssertionError(f"exit {observed}, expected {status}, {error.getvalue()}")
    return error.getvalue() if status == 1 else decode_json(standard.getvalue())


class Offline(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        source, request, self.campaign = design_files(self.root)
        self.files = (source, request)
        self.checkpoint = ("--inputs", self.root / "input-0", "--expected", self.root / "expected-0")

    def test_specializations(self):
        selection = command("plan", *self.files, "--case-count", 2)
        self.assertTrue(selection["ready"])
        self.assertEqual(selection["reservation"]["invocations"], 8)
        first = command("explain", *self.files, "0")
        self.assertEqual(first["forecast"], selection["forecasts"][0])
        second = command("explain", *self.files, "1", "--format", "kernel")
        self.assertIn("operations", second)
        native = command("explain", *self.files, 0, "--format", "plan")
        self.assertEqual(len(native["stages"]), len(first["stages"]))
        self.assertIn("index", failed("explain", *self.files, 20))
        self.assertIn("count", failed("plan", *self.files, "--case-count", 0))
        # The request names a local source. Equivalent absolute and relative
        # spellings must derive the same key, including in campaign documents.
        with contextlib.chdir(self.root):
            actual = t.read_design(self.files[0].name, self.files[1])
        self.assertEqual(selection["design_sha256"], actual.digest())
        p = subprocess.run(
            [sys.executable, "-m", "aigpu_triton.tuning", "plan", *map(str, self.files)],
            capture_output=True, timeout=60, check=True,
        )
        self.assertEqual(decode_json(p.stdout)["design_sha256"], actual.digest())

    def test_frozen_and_expected(self):
        report = command("preflight", *self.files, *self.checkpoint)
        self.assertEqual(report["selection"]["case_count"], 1)
        expected = report["comparisons"][1]["cases"][0]["supplied"]
        self.assertEqual(expected["elements"], 13)
        self.assertEqual(expected["different_bits"], 0)
        output = self.root / "calibration"
        data = command("pack", *self.files, *self.checkpoint, "-o", output)
        frozen = ("--calibration", output, "--calibration-sha256", data["calibration_sha256"])
        actual = command("preflight", *self.files, *frozen)
        self.assertEqual(actual, report)
        self.assertEqual(data["corpus_sha256"], actual["corpus_sha256"])
        self.assertIn("digest", failed("preflight", *self.files, *frozen[:-1], "0"*64))
        self.assertIn("requires", failed("preflight", *self.files, *frozen[2:]))
        self.assertIn("contains", failed("preflight", *self.files, *frozen, *self.checkpoint[2:]))
        self.assertIn("exists", failed("pack", *self.files, *self.checkpoint, "-o", output))
        self.assertIn("inputs", failed("preflight", *self.files))
        # The second workload uses the same shape but another alpha.
        mixed = self.checkpoint[:2] + ("--expected", self.root / "expected-1")
        mismatch = failed("preflight", *self.files, *mixed, status=3)
        self.assertEqual(mismatch["phase"], "baseline vs supplied")
        self.assertEqual(mismatch["outcome"], "mismatch")
        self.assertEqual(mismatch["comparisons"][0]["unacceptable"], 12)

    def test_named_cases(self):
        path = self.root / "cases.json"
        rows = [
            {"name": "first", "inputs": "input-0", "weight": 2},
            {"name": "second", "inputs": "input-0", "expected": "expected-0"},
        ]
        path.write_bytes(encode_json(rows))
        report = command("preflight", *self.files, "--cases", path)
        self.assertEqual(report["selection"]["case_count"], 2)
        self.assertEqual(report["corpus"]["cases"][0]["weight"], 2)
        self.assertIn("inside", failed("preflight", *self.files, "--cases", path, *self.checkpoint[2:]))
        rows[1]["inputs"] = "input-1"
        path.write_bytes(encode_json(rows))
        self.assertIn("key", failed("preflight", *self.files, "--cases", path))
        rows[0]["inputs"] = 0
        path.write_bytes(encode_json(rows))
        self.assertIn("path", failed("preflight", *self.files, "--cases", path))
        path.write_bytes(encode_json({"duplicate": []}))
        self.assertIn("list", failed("preflight", *self.files, "--cases", path))

    def test_multiple_jobs(self):
        result = command("campaign-plan", self.campaign, "--preflight")
        self.assertEqual(len(result["preflight_sha256"]), 2)
        self.assertEqual(result["reserved"]["invocations"], 8)
        self.assertIn("storage", result["campaign"])
        document = decode_json(self.campaign.read_bytes())
        first = document["jobs"][0]
        pack = self.root / "frozen"
        receipt = command("pack", *self.files, *self.checkpoint, "-o", pack)
        first.pop("cases")
        first.update(calibration=pack.name, calibration_sha256=receipt["calibration_sha256"])
        self.campaign.write_bytes(encode_json(document))
        again = command("campaign-plan", self.campaign, "--preflight")
        self.assertEqual(again, result)
        document["quota"]["corpus_bytes"] = result["reserved"]["corpus_bytes"] - 1
        self.campaign.write_bytes(encode_json(document))
        self.assertIn("remaining", failed("campaign-plan", self.campaign))
        document["quota"] = {"builds": 1}
        self.campaign.write_bytes(encode_json(document))
        self.assertIn("builds", failed("campaign-plan", self.campaign))
        first["cases"] = []
        self.campaign.write_bytes(encode_json(document))
        self.assertIn("archive", failed("campaign-plan", self.campaign))

    def test_malformed_files(self):
        source, request = self.files
        original = decode_json(request.read_bytes())
        for field, value in (("type", False), ("grids", []), ("format", "future")):
            request.write_bytes(encode_json({**original, field: value}))
            self.assertIn("aigpu-tune", failed("plan", source, request))
        request.write_bytes(encode_json(original))
        marker = self.root / "marker"
        source.write_text(f"open({str(marker)!r}, 'w')\n\ndef fn(x): pass\n")
        self.assertIn("function", failed("plan", source, request))
        self.assertFalse(marker.exists())
        self.assertIn("not exist", failed("inventory", self.root / "unknown"))
        self.assertFalse((self.root / "unknown").exists())
        store = t.Store(self.root / "store")
        result = command("inventory", store.directory)
        self.assertEqual(result, {"entries": [], "nbytes": 0})
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.parser().parse_args(["plan", "a", "b", "--case-count", "2", "--case-count", "1"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.parser().parse_args(["preflight", "a", "b", "--inputs", "q", "--calibration", "x"])
