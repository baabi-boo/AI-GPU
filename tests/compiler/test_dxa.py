# SPDX-License-Identifier: Apache-2.0
"""DXA partitioning, packet admission and host-only transport controls."""

from dataclasses import replace
import hashlib
import itertools
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, InvalidIR, Tensor
from aigpu_cc.artifacts import run_bundle, verify_run
from aigpu_cc.bundle import Bundle
from aigpu_cc.codegen import (
    Assembly, DXAClient, DXAPolicy, DeviceError, Matrix, Panels, execute_product, lower_product,
    panels, tile_matrix,
)
from aigpu_cc.codegen.dxa import Identity, _wait_client, verify_receipt
from aigpu_cc.passes import CapacityError
from aigpu_cc.program import Options, compile_graph
from aigpu_cc.reference import evaluate


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def scalar_product(pair):
    shape = pair.launch.shape
    left = memoryview(pair.left).cast("b")
    right = memoryview(pair.right).cast("b")
    output = bytearray()
    for i in range(shape.m):
        for j in range(shape.n):
            dot = sum(left[i * shape.k + p] * right[p * shape.n + j] for p in range(shape.k))
            output.extend(dot.to_bytes(4, "little", signed=True))
    return bytes(output)


def bindings(graph):
    rng = np.random.default_rng(901)
    return {arg.name: Tensor.from_array(rng.integers(-128, 128, arg.type.shape), arg.type)
            for arg in graph.inputs}


def projection(*, with_bias=True):
    b = Builder()
    a = b.input("a", (5, 17), "i8", "column")
    w = b.input("w", (6, 17), "i8")
    t = b.op("transpose", w)
    y = b.op("matmul", a, t)
    if with_bias:
        bias = b.input("bias", (6,), "i32")
        y = b.op("relu", b.op("add", y, bias))
        y = b.op("requantize", y, shift=9)
    return b.finish(y)


def slots(shape, left, right):
    images = []
    a = np.frombuffer(left, dtype="u1").reshape(shape.m, shape.k)
    b = np.frombuffer(right, dtype="u1").reshape(shape.k, shape.n)
    for row, col, depth in itertools.product(range(0, shape.m, 4), range(0, shape.n, 4),
                                              range(0, shape.k, 16)):
        image = np.zeros((8, 16), dtype="u1")
        lhs = a[row:row+4, depth:depth+16]
        rhs = b[depth:depth+16, col:col+4]
        m, k = lhs.shape
        n = rhs.shape[1]
        image[:m, :k] = lhs
        image[4:4+n, :k] = rhs.T
        raw = image.reshape(8, 2, 8).transpose(1, 0, 2).tobytes()
        images.append(dict(origin=dict(row=row, col=col, depth=depth), logical=dict(m=m, k=k, n=n),
                           padding=False, useful_ops=2*m*k*n, input_sha256=digest(raw)))
    if len(images) % 2:
        images.append(dict(origin=None, logical=dict(m=0, k=0, n=0), padding=True, useful_ops=0,
                           input_sha256=digest(bytes(128))))
    for i, image in enumerate(images):
        image.update(gzip_bytes=151, source_begin=(0x25f, 0x240)[i % 2])
    return images


def report(shape, identity, left, right, output):
    starts = shape.pairs
    useful = shape.operations
    padding = 1024*starts - useful
    images = slots(shape, left, right)
    return {
        "format": "dxa-int8-gemm-v1", "outcome": "complete", "partial": False,
        "encoding": "stored", "output_bytes": len(output), "output_sha256": digest(output),
        "seed": None, "first_mismatch": None,
        "shape": {"m": shape.m, "k": shape.k, "n": shape.n},
        "operands": {"a_sha256": digest(left), "b_sha256": digest(right),
                     "a_bytes": len(left), "b_bytes": len(right)},
        "tool": {"sha256": identity.client_sha256},
        "model": {"elf_sha256": identity.model_sha256, "xlen": 64, "profile": "aigpu-b2-tile",
                  "build_receipt_sha256": identity.build_receipt_sha256},
        "plan": {"useful_tiles": shape.tiles, "padding_tiles": shape.tiles % 2,
                 "pairs": starts, "useful_ops": useful, "padding_ops": padding},
        "observed": {
            "starts": starts, "confirmed_resets": starts, "complete_pairs": starts,
            "checked_tiles": shape.tiles, "checked_padding_tiles": shape.tiles % 2,
            "read_errors": 0, "useful_ops": useful, "padding_ops": padding,
            "decoded_bytes": 256*starts, "submitted_bytes": 302*starts,
            "cycles": 1000*starts, "phy_reads": 20*starts, "phy_writes": 4*starts,
        },
        "runs": [
            {
                "pair": i+1, "outcome": "complete", "exit_code": 0, "stdout_bytes": 200,
                "events": {"SIM": {"cycles": 1000, "phy_reads": 20, "phy_writes": 4}},
                "slots": images[2*i:2*i+2],
            } for i in range(starts)
        ],
    }


class TileTest(unittest.TestCase):
    def test_exhaustive_small_blocks(self):
        for m, k, n, limit in itertools.product((1, 4, 7, 19), (2, 16, 17, 64), (1, 4, 9), (1, 3, 7, 12)):
            shape = Matrix(m, k, n)
            policy = DXAPolicy(tiles_per_call=limit)
            plan = tile_matrix("y", "matmul", (), shape, policy)
            commands = list(plan.launches())
            self.assertEqual(plan.pairs, sum(x.shape.pairs for x in commands))
            self.assertEqual(plan.calls, len(commands))
            self.assertEqual(plan.host_bytes, sum(x.shape.host_bytes for x in commands))
            self.assertEqual(plan.operations, sum(x.shape.operations for x in commands))
            self.assertEqual(plan.describe()["padding_ops"], 1024*plan.pairs - plan.operations)
            coverage = np.zeros((m, k, n), dtype=np.int8)
            for command in commands:
                self.assertLessEqual(command.shape.tiles, limit)
                command.shape.validate_call(policy)
                coverage[command.rows, command.reduction, command.cols] += 1
            np.testing.assert_array_equal(coverage, 1)

    def test_partitions_and_budget(self):
        shape = Matrix(7, 8193, 4)
        with self.assertRaises(CapacityError):
            tile_matrix("v", "matmul", (), shape, DXAPolicy())
        plan = tile_matrix("v", "matmul", (), shape, DXAPolicy(max_pairs=1024))
        self.assertGreater(plan.splits, 1)
        self.assertEqual(sum(command.shape.tiles for command in plan.launches()), 1026)
        with self.assertRaises(CapacityError):
            tile_matrix("v", "matmul", (), Matrix(4, 33, 4), DXAPolicy(tiles_per_call=1, max_calls=2))
        with self.assertRaises(CapacityError):
            tile_matrix("v", "matmul", (3,), Matrix(4, 1, 4), DXAPolicy(max_calls=2))
        for kwargs in ({"encoding": "other"}, {"tiles_per_call": 513}, {"max_pairs": 0}):
            with self.assertRaises(InvalidIR):
                DXAPolicy(**kwargs)

    def test_transposed_broadcast_integer_matrices(self):
        b = Builder()
        a = b.input("a", (2, 1, 33, 7), "i8", "column")
        w = b.input("w", (3, 11, 33), "i8")
        bias = b.input("bias", (1, 3, 1, 11), "i32")
        y = b.op("matmul", a, w, bias, transpose_a=True, transpose_b=True, activation="relu")
        graph = b.finish(y)
        args = bindings(graph)
        node = graph.nodes[-1]
        plan = lower_product(graph, node, DXAPolicy(tiles_per_call=2))
        self.assertEqual(plan.batch, (2, 3))
        actual = execute_product(plan, node, tuple(args.values()), scalar_product)
        self.assertEqual(actual, evaluate(graph, args)[y])

    def test_im2col_grouped_uneven_convolution(self):
        b = Builder()
        x = b.input("x", (2, 4, 5, 7), "i8")
        w = b.input("w", (6, 2, 3, 3), "i8", "column")
        bias = b.input("bias", (6,), "i32")
        y = b.op("conv2d", x, w, bias, stride=(2, 1), padding=(2, 0, 1, 3),
                 dilation=(1, 2), activation="relu", groups=2)
        graph = b.finish(y)
        args = bindings(graph)
        node = graph.nodes[-1]
        plan = lower_product(graph, node, DXAPolicy(tiles_per_call=1))
        self.assertEqual(plan.instances, 2)
        self.assertEqual(plan.splits, 2)
        actual = execute_product(plan, node, tuple(args.values()), scalar_product)
        self.assertEqual(actual, evaluate(graph, args)[y])

    def test_exact_once_assembly(self):
        g = projection(with_bias=False)
        node = g.nodes[-1]
        plan = lower_product(g, node, DXAPolicy(tiles_per_call=1))
        parts = list(plan.launches())
        target = Assembly(plan)
        with self.assertRaises(InvalidIR):
            target.add(parts[1], bytes(64))
        with self.assertRaises(InvalidIR):
            target.add(parts[0], bytes(1))
        with self.assertRaises(ArithmeticFault):
            target.add(parts[0], bytes.fromhex("ffffff7f")*16)
        target.add(parts[0], bytes(64))
        with self.assertRaises(InvalidIR):
            target.add(parts[0], bytes(64))
        with self.assertRaises(InvalidIR):
            target.finish(node, ())

    def test_placement(self):
        g = projection()
        with self.assertRaises(InvalidIR):
            compile_graph(g)
        with self.assertRaises(InvalidIR):
            compile_graph(g, target="unknown")
        with self.assertRaises(InvalidIR):
            compile_graph(g, target="dxa")
        with self.assertRaises(InvalidIR):
            Options("dxa", host_ops=("matmul",))
        with self.assertRaises(InvalidIR):
            Options("reference", host_ops=("add",))
        with self.assertRaises(InvalidIR):
            compile_graph(g, options=Options("dxa", host_ops=("add", "relu")))
        program = compile_graph(g, options=Options("dxa", host_ops=("add", "relu", "requantize")))
        self.assertEqual([s.placement for s in program.steps], ["dxa", "host"])
        self.assertEqual(program.steps[0].epilogue, ("add", "relu"))
        self.assertEqual((program.calls, program.pairs), (1, 4))
        with self.assertRaises(InvalidIR):
            program.run(bindings(g))
        with self.assertRaises(InvalidIR):
            replace(program, steps=program.steps[1:])
        with self.assertRaises(InvalidIR):
            compile_graph(g, target="reference").run(bindings(g), retain_traces=True)
        b = Builder()
        x = b.input("x", (4, 4))
        with self.assertRaises(InvalidIR):
            compile_graph(b.finish(x), target="dxa")
        with self.assertRaises(InvalidIR):
            compile_graph(b.finish(b.op("matmul", x, x)), target="dxa")
        b = Builder()
        x = b.input("x", (4, 4), "i8")
        y = b.op("matmul", x, x)
        t = b.op("matmul", x, x, transpose_b=True)
        with self.assertRaises(CapacityError):
            compile_graph(b.finish(y, t), options=Options("dxa", dxa=DXAPolicy(max_pairs=1)))


class ReceiptTest(unittest.TestCase):
    def test_controls(self):
        shape = Matrix(1, 1, 1)
        launch = next(tile_matrix("t", "matmul", (), shape, DXAPolicy()).launches())
        pair = Panels(launch, b"\xff", b"\x03")
        result = scalar_product(pair)
        identity = Identity(digest(b"tool"), digest(b"elf"), digest(b"receipt"))
        record = report(shape, identity, pair.left, pair.right, result)
        good = verify_receipt(json.dumps(record).encode(), result, pair, DXAPolicy(), identity, "call")
        self.assertEqual((good.submitted_bytes, good.pairs), (302, 1))
        for modify in (
            lambda r: r.update(format="old"),
            lambda r: r.pop("first_mismatch"),
            lambda r: r.update(partial=0),
            lambda r: r.update(output_sha256=digest(b"wrong")),
            lambda r: r["model"].update(elf_sha256=digest(b"other")),
            lambda r: r["shape"].update(n=True),
            lambda r: r["observed"].update(cycles=1020),
            lambda r: r["observed"].update(read_errors=1),
            lambda r: r["runs"].clear(),
            lambda r: r["runs"][0].update(exit_code=2),
            lambda r: r["runs"][0]["slots"][1].update(padding=False),
            lambda r: r["runs"][0]["slots"][0].update(input_sha256="0" * 64),
            lambda r: r["runs"][0]["slots"][0]["origin"].update(row=True),
            lambda r: r["runs"][0]["slots"][0]["logical"].update(k=0),
            lambda r: r["runs"][0]["slots"][1].update(source_begin=0x25f),
            lambda r: r["runs"][0]["events"]["SIM"].update(cycles=0),
            lambda r: r["runs"][0]["slots"][0].update(gzip_bytes=200),
        ):
            record = report(shape, identity, pair.left, pair.right, result)
            modify(record)
            with self.assertRaises(DeviceError):
                verify_receipt(json.dumps(record).encode(), result, pair, DXAPolicy(), identity, "call")
        with self.assertRaises(DeviceError):
            verify_receipt(b"[]", result, pair, DXAPolicy(), identity, "call")

    def test_direct_process(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            dest = Path(tmp)
            argv = [sys.executable, "-I", "-S", "-B", "-c",
                    "import sys; print('expected rejection'); sys.exit(2)"]
            self.assertEqual(_wait_client(argv, dest, 3), 2)
            self.assertIn("expected rejection", (dest / "client.log").read_text())
            with self.assertRaises(DeviceError):
                _wait_client(argv, dest, -1)

    def test_adapter_with_synthetic_reports(self):
        graph = projection()
        inputs = bindings(graph)
        options = Options("dxa", host_ops=("add", "relu", "requantize"), dxa=DXAPolicy(tiles_per_call=2))
        program = compile_graph(graph, options=options)
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp).resolve()
            model = root / "model"
            model.mkdir()
            tool = root / "dxa-int8-gemm"
            elf = model / "dxa-cold-kpair-sim"
            tool.write_bytes(b"host control only")
            elf.write_bytes(b"no model execution")
            tool.chmod(0o700)
            elf.chmod(0o700)
            (model / "build-receipt.json").write_bytes(b"{}")
            client = DXAClient(tool, elf)
            identity = client.identify()
            pending = list(program.steps[0].product.launches())

            def produce(argv, path, timeout):
                self.assertIn("--trace-dir", argv)
                self.assertGreater(timeout, 0)
                launch = pending.pop(0)
                a = (path / "A.i8").read_bytes()
                b = (path / "B.i8").read_bytes()
                payload = scalar_product(Panels(launch, a, b))
                record = report(launch.shape, identity, a, b, payload)
                (path / "receipt.json").write_text(json.dumps(record))
                (path / "C.i32le").write_bytes(payload)
                return 0

            with patch("aigpu_cc.codegen.dxa._wait_client", side_effect=produce):
                bundle = Bundle(graph, program)
                result = run_bundle(bundle, inputs, root / "completed", client=client, retain_traces=True)
            self.assertEqual(result.outputs, evaluate(graph, inputs))
            self.assertEqual(len(result.calls), program.calls)
            self.assertEqual(result.traces[0].pairs, program.pairs)
            self.assertEqual(result.identity, identity)
            self.assertFalse(pending)
            checked = verify_run(bundle, inputs, root / "completed")
            self.assertEqual(checked.calls, program.calls)
            self.assertEqual(checked.pairs, program.pairs)
            first = root / "completed/commands/call-00001"
            altered = (first / "A.i8").read_bytes()
            (first / "A.i8").write_bytes(bytes([altered[0] ^ 1]) + altered[1:])
            with self.assertRaisesRegex(InvalidIR, "reconstructed operand"):
                verify_run(bundle, inputs, root / "completed")
            with patch("aigpu_cc.codegen.dxa._wait_client", return_value=2):
                with self.assertRaisesRegex(DeviceError, "client exited 2"):
                    run_bundle(bundle, inputs, root / "failed", client=client)
            self.assertFalse((root / "failed/outputs").exists())
            self.assertTrue((root / "failed/failure.json").is_file())
            with self.assertRaises(InvalidIR):
                program.run(inputs, client=client, directory=model / "run")
            (model / "build-failure.json").touch()
            with self.assertRaisesRegex(DeviceError, "failure marker"):
                client.identify()


if __name__ == "__main__":
    unittest.main()
