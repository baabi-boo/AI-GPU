# SPDX-License-Identifier: Apache-2.0
"""Bundle admission, package replay and CLI integration."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from aigpu_cc import ArithmeticFault, Builder, InvalidIR, Tensor, dumps
from aigpu_cc.artifacts import read_inputs, run_bundle, verify_run
from aigpu_cc.bundle import Bundle, read_file
from aigpu_cc.cli import main
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.passes import CapacityError
from aigpu_cc.program import Options


def graph():
    b = Builder("classifier")
    x = b.input("x", (2, 3), "i8")
    w = b.input("model.w", (3, 4), "i8", "column")
    y = b.op("matmul", x, w, name="product")
    result = b.op("requantize", y, shift=1, name="logits")
    return b.finish(result, y)


class ArtifactTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.bundle = Bundle.build(graph(), Options("reference"))
        self.source = self.bundle.source
        self.input_dir = self.root / "inputs"
        self.input_dir.mkdir()
        (self.input_dir / "x.bin").write_bytes(bytes(range(6)))
        (self.input_dir / "model.w.bin").write_bytes(bytes([3])*12)
        self.inputs = read_inputs(self.source, self.input_dir)

    def test_bundle_hash_and_recompile(self):
        encoded = self.bundle.encode()
        loaded = Bundle.decode(encoded, expected_sha256=self.bundle.digest())
        self.assertEqual(loaded, self.bundle)
        self.assertEqual(loaded.encode(), encoded)
        with self.assertRaisesRegex(InvalidIR, "supplied digest"):
            Bundle.decode(encoded, expected_sha256="0"*64)
        with self.assertRaises(InvalidIR):
            Bundle.decode(encoded.replace(b'"reference"', b'"other"'))
        for mutate in (
            lambda r: r["graph"].update(name="different"),
            lambda r: r["plan"]["memory"]["allocations"][1].update(offset=0),
            lambda r: r["plan"]["steps"][0].update(placement="dxa"),
            lambda r: r["plan"]["options"].update(runtime="extra"),
            lambda r: r["plan"]["options"]["limits"].update(max_elements=False),
            lambda r: r["plan"]["options"].pop("storage"),
            lambda r: r["plan"].update(calls=False),
            lambda r: r["plan"]["options"].update(host_ops="bad"),
        ):
            record = json.loads(encoded)
            del record["sha256"]
            mutate(record)
            record["sha256"] = hashlib.sha256(encode_json(record)).hexdigest()
            with self.assertRaises(InvalidIR):
                Bundle.decode(encode_json(record))

    def test_pins_and_new_only_writes(self):
        path = self.root / "plan.json"
        self.bundle.write(path)
        with self.assertRaises(FileExistsError):
            self.bundle.write(path)
        self.assertEqual(Bundle.read(path).digest(), self.bundle.digest())
        alias = self.root / "alias"
        alias.symlink_to(path)
        with self.assertRaises(InvalidIR):
            Bundle.read(alias)
        with self.assertRaises(InvalidIR):
            read_file(path, limit=1)
        with self.assertRaises(CapacityError):
            read_inputs(self.source, self.input_dir, limit=17)
        with self.assertRaises(InvalidIR):
            (self.input_dir / "x.bin").write_bytes(bytes(5))
            read_inputs(self.source, self.input_dir)

    def test_run_verification_and_tampering(self):
        directory = self.root / "run"
        execution = run_bundle(self.bundle, self.inputs, directory)
        self.assertEqual(execution.outputs["logits"].data, bytes([4]*4 + [18]*4))
        result = verify_run(self.bundle, self.inputs, directory)
        self.assertEqual(result.bytes_compared, 40)
        self.assertEqual(result.calls, 0)
        with self.assertRaises(FileExistsError):
            run_bundle(self.bundle, self.inputs, directory)
        wrong = {**self.inputs, "x": Tensor.splat(self.source.types["x"], 7)}
        with self.assertRaisesRegex(InvalidIR, "header"):
            verify_run(self.bundle, wrong, directory)
        out = directory / "outputs"
        original = (out / "report.json").read_bytes()
        for mutate in (
            lambda r: r.update(outcome="failed"),
            lambda r: r["execution"].update(calls=[{}]),
            lambda r: r["execution"]["traces"].pop(),
            lambda r: r["execution"]["traces"][0].update(elapsed_ns=-1),
            lambda r: r["execution"]["traces"][0].update(result_sha256="00"),
            lambda r: r["execution"]["traces"][0].update(placement="dxa"),
            lambda r: r["execution"].update(identity={}),
        ):
            record = json.loads(original)
            mutate(record)
            (out / "report.json").write_bytes(encode_json(record))
            with self.assertRaises(InvalidIR):
                verify_run(self.bundle, self.inputs, directory)
        (out / "report.json").write_bytes(original)
        (out / "logits.bin").write_bytes(bytes(8))
        with self.assertRaisesRegex(InvalidIR, "recomputed graph"):
            verify_run(self.bundle, self.inputs, directory)
        (directory / "failure.json").touch()
        with self.assertRaisesRegex(InvalidIR, "failure marker"):
            verify_run(self.bundle, self.inputs, directory)

    def test_no_partial_publication(self):
        b = Builder()
        x = b.input("x", (2,), "i8")
        y = b.op("neg", x)
        z = b.op("square", x)
        failed = Bundle.build(b.finish(y, z), Options("reference"))
        directory = self.root / "run"
        with self.assertRaises(ArithmeticFault):
            run_bundle(failed, {x: Tensor.splat(b.type(x), 120)}, directory)
        self.assertFalse((directory / "outputs").exists())
        self.assertTrue((directory / "failure.json").is_file())

    def cli(self, *argv, status=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = main([str(v) for v in argv])
        self.assertEqual(result, status, err.getvalue())
        return out.getvalue() if status == 0 else err.getvalue()

    def test_cli(self):
        graph_file = self.root / "graph.json"
        graph_file.write_bytes(dumps(self.source))
        plan = self.root / "plan"
        summary = json.loads(self.cli("compile", graph_file, "--target", "reference", "-o", plan))
        self.assertEqual(summary["bundle_sha256"], self.bundle.digest())
        self.assertIn("tensor.func", self.cli("inspect", plan, "--format", "source"))
        self.assertIn("matmul", self.cli("inspect", plan, "--format", "scheduled"))
        self.assertEqual(json.loads(self.cli("inspect", plan)), summary)
        self.assertEqual(json.loads(self.cli("inspect", plan, "--format", "plan"))["pairs"], 0)
        pin = ("--sha256", summary["bundle_sha256"])
        run = self.root / "results"
        result = json.loads(self.cli("run", plan, *pin, "--inputs", self.input_dir, "-o", run))
        self.assertEqual(result["model_starts"], 0)
        verified = json.loads(self.cli("verify", plan, *pin, "--inputs", self.input_dir, "--run", run))
        self.assertEqual(verified["bytes_compared"], 40)
        device = self.root / "device"
        compiled = self.cli("compile", graph_file, "--target", "dxa", "--authorize-host", "requantize",
                            "--encoding", "tail", "--order", "greedy", "--max-pairs", 2,
                            "--preserve-inputs", "-o", device)
        self.assertEqual(json.loads(compiled)["model_starts"], 1)
        self.assertIn("require --client", self.cli("run", device, "--inputs", self.input_dir,
                                                   "-o", self.root / "unused", status=1))
        self.assertIn("transport options", self.cli("compile", graph_file, "--target", "reference",
                                                    "--encoding", "stored", "-o", device, status=1))
        with self.assertRaises(SystemExit):
            self.cli("compile", graph_file, "--target", "reference", "--target", "dxa", "-o", plan)
        proc = subprocess.run([sys.executable, "-m", "aigpu_cc", "inspect", str(plan), *pin],
                              capture_output=True, timeout=20, check=True)
        self.assertEqual(json.loads(proc.stdout), summary)


if __name__ == "__main__":
    unittest.main()
