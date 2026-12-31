# SPDX-License-Identifier: Apache-2.0
"""Checked shape expressions, serving dispatch, cache eviction and CLI shape audits."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, TensorType
from aigpu_cc.bundle import Bundle
from aigpu_cc.cli import main
from aigpu_cc.program import Options
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.shapes import (
    Dim, Expression, Family, Rejection, ShapeArchive, ShapeTemplate, Variant, evaluate_term,
)


def projection():
    b = Builder("projection")
    x = b.input("x", (2, 4, 3), "i8")
    weights = b.input("w", (3, 5), "i8", "column")
    flags = b.input("flags", (2, 2), "bool")
    flat = b.op("reshape", x, shape=(-1, 3), name="flat")
    product = b.op("matmul", flat, weights, name="product")
    result = b.op("reshape", product, shape=(2, 4, 5), name="result")
    positions = b.op("arange", stop=4, name="positions")
    batch = Dim("batch", 1, 3)
    tokens = Dim("tokens", 2, 8, step=2)
    return ShapeTemplate(
        b.finish(result, positions, flags),
        {"x": {0: batch, -2: tokens}, "flags": {0: batch, 1: tokens.ceildiv(2)}},
        attributes={
            "flat": {"shape": (batch * tokens, 3)},
            "result": {"shape": (batch, tokens, 5)},
            "positions": {"stop": tokens},
        },
    )


def sometimes_valid():
    b = Builder("pairs")
    x = b.input("x", (4,), "fp32")
    out = b.op("reshape", x, shape=(2, 2), name="pair")
    n = Dim("n", 2, 5)
    return ShapeTemplate(b.finish(out), {"x": {0: n}}, attributes={"pair": {"shape": (n // 2, 2)}})


class ShapeRules(unittest.TestCase):
    def test_signed_arithmetic(self):
        n = Dim("n", 2, 4)
        values = {"n": 3}
        cases = (
            (n + 3, 6), (3 + n, 6), (n - 5, -2), (4 - n, 1), (n * 4, 12), (4 * n, 12),
            ((n - 8) // 3, -2), ((n - 8).ceildiv(3), -1), (13 // n, 4), (n % 2, 1),
            (8 % n, 2), (n.min(1), 1), (n.max(7), 7),
        )
        for formula, expected in cases:
            self.assertEqual(evaluate_term(formula, values), expected)
        with self.assertRaises(TypeError):
            bool(n)
        for invalid in (n % 0, n // -1, n * (1 << 62), 2 // (n - 3)):
            with self.assertRaises(InvalidIR):
                evaluate_term(invalid, values)
        with self.assertRaises(InvalidIR):
            evaluate_term(n, {})
        with self.assertRaises(InvalidIR):
            Expression("add", 1, 5)
        with self.assertRaises(InvalidIR):
            Expression("run", n, 5)
        with self.assertRaises(InvalidIR):
            n * True
        with self.assertRaises(InvalidIR):
            expr = n
            for _ in range(8):
                expr = expr + expr

    def test_inference_and_execution(self):
        template = projection()
        self.assertEqual(template.defaults, {"batch": 2, "tokens": 4})
        self.assertEqual(template.specialize(template.defaults), template.witness)
        family = Family(template, Options("reference"))
        values = {"batch": 3, "tokens": 6}
        types = template.input_types(values)
        self.assertEqual(template.match(types), values)
        inputs = {k: Tensor.splat(t, True if k == "flags" else 2) for k, t in types.items()}
        outputs = family.run(inputs).outputs
        self.assertEqual(outputs["result"].type, TensorType((3, 6, 5), "i32"))
        np.testing.assert_array_equal(outputs["result"].array(), np.full((3, 6, 5), 12))
        np.testing.assert_array_equal(outputs["positions"].array(), np.arange(6))
        self.assertEqual(outputs["flags"], inputs["flags"])
        self.assertEqual(family.run(inputs, require_cached=True).outputs, outputs)
        for key, invalid in (
            ("x", TensorType((3, 5, 3), "i8")), ("x", TensorType((3, 6, 4), "i8")),
            ("x", TensorType((1, 6, 3), "i8")), ("x", TensorType((18, 3), "i8")),
            ("flags", TensorType((3, 4), "bool")), ("w", TensorType((3, 5), "i8")),
        ):
            with self.subTest(key=key, invalid=invalid), self.assertRaises(InvalidIR):
                template.match({**types, key: invalid})
        with self.assertRaises(InvalidIR):
            template.match({"x": types["x"]})
        with self.assertRaises(InvalidIR):
            template.specialize({"batch": 1})

    def test_invalid_rule_sets(self):
        graph = projection().witness
        n = Dim("n", 1, 10)
        m = Dim("m", 1, 6)
        for axes in (
            {}, {"x": {0: n, -3: n}}, {"flags": {0: n + 1}},
            {"x": {0: n}, "flags": {0: Dim("n", 1, 9)}},
            {"x": {0: n}, "flags": {0: n * 3}},
            {"x": {0: n}, "flags": {0: n + m}}, {"result": {0: n}},
        ):
            with self.subTest(axes=axes), self.assertRaises(InvalidIR):
                ShapeTemplate(graph, axes)
        for attrs in (
            {"flat": {"bad": n}}, {"product": {"transpose_a": n}},
            {"flat": {"shape": (n, 3)}}, {"positions": {"stop": (n,)}},
            {"flat": {"shape": (8, 3)}},
        ):
            with self.subTest(attrs=attrs), self.assertRaises(InvalidIR):
                ShapeTemplate(graph, {"x": {0: n}}, attributes=attrs)

    def test_codec(self):
        template = projection()
        raw = template.dumps()
        decoded = ShapeTemplate.loads(raw)
        self.assertEqual(decoded, template)
        self.assertEqual(decoded.fingerprint(), template.fingerprint())
        for edit in (
            lambda r: r.update(format="unknown"),
            lambda r: r["dimensions"].append(r["dimensions"][0]),
            lambda r: r["dimensions"].append(dict(r["dimensions"][0], name="new")),
            lambda r: r["dimensions"][0].update(step=False),
            lambda r: r["axes"][0].update(term="missing"),
            lambda r: r["axes"].append(r["axes"][0]),
            lambda r: r["axes"][0].update(term={"op": "add", "left": "tokens", "right": []}),
            lambda r: r["attributes"][0].update(formula=[0] * 17),
            lambda r: r["attributes"].append(r["attributes"][0]),
        ):
            data = json.loads(raw)
            edit(data)
            with self.assertRaises(InvalidIR):
                ShapeTemplate.loads(json.dumps(data))

    def test_grid_rejections(self):
        family = Family(sometimes_valid(), Options("reference"))
        outcomes = list(family.audit())
        self.assertEqual([type(item) for item in outcomes], [Variant, Rejection, Variant, Rejection])
        self.assertIn("reshape", outcomes[1].reason)
        self.assertEqual(family.cached(), ({"n": 2}, {"n": 4}))
        self.assertEqual(family.cache_info().rejected, 2)
        self.assertEqual(family.cache_info().pending, 0)
        with self.assertRaises(InvalidIR):
            list(projection().grid(limit=11))
        b = Builder()
        x = b.input("x", (1,), "i8")
        large = ShapeTemplate(b.finish(x), {"x": {0: Dim("n", 1, 2**31 - 1)}})
        with self.assertRaisesRegex(InvalidIR, "grid limit"):
            list(large.grid())


class Dispatch(unittest.TestCase):
    def test_lru(self):
        template = projection()
        family = Family(template, Options("reference"), max_entries=2)
        a, b, c = list(template.grid())[:3]
        first = family.compile(a)
        second = family.compile(b)
        self.assertEqual(family.cache_info().encoded_bytes, len(first.encode()) + len(second.encode()))
        self.assertIs(family.compile(a), first)
        family.compile(c)
        self.assertEqual(family.cache_info().evictions, 1)
        self.assertEqual(family.cache_info().hits, 1)
        self.assertEqual(family.cached(), (a, c))
        with self.assertRaises(InvalidIR):
            family.compile(b, require_cached=True)
        small = Family(template, Options("reference"), max_encoded_bytes=1)
        self.assertEqual(small.compile(a), first)
        self.assertEqual(small.cached(), ())
        self.assertEqual(small.cache_info().bypassed, 1)

    def test_concurrent_build_and_invalidation(self):
        family = Family(projection(), Options("reference"))
        values = family.template.defaults
        started, sharing, release = threading.Event(), threading.Event(), threading.Event()
        original_build = Bundle.build
        from concurrent.futures import Future
        original_wait = Future.result

        def build(*args):
            started.set()
            self.assertTrue(release.wait(10))
            return original_build(*args)

        def waiting(future, *args, **kwargs):
            sharing.set()
            return original_wait(future, *args, **kwargs)

        with ThreadPoolExecutor(max_workers=2) as pool, patch.object(Bundle, "build", build):
            owner = pool.submit(family.compile, values)
            try:
                self.assertTrue(started.wait(10))
                with patch("aigpu_cc.shapes.family.Future.result", waiting):
                    other = pool.submit(family.compile, values)
                    self.assertTrue(sharing.wait(10))
                self.assertEqual(family.cache_info().pending, 1)
                family.clear()
            finally:
                release.set()
            self.assertIs(owner.result(), other.result())
        self.assertEqual(family.cached(), ())
        self.assertEqual(family.cache_info().waited, 1)
        self.assertEqual(family.cache_info().builds, 1)
        self.assertEqual(family.cache_info().bypassed, 1)
        self.assertEqual(family.compile(values).source, family.template.witness)

    def test_cli_specialization_and_audit(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp).resolve()
            path = root / "template.json"
            path.write_bytes(projection().dumps())
            out = root / "bundle.json"
            opts = [str(path), "--target", "reference"]
            with redirect_stdout(StringIO()) as text:
                self.assertEqual(main(["compile", *opts, "--dim", "tokens=6", "--dim", "batch=2",
                                       "-o", str(out)]), 0)
            self.assertEqual(json.loads(text.getvalue())["inputs"]["x"]["shape"], [2, 6, 3])
            with redirect_stderr(StringIO()):
                self.assertEqual(main(["compile", *opts, "--dim", "tokens=4", "--dim", "tokens=6",
                                       "-o", str(out)]), 1)
            with redirect_stdout(StringIO()) as text:
                self.assertEqual(main(["audit-shapes", *opts]), 0)
            self.assertEqual(json.loads(text.getvalue())["accepted"], 12)
            path.write_bytes(sometimes_valid().dumps())
            with redirect_stdout(StringIO()) as text:
                self.assertEqual(main(["audit-shapes", *opts]), 3)
            self.assertEqual(json.loads(text.getvalue())["rejected"], 2)


class ShapePackages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.directory = self.root / "archive"
        self.options = Options("reference")

    def test_selection_and_binding(self):
        template = sometimes_valid()
        selections = [{"n": 4}, {"n": 2}]
        package = ShapeArchive.build(self.directory, template, self.options, assignments=selections)
        reopened = ShapeArchive.open(self.directory, expected_sha256=package.sha256)
        self.assertEqual(package.describe(), reopened.describe())
        self.assertEqual(len(package.verify()), 2)
        self.assertEqual(package.dispatch({"x": TensorType((2,), "fp32")}).source,
                         template.specialize({"n": 2}))
        with self.assertRaisesRegex(InvalidIR, "absent"):
            package.select({"n": 3})
        with self.assertRaisesRegex(InvalidIR, "supplied digest"):
            ShapeArchive.open(self.directory, expected_sha256="0" * 64)
        with self.assertRaises(FileExistsError):
            ShapeArchive.build(self.directory, template, self.options, assignments=selections)
        # Recompute the manifest hash after swapping complete valid bundles.
        # The specialized graph is checked independently of these hashes.
        manifest = self.directory / "manifest.json"
        record = json.loads(manifest.read_bytes())
        a, b = record["entries"]
        a["bundle_sha256"], b["bundle_sha256"] = b["bundle_sha256"], a["bundle_sha256"]
        del record["sha256"]
        record["sha256"] = hashlib.sha256(encode_json(record)).hexdigest()
        manifest.write_bytes(encode_json(record))
        with self.assertRaisesRegex(InvalidIR, "does not implement"):
            ShapeArchive.open(self.directory).verify()

    def test_reject_partial_or_corrupt_packages(self):
        template = sometimes_valid()
        for opts in ({}, {"assignments": []}, {"assignments": [{"n": 2}, {"n": 2}]},
                     {"limit": 1}, {"max_bytes": 1}):
            with self.assertRaises(InvalidIR):
                ShapeArchive.build(self.directory, template, self.options, **opts)
            self.assertEqual(list(self.root.iterdir()), [])
        pack = ShapeArchive.build(self.directory, template, self.options, assignments=[{"n": 2}])
        manifest = self.directory / "manifest.json"
        raw = manifest.read_bytes()
        for edit in (
            lambda r: r["entries"].append(r["entries"][0]),
            lambda r: r["entries"][0].update(values=[True]),
            lambda r: r["entries"][0].update(bundle_sha256="../../badpath"),
            lambda r: r.update(sha256="0" * 64),
        ):
            record = json.loads(raw)
            edit(record)
            manifest.write_bytes(encode_json(record))
            with self.assertRaises(InvalidIR):
                ShapeArchive.open(self.directory)
        manifest.write_bytes(raw)
        (self.directory / "template.json").write_bytes(b"bad")
        with self.assertRaisesRegex(InvalidIR, "template digest"):
            ShapeArchive.open(self.directory)
        file = self.directory / "variants" / f"{pack.entries[(2,)]}.json"
        file.write_bytes(b"{}")
        with self.assertRaises(InvalidIR):
            pack.verify()

    def test_cli_dispatch_by_input_header(self):
        template = projection()
        source = self.root / "template.json"
        source.write_bytes(template.dumps())
        path = str(self.directory)
        bundle = self.root / "bundle.json"
        dims = {"batch": 1, "tokens": 6}
        types = template.input_types(dims)
        tensors = {k: Tensor.splat(spec, False if k == "flags" else 2) for k, spec in types.items()}
        checkpoint = write_checkpoint(self.root / "checkpoint", tensors)

        def cli(*args):
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main(list(args)), 0)
            return json.loads(output.getvalue())

        info = cli("compile-shapes", str(source), "--target", "reference", "-o", path)
        pin = ("--sha256", info["archive_sha256"])
        self.assertEqual(len(cli("verify-shapes", path, *pin)["plans"]), 12)
        case = cli("select", path, *pin, "--checkpoint", str(checkpoint.path), "-o", str(bundle))
        self.assertEqual(case["dimensions"], dims)
        planned = Bundle.read(bundle, expected_sha256=case["bundle_sha256"])
        self.assertEqual(planned.source, template.specialize(dims))


if __name__ == "__main__":
    unittest.main()
