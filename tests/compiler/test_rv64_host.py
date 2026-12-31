# SPDX-License-Identifier: Apache-2.0
"""Offline validation of numeric code, device protocol parsers, CLI and host controls."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, TensorType
from aigpu_cc.ir import dumps
from aigpu_cc.rv64 import (
    Cache, Environment, Fault, InvocationError, Mismatch, Options, Session, Tolerance,
    compare_graph, compare_tensor, emit_source, lower,
)
from aigpu_cc.rv64.audit import category, relative_jump
from aigpu_cc.rv64.build import Identity, NATIVE, Records
from aigpu_cc.rv64.cli import main
from aigpu_cc.rv64.elf import Entry, Image, inspect_image
from aigpu_cc.rv64.metrics import (
    Counters, Event, completion_bytes, decode_metrics, decode_progress, metrics_bytes,
)
from aigpu_cc.rv64.plan import MAGIC, VERSION
from aigpu_cc.rv64.process import Deadline, environment, invoke
from aigpu_cc.rv64.repository import collect, create, manifest_bytes, publish
from aigpu_cc.rv64.result import _unchanged

from test_rv64 import projection


class Numerical(unittest.TestCase):
    def test_exact_including_signed_zero(self):
        zero = Tensor.from_array([0.0, -0.0, 1.0], dtype="fp32")
        changed = Tensor.from_array([-0.0, 0.0, 1.0], dtype="fp32")
        result = compare_tensor("x", zero, changed)
        self.assertFalse(result.passed)
        self.assertEqual(result.first_mismatch, (0,))
        self.assertEqual(result.unacceptable, 2)
        result = compare_tensor("x", zero, changed, Tolerance(atol=1e-20))
        self.assertTrue(result.passed)
        self.assertFalse(result.exact)
        self.assertEqual(result.different_bits, 2)

    def test_nan_and_inf(self):
        left = Tensor(TensorType((4,), "bf16"), struct.pack("<4H", 0x7FC0, 0x7F80, 0xFF80, 0x3F80))
        right = Tensor(left.type, struct.pack("<4H", 0x7FC1, 0x7F80, 0x7F80, 0x4000))
        result = compare_tensor("x", left, right, Tolerance(rtol=1, equal_nan=True))
        self.assertEqual(result.unacceptable, 1)
        self.assertEqual(result.first_mismatch, (2,))
        self.assertEqual(result.max_absolute_finite, 1)
        self.assertEqual(result.max_relative_nonzero_finite, 1)
        self.assertEqual(compare_tensor("x", left, right).unacceptable, 3)

    def test_movement_is_exact(self):
        b = Builder()
        x = b.input("x", (2, 3), "fp16", "column")
        y = b.op("transpose", x)
        z = b.op("add", y, y)
        graph = b.finish(y, z)
        supplied = {"x": Tensor.splat(b.type(x), 1)}
        observed = {y: Tensor.splat(b.type(y), 2), z: Tensor.splat(b.type(z), 3)}
        with self.assertRaises(Mismatch) as error:
            compare_graph(graph, supplied, observed, Tolerance(atol=2))
        movement, arithmetic = error.exception.comparisons
        self.assertFalse(movement.passed)
        self.assertTrue(arithmetic.passed)
        with self.assertRaises(InvalidIR):
            compare_graph(graph, supplied, {y: observed[y]})

    def test_chunked_logical_positions(self):
        expected = np.zeros((129, 513), dtype=np.int32)
        left = Tensor.from_array(expected, layout="column")
        expected[128, 500] = 3
        right = Tensor.from_array(expected, left.type)
        result = compare_tensor("x", left, right, Tolerance(atol=10))
        self.assertEqual(result.first_mismatch, (128, 500))
        self.assertEqual(result.unacceptable, 1)
        self.assertEqual(result.describe()["different_bits"], 1)
        a = Tensor.from_array(2.0, dtype="fp32")
        b = Tensor.from_array(3.0, dtype="fp32")
        self.assertEqual(compare_tensor("s", a, b).first_mismatch, ())
        with self.assertRaises(InvalidIR):
            compare_tensor("s", a, left)

    def test_chunked_bf16_widening(self):
        spec = TensorType((259, 513), "bf16", "column")
        words = np.full(spec.physical_shape, 0x3F80, dtype="<u2")
        words[1, 128] = 0x7FC0
        expected = Tensor(spec, words.tobytes())
        words[1, 128] = 0x7FC1
        words[26, 257] = 0x4000
        actual = Tensor(spec, words.tobytes())
        with patch.object(Tensor, "array", side_effect=AssertionError("full tensor widening")):
            result = compare_tensor("x", expected, actual, Tolerance(equal_nan=True))
            self.assertEqual(result.different_bits, 2)
            self.assertEqual(result.unacceptable, 1)
            self.assertEqual(result.first_mismatch, (257, 26))
            self.assertEqual(result.max_absolute_finite, 1.0)
            self.assertEqual(result.max_relative_nonzero_finite, 1.0)
            strict = compare_tensor("x", expected, actual)
            self.assertEqual(strict.first_mismatch, (128, 1))
            self.assertEqual(strict.unacceptable, 2)

    def test_validation(self):
        for bad in (True, -1, float("nan"), float("inf"), "0", 10**500):
            with self.subTest(bad=bad), self.assertRaises(InvalidIR):
                Tolerance(rtol=bad)
        with self.assertRaises(InvalidIR):
            Tolerance(equal_nan=1)

    def test_all_half_patterns_and_rounding_edges(self):
        # This exercises only the pure C++ conversion primitives on the host.
        # The separately invoked simulator test runs real cross-compiled kernels.
        code = br"""
#include "numeric.hpp"
#include <cstdio>
int main() {
  using namespace aigpu;
  for (unsigned i = 0; i <= 65535; ++i) {
    auto half = to_fp16(from_fp16(i));
    auto brain = to_bf16(from_bf16(i));
    if ((i & 0x7fffu) > 0x7c00u) {
      if (half != (i | 0x200u)) return 1;
    } else if (half != i) {
      return 2;
    }
    if (brain != ((i & 0x7fffu) > 0x7f80u ? (i | 0x40u) : i)) return 3;
  }
  uint32_t word;
  while (std::fread(&word, sizeof(word), 1, stdin) == 1) {
    const auto value = as_float(word);
    uint32_t out[] = {bits(integral_float(value, Direction::down)),
                      bits(integral_float(value, Direction::up)),
                      bits(integral_float(value, Direction::nearest_even)),
                      to_fp16(value), to_bf16(value)};
    if (std::fwrite(out, sizeof(out), 1, stdout) != 1) return 4;
  }
  return 0;
}
"""
        rng = np.random.default_rng(8112)
        data = rng.integers(0, 1 << 32, size=133333, dtype=np.uint32).view(np.float32)
        ties = np.arange(-65535, 65536, 2, dtype=np.float32) / 2
        values = np.concatenate((data[np.isfinite(data)], ties, np.array([0, -0.0], dtype=np.float32)))
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "conversion"
            subprocess.run(["g++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                            "-I", str(NATIVE), "-x", "c++", "-", "-o", str(exe)],
                           input=code, check=True, timeout=90)
            raw = subprocess.run([str(exe)], input=values.tobytes(), stdout=subprocess.PIPE,
                                 check=True, timeout=30).stdout
        results = np.frombuffer(raw, dtype=np.uint32).reshape(-1, 5)
        for axis, operation in enumerate((np.floor, np.ceil, np.rint)):
            np.testing.assert_array_equal(results[:, axis], operation(values).view(np.uint32))
        for axis, dtype in enumerate(("fp16", "bf16"), 3):
            target = Tensor.from_array(values, dtype=dtype)
            np.testing.assert_array_equal(results[:, axis], np.frombuffer(target.data, dtype="<u2"))


class RecordsAndMetrics(unittest.TestCase):
    def setUp(self):
        graph, self.args = projection()
        self.plan = lower(graph, Options(mode="serial"))
        self.image = Image(0x180000000, 0x180001000, 0x180001000, (),
                           tuple(Entry(s.symbol, 0x180000000 + s.ordinal * 64, 64, "")
                                 for s in self.plan.stages), "", "")

    def metrics(self):
        # Synthetic protocol unit test. Counts have no execution significance.
        raw = struct.pack("<8I3Q", MAGIC, VERSION, 2, 2, 4, 8, 8, 2, 16384, 1 << 33, 0x163780901129)
        raw += struct.pack("<QQ", *self.image.entry_points)
        for i in range(1, 3):
            raw += struct.pack("<II4Q", i, 1, i * 10, i * 10 + 1, i * 10 + 2, i * 10 + 5)
            raw += struct.pack("<8Q", i * 100, i * 20, 30, 10, 0, 0, 0, 0)
        return raw

    def test_protocol(self):
        raw = self.metrics()
        self.assertEqual(metrics_bytes(self.plan), len(raw))
        metrics = decode_metrics(self.plan, self.image, raw)
        self.assertEqual(metrics.describe()["sum_minstret"], 50)
        self.assertEqual(metrics.batches[1].instructions, 20)
        self.assertEqual(metrics.batches[0].max_cycles, 100)
        self.assertEqual(metrics.capabilities.isa, 0x163780901129)
        for offset, value in ((0, 0), (4, 2), (16, 1), (28, 3), (32, 1), (48, 0),
                              (56, 0), (72, 2), (88, 2), (184, 1), (216, 99)):
            broken = bytearray(raw)
            struct.pack_into("<I", broken, offset, value)
            with self.subTest(offset=offset), self.assertRaises(InvalidIR):
                decode_metrics(self.plan, self.image, bytes(broken))
        with self.assertRaises(InvalidIR):
            decode_metrics(self.plan, self.image, raw[:-1])
        with self.assertRaises(InvalidIR):
            Event(0, 0, 0, 0)
        with self.assertRaises(InvalidIR):
            Counters(2, 0).difference(Counters(1, 1))
        with self.assertRaises(InvalidIR):
            replace(metrics.capabilities, global_bytes=1).check(self.plan)

    def test_progress(self):
        raw = bytearray()
        for stage in self.plan.stages:
            for tid in range(stage.threads):
                raw.extend(struct.pack("<4I", stage.ordinal, 0, 0, stage.thread_work(tid)))
        self.assertEqual(len(raw), completion_bytes(self.plan))
        progress = decode_progress(self.plan, bytes(raw))
        self.assertEqual(progress.active, 24)
        self.assertEqual(progress.threads, 32)
        self.assertFalse(progress.failures)
        struct.pack_into("<II", raw, 4 + 16, 5, 1)
        fault = decode_progress(self.plan, bytes(raw))
        self.assertEqual(fault.first_fault.code, Fault.NONFINITE_CAST)
        self.assertEqual(fault.describe()["first_fault"]["thread"], 1)
        for offset, value in ((0, 0), (12, 0), (20, 7), (24, 3)):
            broken = bytearray(raw)
            struct.pack_into("<I", broken, offset, value)
            with self.assertRaises(InvalidIR):
                decode_progress(self.plan, bytes(broken))
        with self.assertRaises(InvalidIR):
            decode_progress(self.plan, b"")

    def test_footprint(self):
        storage = self.plan.scheduled.plan
        raw = bytes(storage.pack(self.args))
        changed = bytearray(raw)
        slot = storage.storage["out"]
        changed[slot.offset] ^= 1
        _unchanged(self.plan, raw, bytes(changed))
        changed[-1] ^= 1
        with self.assertRaisesRegex(InvalidIR, "outside"):
            _unchanged(self.plan, raw, bytes(changed))
        with self.assertRaises(InvalidIR):
            _unchanged(self.plan, raw, raw[:-1])

    def test_decoding(self):
        self.assertEqual(relative_jump(0xfe001ee3), -4)
        self.assertEqual(relative_jump(0xffdff06f), -4)
        self.assertEqual(relative_jump(0x004000ef), 4)
        self.assertEqual(category(0x0000200B), "split")
        self.assertEqual(category(0x0000400B), "barrier")
        self.assertEqual(category(0x02004033), "division")
        self.assertEqual(category(0x02000033), "multiply")
        with self.assertRaises(InvalidIR):
            category(0)
        with self.assertRaises(InvalidIR):
            relative_jump(0x13)
        with self.assertRaises(InvalidIR):
            inspect_image(b"", b"", ())
        with self.assertRaises(InvalidIR):
            Identity.parse({})
        with self.assertRaises(InvalidIR):
            Records("relative", b"x", b"y", b"z")
        with self.assertRaises(InvalidIR):
            Records("/tmp", b"invalid", b"invalid", b"invalid").verify(Deadline.after(10))


class Controls(unittest.TestCase):
    def test_process(self):
        root = Path.cwd()
        cmd = (sys.executable, "-c", "print('a' * 5000)")
        with self.assertRaisesRegex(InvocationError, "diagnostic limit"):
            invoke("limit", cmd, root, Deadline.after(5), limit=4096)
        with self.assertRaisesRegex(InvocationError, "cannot start"):
            invoke("missing", ("/no/aigpu/compiler",), root, Deadline.after(5))
        with self.assertRaisesRegex(InvocationError, "deadline expired"):
            invoke("expired", cmd, root, Deadline(0))
        with self.assertRaisesRegex(InvocationError, "deadline exceeded"):
            invoke("blocked", (sys.executable, "-c", "import time; time.sleep(10)"),
                   root, Deadline(time.monotonic() + 0.2))
        data = invoke("echo", (sys.executable, "-c", "print(input())"), root,
                      Deadline.after(8), stdin=b"compiler\n")
        self.assertEqual(data, b"compiler\n")
        self.assertNotIn("MAKEFLAGS", environment())

    def test_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = create(Path(tmp) / "run")
            files = {"a": b"xyz", "b/c": b"p"}
            payload = manifest_bytes("v1", files, {})
            publish(root, files, "manifest", payload)
            limits = {"a": 3, "b/c": 2}
            self.assertEqual(collect(root, "manifest", "v1", limits), (files, payload, {}))
            (root / "other").symlink_to("a")
            with self.assertRaises(InvalidIR):
                collect(root, "manifest", "v1", limits)
            with self.assertRaises(InvalidIR):
                publish(root, {"../escape": b""}, "x", b"")
            with self.assertRaises(InvalidIR):
                publish(root, {"same": b""}, "same", b"")

    def test_bad_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.mk").write_text("PROFILE ?= another\n")
            env = Environment.open(root)
            with self.assertRaisesRegex(InvalidIR, "configure"):
                env.identify()
            with self.assertRaises(InvalidIR):
                env.make(root, Deadline.after(5), kernel=True, runner=True)
            with self.assertRaises(InvalidIR):
                Session(env).run(None, {})
            cache = Cache(root / "cache", env)
            self.assertEqual(cache.inventory().bytes, 0)
            (cache.directory / "unknown").write_bytes(b"")
            with self.assertRaises(InvalidIR):
                cache.inventory()

    def test_cli(self):
        graph, _ = projection()
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "graph.json"
            src.write_bytes(dumps(graph))
            dst = Path(tmp) / "device.cpp"
            args = ["--mode", "serial", "--block", "24", "--order", "source"]
            plan = lower(graph, Options(mode="serial", block=24, schedules=("source",)))
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main(["plan", str(src), *args]), 0)
            self.assertEqual(json.loads(output.getvalue())["estimated_work"], plan.work)
            self.assertEqual(main(["emit", str(src), *args, "-o", str(dst)]), 0)
            self.assertEqual(dst.read_bytes(), emit_source(plan))
            with redirect_stderr(StringIO()) as output:
                self.assertEqual(main(["plan", str(src), "--block", "2"]), 1)
            self.assertIn("CTA", output.getvalue())


if __name__ == "__main__":
    unittest.main()
