# SPDX-License-Identifier: Apache-2.0
"""Exercise the package lifecycle through the adapter and training commands."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import Tensor, adapters as a
from aigpu_cc.adapters.cli import main
from aigpu_cc.frontend import read_checkpoint, write_checkpoint
from aigpu_cc.ir import dumps, loads
from aigpu_cc.training.cli import main as train
from test_adapters_simx import example


def command(case, *args, expected=0, entry=main):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stderr(err), redirect_stdout(out):
        code = entry(list(map(str, args)))
    case.assertEqual(code, expected, err.getvalue()+out.getvalue()[:1000])
    return err.getvalue() if expected == 1 else json.loads(out.getvalue())


class Lifecycle(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan, self.bank, self.data, self.program = example()
        self.source = self.root / "source.json"
        self.source.write_bytes(dumps(self.plan.source))
        self.recipe = self.root / "recipe.json"
        self.recipe.write_bytes(self.plan.recipe.dumps())
        self.base, self.batch = self.root / "base", self.root / "batch"
        write_checkpoint(self.base, self.plan.base)
        write_checkpoint(self.batch, self.data)
        self.common = [self.source, "--recipe", self.recipe, "--base", self.base]
        self.folder = self.root / "input"
        self.package = a.Package(self.bank)
        self.package.write(self.folder)

    def test_create(self):
        output = self.root / "choice.json"
        data = command(self, "discover", self.source)
        self.assertEqual([i["weight"] for i in data["projections"]], ["base"])
        spec = command(self, "select", self.source, "--rank", 1, "--precision", "base", "-o", output)
        self.assertEqual(spec, json.loads(self.recipe.read_bytes()))
        plan = command(self, "plan", *self.common)
        self.assertEqual(plan["plan_sha256"], self.plan.digest)
        record = command(self, "init", *self.common, "--seed", 4, "-o", self.root / "start")
        self.assertEqual(record["bank_sha256"], self.plan.initialize(seed=4).digest)
        self.assertEqual(a.Package.read(self.root / "start").digest, record["package_sha256"])
        self.assertIn("rank", command(self, "select", self.source, "--rank", 3, "-o", output, expected=1))
        self.assertIn("eligible", command(self, "select", self.source, "--rank", 1, "--target", "x",
                                          "-o", output, expected=1))

    def test_members(self):
        status = command(self, "status", self.folder, "--sha256", self.package.digest)
        self.assertEqual(status["bank_sha256"], self.bank.digest)
        for key, graph in (("source", self.plan.source), ("training", self.plan.training),
                           ("inference", self.plan.inference), ("materialize", self.plan.merge),
                           ("frozen", self.plan.original), ("merged", self.bank.merge_reference()),
                           ("specialized", self.bank.inference_graph())):
            output = self.root / f"out-{key}.json"
            record = command(self, "emit", self.folder, "--member", key, "-o", output)
            self.assertEqual(record["member"], key)
            self.assertEqual(graph, loads(output.read_bytes()))
        for key in ("base", "recipe", "keys", "factors"):
            command(self, "emit", self.folder, "--member", key, "-o", self.root / ("out-"+key))
        self.assertEqual(a.Recipe.loads((self.root / "out-recipe").read_bytes()), self.plan.recipe)
        result = command(self, "pack", *self.common, "--factors", self.root / "out-factors",
                         "--bank-sha256", self.bank.digest, "-o", self.root / "repacked")
        self.assertEqual(result["package_sha256"], self.package.digest)
        mapping = ["--mapping", self.root / "out-keys"]
        command(self, "export", self.folder, *mapping, "-o", self.root / "named")
        result = command(self, "import", *self.common, *mapping, "--named", self.root / "named",
                         "-o", self.root / "imported")
        self.assertEqual(result["package_sha256"], self.package.digest)

    def test_resume_and_equivalence_gate(self):
        prepared = self.root / "training"
        record = command(self, "prepare", self.folder, "--loss", "loss", "--method", "sgd",
                         "--rate", .25, "--low-precision-products", "-o", prepared)
        self.assertEqual(record["program_sha256"], self.program.digest)
        args = [prepared / "forward.json", "--recipe", prepared / "optimizer.json",
                "--state", prepared / "initial", "--batch", self.batch, "--count", 2, "--target", "reference"]
        stats = command(self, "run", *args, "-o", self.root / "segment", entry=train)
        final = self.root / "tuned"
        result = command(self, "recover", self.folder, "--optimizer", prepared / "optimizer.json",
                         "--state", self.root / "segment" / "final", "--state-sha256", stats["final_sha256"],
                         "-o", final)
        self.assertEqual(result["clock"]["steps"], 2)
        self.assertNotEqual(result["bank_sha256"], self.bank.digest)
        model = self.root / "deployed.json"
        comparison = ["audit", final, "--batch", self.batch, "--deploy", model]
        self.assertFalse(command(self, *comparison, expected=3)["passed"])
        self.assertFalse(model.exists())
        passed = command(self, *comparison, "--atol", .001)
        self.assertTrue(passed["passed"])
        self.assertFalse(passed["exact"])
        self.assertEqual(loads(model.read_bytes()), a.Package.read(final).bank.merge_reference())

    def test_dropout_stream(self):
        recipe = self.root / "drop.json"
        command(self, "select", self.source, "--rank", 1, "--dropout", .25, "-o", recipe)
        folder = self.root / "dropped"
        command(self, "init", self.source, "--recipe", recipe, "--base", self.base, "-o", folder)
        plan = a.Package.read(folder).plan
        path = self.root / "stream"
        command(self, "batch", folder, "--batch", self.batch, "--seed", 44, "--attempt", 5, "-o", path)
        args = read_checkpoint(plan.training.specialize(plan.initialize().values), path)
        self.assertEqual(args, plan.batch(self.data, seed=44, attempt=5))
        self.assertIn("mask", command(self, "batch", folder, "--batch", self.batch,
                                      "-o", self.root / "bad", expected=1))

    def test_fit(self):
        tuned = self.root / "projection"
        write_checkpoint(tuned, {"base": Tensor.from_array([[2., 0.], [0., 0.]], dtype="bf16")})
        result = command(self, "fit", *self.common, "--batch", self.batch, "--tuned", tuned,
                         "--byte-limit", 8, "-o", self.root / "fit")
        self.assertEqual(result["fit"]["selection"]["ranks"], {"base": 1})
        diag = command(self, "calibrate", self.folder, "--batch", self.batch)
        self.assertEqual(result["calibration"], diag)
        self.assertLess(result["fit"]["rmse"], .002)

    def test_mixing(self):
        args = ["mix", "--package", self.folder, "--package", self.folder,
                "--coefficient", .5, "--coefficient", .5]
        for mode in ("parallel", "materialized", "compress"):
            result = command(self, *args, "--form", mode, "-o", self.root / mode)
            self.assertEqual(result["package_sha256"], a.Package.read(self.root / mode).digest)
        combined = self.root / "frozen.json"
        command(self, *args, "--form", "blend", "-o", combined)
        self.assertEqual(loads(combined.read_bytes()), self.plan.original)
        self.assertIn("coefficient", command(self, *args[:-2], "--form", "blend", "-o", combined, expected=1))

    def test_invalid_configurations(self):
        record = self.root / "optimizer.json"
        record.write_bytes(self.program.recipe.dumps())
        for message, args in (
            ("optimizer", ["prepare", self.folder, "--optimizer", record, "--rate", .1]),
            ("--loss", ["prepare", self.folder]),
            ("--batch", ["batch", self.folder]),
            ("projection", ["fit", *self.common, "--tuned", self.batch]),
        ):
            with self.subTest(operation=args[0]):
                error = command(self, *args, "-o", self.root / "out", expected=1)
                self.assertIn(message, error)
                self.assertFalse((self.root / "out").exists())
        self.assertIn("work", command(self, "audit", self.folder, "--batch", self.batch,
                                      "--audit-work", 1, expected=1))
