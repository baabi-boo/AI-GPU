# SPDX-License-Identifier: Apache-2.0
"""Run the actual signed matrix archive and its host checker without a model."""

from array import array
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
RUN = runpy.run_path(str(ROOT / "sw/common/dxa_process.py"))["run_logged"]
BUILDER = ROOT / "sw/tools/dxa_int8_gemm/build.py"
CHECKER = ROOT / "hw/dv/hbm_de/test_dxa_int8_gemm.py"


class DepthReferenceTests(unittest.TestCase):
    def test_wide_reduction_matches_scalar_products_at_every_slice(self):
        depth = runpy.run_path(str(CHECKER.with_name("dxa_int8_depth.py")))
        a, b = (array("b", buf) for buf in depth["operands"]())
        self.assertEqual((depth["K"], len(a), len(b)), (1041, 4164, 4164))
        slices = []
        for begin in range(0, 1041, 16):
            partial = tuple(sum(a[1041*i + t] * b[4*t + j] for t in range(begin, min(1041, begin + 16)))
                            for i in range(4) for j in range(4))
            self.assertEqual(partial, depth["expected"](begin // 16))
            slices.append(partial)
        self.assertEqual(len(set(slices)), 66)
        dense = [sum(terms) for terms in zip(*slices, strict=True)]
        self.assertEqual(len(set(dense)), 16)
        self.assertTrue(min(dense) < 0 < max(dense))
        self.assertTrue(all(2 ** 24 < abs(cell) < 2 ** 31 and cell % 2 for cell in dense))


class MatrixHostTests(unittest.TestCase):
    def run_tool(self, label, expected, *args):
        log = self.work / (label + ".log")
        status, error = RUN([sys.executable, "-I", "-S", "-B", *map(str, args)],
                            cwd=self.work, output=log, timeout=120)
        self.assertEqual((status, error), (expected, None), log.read_text()[-1500:])

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="dxa-host-")
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name).resolve()
        self.tool = self.work / "dxa-int8-gemm"
        self.run_tool("build", 0, BUILDER, "--output", self.tool)

    def test_host_oracle_exercises_the_built_archive(self):
        out = self.work / "host"
        self.run_tool("host", 0, CHECKER, "--tool", self.tool, "--out", out, "--host-only")
        report = json.loads((out / "receipt.json").read_bytes())
        self.assertEqual((report["scope"], report["outcome"], report["model_starts"]), ("host-only", "passed", 0))
        self.assertEqual(report["tool_sha256"], hashlib.sha256(self.tool.read_bytes()).hexdigest())
        self.assertGreaterEqual(len(report["differential"]), 100)
        # Audit fingerprints apply only to the deterministic test inputs.
        expected = {
            (4, 16, 8): "ab52d5310fb9c8247e2533dc1e03dc77f2ac05a576c8355507b5688da3ffa971",
            (8, 32, 8): "2eac225feb82a99973018581b4391e28dfced7e56fb8ac5b49fe46b1b0c641e3",
            (7, 19, 5): "46f1e491255eb50b85e97bdac40cb2604684a8c4742909e16e208b027d14698f",
        }
        seen = set()
        for row in report["differential"]:
            shape = row["m"], row["k"], row["n"]
            if shape in expected and row["seed"] == 246:
                self.assertEqual(row["sha256"], expected[shape])
                seen.add(shape)
        self.assertEqual(seen, expected.keys())
        for category in ("sum_preserving", "envelope_bits", "payload_bits", "record_order", "dense_endian"):
            self.assertGreater(report["mutations"][category], 0)
        self.assertIn("closed stdout", report["publication_controls"])

    def test_missing_model_cannot_become_an_arithmetic_success(self):
        out = self.work / "missing"
        self.run_tool("missing", 1, CHECKER, "--tool", self.tool, "--out", out,
                      "--model", self.work / "absent/dxa-cold-kpair-sim")
        report = json.loads((out / "receipt.json").read_bytes())
        self.assertEqual((report["outcome"], report["model_starts"]), ("failed", 0))
        self.assertIn("Supply a compatible dxa-cold-kpair-sim ELF", report["error"])

    def test_single_build_demo_cannot_claim_a_host_only_or_incomplete_run(self):
        out = self.work / "demo"
        self.run_tool("no-demo", 2, CHECKER, "--tool", self.tool, "--out", out, "--host-only", "--demo-p248")
        self.assertIn("--demo-p248 requires --model", (self.work / "no-demo.log").read_text())
        self.assertFalse(out.exists())
        # Exercise only the demo's additional admission checks. The full
        # model gate independently audits each workload, transfer and cell.
        check = runpy.run_path(str(CHECKER))["_check_demo"]
        identity = dict(source_head="a" * 40, source_tree="b" * 40)
        model = dict(identity, options=["--second-source-windows", "--second-read-failure",
                                        "--second-source-error-revoke"])
        trials = [dict(expected_exit=0, injection_pair=None) for _ in range(6)]
        trials += [dict(expected_exit=2, injection_pair=pair) for pair in (4, 2)]
        report = dict(harness=dict(identity, scripts_dirty=False), client_build=dict(identity, dirty=False),
                      model=model, workloads=trials, direct=[{}] * 3, model_starts=23)
        check(report)
        for change in (dict(workloads=trials[:-1]), dict(workloads=trials[:-1] + trials[:1]),
                       dict(model_starts=22), dict(direct=[]), dict(model=dict(model, options=model["options"][:-1])),
                       dict(harness=dict(identity, scripts_dirty=True)), dict(client_build=dict(identity, dirty=True)),
                       dict(model=dict(model, source_tree="c" * 40)), dict(model=dict(model, source_head="c" * 40))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check(report | change)


if __name__ == "__main__":
    unittest.main()
