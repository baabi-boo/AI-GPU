# SPDX-License-Identifier: Apache-2.0
"""Command comparisons, optional limits, input replay and user-facing diagnostics."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import fields
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_serve.cli import main
from aigpu_serve.errors import InvalidRequest
from aigpu_serve.quality.criteria import Criteria
from aigpu_serve.quantize import Recipe, convert

from model_fixture import base, export


def fingerprint(rows):
    value = bytearray(b"aigpu-serve-comparison-v1\0")
    for prefix, ids in rows:
        for x in (prefix, len(ids), *ids):
            value.extend(x.to_bytes(8, "little"))
    return sha256(value).hexdigest()


class QualityCommands(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory()))
        self.ref = path / "reference"
        self.alt = path / "candidate"
        self.input = path / "held-out.jsonl"
        self.input.write_text('{"document":[1,2,7,4],"prefix":2}\n\n{"id":"b","document":[1,3,5]}\n')
        self.config = base(num_hidden_layers=1)
        export(self.ref, self.config)

    def invoke(self, *options, candidate=None, status=0):
        data, errors = StringIO(), StringIO()
        args = ("compare", self.ref, candidate or self.ref, self.input, *options)
        with redirect_stdout(data), redirect_stderr(errors):
            code = main(list(map(str, args)))
        self.assertEqual(code, status, errors.getvalue())
        if status in (0, 3):
            self.assertEqual(errors.getvalue(), "")
            return json.loads(data.getvalue())
        self.assertEqual(data.getvalue(), "")
        return json.loads(errors.getvalue())["error"]

    def test_criteria_are_inclusive(self):
        options = []
        for field in fields(Criteria):
            if field.name == "min_targets":
                limit = 4
            elif field.name.startswith("min_"):
                limit = 1
            else:
                limit = 0.
            options.extend(("--" + field.name.replace("_", "-"), limit))
        result = self.invoke("--ids-only", "--top", 3, "--examples", 2, *options)
        summary = result["summary"]
        self.assertEqual(summary["tokens"], 4)
        self.assertEqual(summary["greedy_agreement"], 1)
        self.assertEqual(summary["worst"][1]["position"], 3)
        self.assertTrue(result["decision"]["passed"])
        self.assertEqual(len(result["decision"]["criteria"]), 10)
        self.assertEqual(result["corpus_sha256"], fingerprint([(2, [1, 2, 7, 4]), (1, [1, 3, 5])]))

    def test_no_criteria_and_record_boundaries(self):
        result = self.invoke("--ids-only")
        self.assertEqual(result["summary"]["worst"], [])
        self.assertIsNone(result["decision"]["passed"])
        first = result["corpus_sha256"]
        self.input.write_text('{"document":[1,2,7,4,1,3,5],"prefix":2}\n')
        merged = self.invoke("--ids-only")
        self.assertNotEqual(first, merged["corpus_sha256"])
        self.input.write_text('{"document":[1,2,7,4,1,3,5]}\n')
        self.assertNotEqual(merged["corpus_sha256"], self.invoke("--ids-only")["corpus_sha256"])

    def test_different_model_reports_every_violation(self):
        export(self.alt, self.config, seed=642)
        options = ("--min-agreement", 1, "--min-targets", 5, "--max-mean-kl", 0,
                   "--max-logit-rms", 0, "--max-single-kl", 0)
        report = self.invoke("--ids-only", *options, candidate=self.alt, status=3)
        decision = report["decision"]
        self.assertFalse(decision["passed"])
        self.assertEqual(len(decision["violations"]), 5)
        self.assertEqual(report["documents"], 2)
        self.assertEqual({entry["criterion"] for entry in decision["violations"]}, set(decision["criteria"]))

    def test_dense_and_packed(self):
        convert(self.ref, self.alt, Recipe(bits=3, group_size=5))
        report = self.invoke("--ids-only", "--cache-dtype", "i8", "--context", 2,
                             "--max-logit-error", 100, candidate=self.alt)
        self.assertEqual(report["candidate"]["cache"], "i8")
        self.assertEqual(report["reference"]["cache"], "f32")
        self.assertGreater(report["summary"]["mean_kl"], 0)
        self.assertEqual(report["windows"], 3)
        self.assertTrue(report["decision"]["passed"])

    def test_mixed_utf8_and_ids_uses_reference_tokenizer(self):
        self.ref = self.input.parent / "bytes"
        export(self.ref, base(vocab_size=259), max_shard_bytes=16000)
        self.input.write_text('{"document":"éx"}\n{"document":[4,5]}\n', encoding="utf-8")
        result = self.invoke("--byte-offset", 3, "--bos", "--max-nll-delta", -1., status=3)
        self.assertEqual(result["input_tokens"], 7)
        self.assertEqual(result["summary"]["tokens"], 5)
        self.assertEqual(result["decision"]["violations"][0]["observed"], 0)
        self.assertEqual(result["corpus_sha256"], fingerprint([(1, [1, 198, 172, 123]), (1, [1, 4, 5])]))
        self.invoke("--ids-only", status=2)

    def test_budget_and_record_failures(self):
        for option, value in (("--tokens", 6), ("--documents", 1), ("--forwarded", 4),
                              ("--row-bytes", 12), ("--token-limit", 2), ("--line-bytes", 3),
                              ("--kv-budget", 1), ("--max-mean-kl", "nan"), ("--min-agreement", 1.1),
                              ("--byte-offset", 3)):
            with self.subTest(option=option):
                self.invoke("--ids-only", option, value, status=2)
        for raw in ({}, {"document": [1]}, {"document": [1, 2], "id": False}, {"prompt": [1, 4]},
                    {"document": [1, 2], "prefix": 2}, {"document": [1, 2], "extra": 7}):
            self.input.write_text("\n\n" + json.dumps(raw))
            error = self.invoke("--ids-only", status=2)
            self.assertIn("line 3", error["message"])

    def test_limits_require_finite_scalars(self):
        for invalid in ({"max_mean_js": -1}, {"max_nll_delta": float("inf")}, {"min_targets": False},
                        {"max_mean_variation": 2}, {"min_top_overlap": -.1}, {"max_single_kl": "1"}):
            with self.assertRaises(InvalidRequest):
                Criteria(**invalid)
