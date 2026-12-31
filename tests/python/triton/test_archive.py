# SPDX-License-Identifier: Apache-2.0
"""Archive revalidation and source-driven CLI with named safetensors results."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import aigpu_triton as gpu
from aigpu_triton.cli import main
from aigpu_cc import DType, InvalidIR, Tensor, TensorType
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.ir import loads
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_sdk.weights import open_weights
from test_examples import grid, matmul, product, saxpy


def invoke(*args, code=0):
    stdout = StringIO()
    stderr = StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = main(list(map(str, args)))
    if status != code:
        raise AssertionError((code, status, stderr.getvalue(), stdout.getvalue()))
    if status:
        return stderr.getvalue()
    return decode_json(stdout.getvalue())


class Storage(unittest.TestCase):
    def test_exact_recompile(self):
        args, _ = product()
        original = matmul.compile(grid, *args)
        archive = gpu.Archive(original)
        data = archive.encode()
        restored = gpu.Archive.decode(data, expected_sha256=archive.digest())
        self.assertEqual(restored, archive)
        self.assertEqual(restored.variant.describe(), original.describe())
        with self.assertRaisesRegex(InvalidIR, "supplied digest"):
            gpu.Archive.decode(data, expected_sha256="a"*64)
        with self.assertRaisesRegex(InvalidIR, "programs"):
            gpu.Archive.decode(data, limits=gpu.Limits(programs=1))
        for location in ("tensor_ir", "specialization", "source", "signature"):
            record = decode_json(data)
            body = record["content"]
            if location == "tensor_ir":
                body[location]["name"] = "other"
            elif location == "specialization":
                body[location]["effects"][0]["active_stride"] = 1
            elif location == "signature":
                body[location]["constexpr"]["BK"] = 8
            else:
                body[location]["code"] = body[location]["code"].replace("tl.relu(acc)", "acc")
            with self.assertRaisesRegex(InvalidIR, "integrity"):
                gpu.Archive.decode(encode_json(record))
            record["sha256"] = hashlib.sha256(encode_json(body)).hexdigest()
            with self.assertRaisesRegex(InvalidIR, "recompilation"):
                gpu.Archive.decode(encode_json(record))

    def test_constant_device_types(self):
        kernel = gpu.from_source("""
            def main(dst, shape: tl.constexpr, dtype: tl.constexpr, enabled: tl.constexpr=True):
                if enabled:
                    tl.store(dst + tl.arange(0, shape[0]), tl.zeros(shape, dtype))
        """)
        recipe = gpu.Recipe(gpu.Grid(1), {"dst": TensorType((3,), "bf16")},
                            {"shape": [3], "dtype": DType.BF16})
        copied = gpu.Recipe.parse(decode_json(encode_json(recipe.describe())))
        self.assertEqual(recipe, copied)
        instance = copied.specialize(kernel)
        self.assertEqual(instance.input_names, ())
        restored = gpu.Archive.decode(gpu.Archive(instance).encode())
        self.assertEqual(restored.variant.signature.meta["dtype"], DType.BF16)
        with TemporaryDirectory() as tmp:
            path = Path(tmp, "capture")
            self.assertEqual(gpu.feeds(instance, None), {})
            with self.assertRaisesRegex(InvalidIR, "no input"):
                gpu.feeds(instance, path)
            result = gpu.capture(instance, {}, path, launch=gpu.Reference())
            verified = gpu.verify(instance, {}, path, target="reference")
            self.assertEqual(verified.outputs["dst"].data, bytes(6))
            self.assertEqual(verified.digest(), result.digest())

    def test_compile_export_and_inspect(self):
        args, _ = product()
        variant = matmul.compile(grid, *args)
        recipe = gpu.Recipe.from_compilation(variant)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "program.py"
            spec = root / "program.json"
            target = root / "program.jit"
            exported = root / "program.ir"
            source.write_text(variant.source.code)
            spec.write_bytes(encode_json(recipe.describe()))
            summary = invoke("compile", source, spec, "-o", target)
            self.assertEqual(summary["kernel_key"], variant.key())
            self.assertIn("exists", invoke("compile", source, spec, "-o", target, code=1))
            inspected = invoke("inspect", target, "--sha256", summary["archive_sha256"])
            self.assertEqual(inspected, summary)
            self.assertEqual(invoke("inspect", target, "--format", "signature"), recipe.describe())
            self.assertEqual(invoke("inspect", target, "--format", "effects")["operations"]["matmul"], 2)
            self.assertEqual(invoke("export", target, "-o", exported), summary)
            self.assertEqual(loads(exported.read_bytes()), variant.graph)
            dxa = invoke("dxa", target, "--index", 0, "--program", 2, "--point", 0, 0,
                         "--limit", 1, "--base", "0x4000")
            self.assertTrue(dxa["element"]["address"] > 0x4000)
            self.assertEqual(dxa["active_bytes"], 3*16)
            self.assertTrue(dxa["truncated"])
            self.assertEqual(dxa["zero_bytes"], 5*16)
            plan = invoke("plan", target, "--wmma", "--producer-warps", 1,
                          "--warp-shape", "1x1", "--staging", "both")
            self.assertEqual(plan["backend"], "wmma")
            self.assertEqual(sum("dxa" in stage for stage in plan["stages"]), 4)
            self.assertIn("program", invoke("dxa", target, "--program", 99, code=1))
            run = subprocess.run([sys.executable, "-B", "-m", "aigpu_triton", "inspect", str(target),
                                  "--format", "ir"], capture_output=True, text=True, timeout=30, check=True)
            self.assertEqual(run.stdout.strip(), variant.text().strip())

    def test_host_capture(self):
        x = np.arange(13, dtype="f4")
        y = np.cos(x)
        instance = saxpy.compile(1, x, y, x, -1.0, len(x))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "saxpy.jit"
            feeds = root / "arguments"
            output = root / "capture"
            gpu.Archive(instance).write(archive)
            arguments = instance.inputs({"x": x, "y": y, "alpha": -1.0})
            write_checkpoint(feeds, arguments)
            self.assertIn("inputs", invoke("reference", archive, "-o", output, code=1))
            report = invoke("reference", archive, "--inputs", feeds, "-o", output)
            self.assertEqual(report["target"], "reference")
            verify = ("verify", archive, output, "--inputs", feeds, "--target", "reference")
            self.assertEqual(invoke(*verify, "--capture-sha256", report["capture_sha256"]), report)
            self.assertIn("supplied digest", invoke(*verify, "--capture-sha256", "0"*64, code=1))
            self.assertIn("performance", invoke(*verify, "--format", "profile", code=1))
            bad = dict(arguments, alpha=Tensor.from_array(1, dtype="fp32"))
            with self.assertRaisesRegex(InvalidIR, "inputs changed"):
                gpu.verify(instance, bad, output, target="reference")
            with open_weights(output / "outputs") as checkpoint:
                np.testing.assert_array_equal(checkpoint.array("result"), y-x)
                shard = output / "outputs" / checkpoint.shards[0]
            payload = bytearray(shard.read_bytes())
            payload[-1] ^= 1
            shard.write_bytes(payload)
            self.assertIn("outputs differ", invoke(*verify, code=1))
