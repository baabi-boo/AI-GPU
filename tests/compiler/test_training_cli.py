# SPDX-License-Identifier: Apache-2.0
"""End-to-end training commands with a real reference target."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import training as tr
from aigpu_cc.ir import loads
from aigpu_cc.training.cli import main
from test_training_factor_simx import command, example


class Commands(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.program, self.batch = example(self.root)
        self.snapshot = self.root / "initial"
        self.state = command(self.root, "init", "--checkpoint", self.root / "weights", "-o", self.snapshot)
        self.run_dir = self.root / "run"
        self.common = ["--target", "reference", "--state", self.snapshot, "--count", 2,
                       "--batch", self.root / "batch", "--windows", "--min-loss-drop", .05]

    def assert_failure(self, reason, *args, expected=1):
        result = io.StringIO()
        argv = [args[0], str(self.root / "graph.json"), "--recipe", str(self.root / "recipe.json")]
        with redirect_stderr(result), redirect_stdout(result):
            code = main([*argv, *map(str, args[1:])])
        self.assertEqual(code, expected, result.getvalue())
        self.assertIn(reason, result.getvalue())
        return result.getvalue()

    def test_compile_and_replay(self):
        plan = command(self.root, "plan")
        path = self.root / "joint.json"
        self.assertEqual(plan, command(self.root, "emit", "-o", path))
        self.assertEqual(loads(path.read_bytes()), self.program.graph)
        self.assertEqual(plan["state_bytes"], 60)
        status = command(self.root, "status", "--state", self.snapshot,
                         "--state-sha256", self.state["state_sha256"])
        self.assertEqual(self.state, status)
        result = command(self.root, "run", *self.common, "-o", self.run_dir)
        self.assertEqual(result["progress"]["updates"], 2)
        self.assertEqual(len(result["windows"]), 2)
        self.assertEqual(command(self.root, "verify", *self.common, "--run", self.run_dir,
                                 "--sha256", result["training_sha256"]), result)
        self.assertTrue(result["verdict"]["passed"])
        self.assert_failure("pinned", "verify", *self.common, "--run", self.run_dir, "--sha256", "bad")

    def test_exports_and_statistics(self):
        command(self.root, "run", *self.common, "-o", self.run_dir)
        final = self.run_dir / "final"
        frozen = self.root / "inference.json"
        result = command(self.root, "freeze", "--state", final, "--result", "logits", "-o", frozen)
        self.assertEqual(result["inputs"], ["x"])
        learned = command(self.root, "export", "--state", final, "--masters", "-o", self.root / "trained")
        self.assertEqual(set(learned["weights"]), {"w"})
        changes = command(self.root, "changes", "--state", self.snapshot, "--other", final, "--optimizer")
        self.assertEqual(len(changes["changes"]), 3)
        self.assertGreater(changes["changes"][0]["l2"], 0.)
        combined = command(self.root, "average", "--state", self.snapshot, "--state", final,
                           "--coefficient", 1., "--coefficient", .5, "-o", self.root / "averaged")
        self.assertEqual(combined["clock"]["steps"], 0)
        self.assertEqual(len(combined["sources"]), 2)

    def test_raw_and_dataset(self):
        data = self.root / "raw"
        data.mkdir()
        for name, tensor in self.batch.items():
            (data / f"{name}.bin").write_bytes(tensor.data)
        others = ["--target", "reference", "--state", self.snapshot, "--count", 2]
        by_rows = command(self.root, "run", *others, "--dataset", self.root / "batch",
                          "--tail", "wrap", "-o", self.run_dir)
        raw = command(self.root, "run", *others, "--raw-batch", data, "-o", self.root / "raw-run")
        self.assertEqual(raw["final_sha256"], by_rows["final_sha256"])
        self.assertNotEqual(raw["training_sha256"], by_rows["training_sha256"])
        self.assertEqual(by_rows["progress"]["complete_windows"], 2)

    def test_criteria_failure_retains_measurements(self):
        report = self.assert_failure("below 3", "run", *self.common, "-o", self.run_dir,
                                     "--min-updates", 3, expected=3)
        parsed = json.loads(report)
        self.assertFalse(parsed["verdict"]["passed"])
        restored = tr.State.read(self.program, self.run_dir / "final")
        self.assertEqual(restored.digest, parsed["final_sha256"])

    def test_rejected_options(self):
        for reason, options in (
            ("require --dataset", ["--seed", 0]),
            ("require --dataset", ["--data-limit", 500]),
            ("only native", ["--compare"]),
            ("native options", ["--module", self.root]),
            ("aggregate work", ["--max-work", 2]),
        ):
            with self.subTest(options=options):
                self.assert_failure(reason, "run", *self.common, "-o", self.run_dir, *options)
        self.assertFalse(self.run_dir.exists())
        self.assert_failure("requires --module", "run", "--target", "simx-rv64", "--state",
                            self.snapshot, "--batch", self.root / "batch", "-o", self.run_dir)
        self.assert_failure("aggregate checkpoint", "average", "--state", self.snapshot,
                            "--total-bytes", 1, "-o", self.run_dir)
