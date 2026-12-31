# SPDX-License-Identifier: Apache-2.0
"""End-to-end command checks for model compression and local calibration."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_serve.cli import main
from aigpu_serve.quantize import load

from model_fixture import base, export


class CompressionCommands(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.src = self.root / "src"
        self.dest = self.root / "dest"
        self.archive = self.root / "profile.bin"
        self.docs = self.root / "corpus.jsonl"
        self.query = "model.layers.0.self_attn.q_proj.weight"
        self.docs.write_text('{"ids":[1,2,5]}\n\n{"ids":[3,7]}\n')
        export(self.src, base(num_hidden_layers=1, hidden_size=16, num_attention_heads=2,
                              intermediate_size=24, vocab_size=32), max_shard_bytes=2048)

    def invoke(self, *args, expected=0):
        output, errors = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = main(list(map(str, args)))
        self.assertEqual(code, expected, errors.getvalue())
        if code:
            self.assertEqual(output.getvalue(), "")
            return json.loads(errors.getvalue())["error"]
        self.assertEqual(errors.getvalue(), "")
        return json.loads(output.getvalue())

    def test_plan_and_pack_shards(self):
        config = ["--format", "awq_gemm", "--group-size", 8, "--shard-bytes", "2KiB",
                  "--read-size", 128, "--details", "--clip-steps", 1]
        plan = self.invoke("pack-weights", self.src, "--plan", *config)
        self.assertFalse(plan["verified"])
        self.assertTrue(plan["planned"])
        self.assertEqual(plan["layout"]["packed_projections"], 7)
        self.assertFalse(self.dest.exists())
        result = self.invoke("pack-weights", self.src, "--output", self.dest, *config)
        self.assertTrue(result["verified"])
        self.assertEqual(plan["layout"], result["layout"])
        self.assertEqual(len(result["fits"]), 7)
        self.assertGreater(result["shards"], 1)
        self.assertEqual(self.invoke("inspect", self.dest, "--scan")["packing"]["format"], "awq_gemm")
        self.assertEqual(self.invoke("generate", self.dest, "--ids", "1,2,3",
                                     "--max-tokens", 1)["usage"]["completion_tokens"], 1)
        error = self.invoke("pack-weights", self.src, "--output", self.dest, *config, expected=1)
        self.assertEqual(error["code"], "io_error")

    def test_measured_budget_selection(self):
        self.invoke("calibrate", self.src, self.docs, "--output", self.archive)
        request = ("pack-weights", self.src, "--profile", self.archive, "--reorder", "--group-size", 8,
                   "--target-bytes", 9500, "--details", "--max-packed", 6)
        estimate = self.invoke(*request, "--plan")
        self.assertFalse(estimate["verified"])
        self.assertFalse(self.dest.exists())
        self.assertEqual(estimate["survey"]["eligible"], 7)
        self.assertEqual(len(estimate["survey"]["estimates"]), 8)
        published = self.invoke(*request, "--output", self.dest)
        self.assertTrue(published["verified"])
        for key in ("layout", "allocation", "survey"):
            self.assertEqual(estimate[key], published[key])
        allocation = published["allocation"]
        self.assertLessEqual(allocation["output_bytes"], 9500)
        self.assertGreater(len(allocation["projections"]), 0)
        self.assertLessEqual(len(allocation["projections"]), 6)
        self.assertTrue(allocation["calibrated"])
        self.assertEqual(published["layout"]["output_bytes"], allocation["output_bytes"])

    def test_infeasible_or_disallowed_search(self):
        command = ("pack-weights", self.src, "--output", self.dest)
        for options in (("--max-packed", 1), ("--search-masks", 1), ("--search-transitions", 1),
                        ("--target-bytes", 1), ("--target-bytes", 9500, "--allow-growth"),
                        ("--target-bytes", 9500, "--only", self.query),
                        ("--target-bytes", 9500, "--search-states", 1),
                        ("--target-bytes", 9500, "--max-error", 0)):
            with self.subTest(options=options):
                self.invoke(*command, *options, expected=2)
                self.assertFalse(self.dest.exists())

    def test_ids_and_profile_replay(self):
        config = ("--only", self.query, "--chunk", 2)
        report = self.invoke("calibrate", self.src, self.docs, "--output", self.archive, *config)
        summary = report["profile"]
        self.assertEqual((summary["documents"], summary["tokens"]), (2, 5))
        self.assertEqual(summary["observed"], 1)
        self.assertNotIn("statistics", summary)
        digest = report["archive"]["sha256"]
        info = self.invoke("calibration-info", self.archive, "--profile-sha256", digest, "--details")
        self.assertEqual(info["statistics"][self.query]["rows"], 5)
        case = self.invoke("pack-weights", self.src, "--output", self.dest, "--only", self.query,
                           "--profile", self.archive, "--profile-sha256", digest,
                           "--bits", 3, "--group-size", 5, "--reorder", "--details")
        fit, = case["fits"]
        self.assertTrue(fit["calibrated"])
        self.assertEqual(fit["name"], self.query)
        self.assertTrue(self.invoke("inspect", self.dest)["packing"]["desc_act"])

    def test_mixed_text_and_ids(self):
        path = self.root / "byte"
        export(path, base(vocab_size=259), max_shard_bytes=20000)
        self.docs.write_text('{"text":"é"}\r\n{"ids":[9]}\n', encoding="utf-8")
        args = ("calibrate", path, self.docs, "--output", self.archive, "--byte-offset", 3,
                "--bos", "--details", "--chunk", 2)
        profile = self.invoke(*args)["profile"]
        self.assertEqual(profile["tokens"], 5)
        self.assertEqual(profile["statistics"]["lm_head.weight"]["rows"], 5)
        second = self.root / "second"
        self.invoke("calibrate", path, self.docs, "--output", second, "--byte-offset", 3, "--chunk", 2)
        joined = self.root / "merged"
        report = self.invoke("calibration-merge", self.archive, second, "--output", joined)
        self.assertEqual(report["profile"]["documents"], 4)
        self.assertEqual(report["profile"]["tokens"], 8)
        self.assertEqual(load(joined).samples[1].tokens, 3)

    def test_collection_rejects_incomplete_or_out_of_budget_records(self):
        args = ("calibrate", self.src, self.docs, "--output", self.archive)
        for flag, budget in (("--moment-bytes", 8), ("--tokens", 4), ("--line-bytes", 5),
                             ("--documents", 1), ("--header-bytes", 3), ("--kv-budget", 1)):
            with self.subTest(flag=flag):
                self.invoke(*args, flag, budget, expected=2)
                self.assertFalse(self.archive.exists())
        for raw in ('{"ids":[2,3],"text":"duplicate"}', '{"ids":"text"}', '{"other":[1]}',
                    '{"ids":[122]}', 'null', ''):
            self.docs.write_text(raw)
            self.invoke(*args, expected=2)
            self.assertFalse(self.archive.exists())

    def test_profile_digest_and_selection_errors(self):
        self.invoke("calibrate", self.src, self.docs, "--output", self.archive, "--only", self.query)
        request = ("pack-weights", self.src, "--output", self.dest)
        for extra in (("--reorder",), ("--missing", "uniform"), ("--only", "bad"),
                      ("--profile", self.archive), ("--profile-sha256", "0" * 64),
                      ("--profile", self.archive, "--profile-sha256", "0" * 64),
                      ("--max-rms", 0.), ("--max-error", "nan"), ("--format", "awq_gemm", "--bits", 8)):
            with self.subTest(extra=extra):
                self.invoke(*request, *extra, expected=2)
                self.assertFalse(self.dest.exists())
        self.invoke("calibration-merge", self.archive, "--output", self.dest, expected=2)
        self.invoke("calibration-info", self.archive, "--profile-sha256", "0" * 64, expected=2)
        self.invoke("pack-weights", self.src, "--plan", "--profile", self.archive, expected=2)
        self.assertFalse(self.dest.exists())
