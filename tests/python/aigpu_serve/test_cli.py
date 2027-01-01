# SPDX-License-Identifier: Apache-2.0
import argparse
from contextlib import redirect_stdout, redirect_stderr
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlsplit

from aigpu_serve.cli import main
from aigpu_serve.cli_options import size, token_list
from model_fixture import base, export


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.dir = Path(folder.name)
        cls.target = cls.dir / "model"
        export(cls.target, base(vocab_size=259, max_position_embeddings=128), max_shard_bytes=1 << 14)

    def invoke(self, command, *flags, code=0):
        argv = [command, str(self.target), *map(str, flags)]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            actual = main(argv)
        self.assertEqual(actual, code, (argv, out.getvalue(), err.getvalue()))
        if code == 2:
            self.assertEqual(out.getvalue(), "")
            self.assertIn("error", json.loads(err.getvalue()))
            return []
        self.assertEqual(err.getvalue(), "")
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_sizes_and_ids(self):
        for number, expected in [("0", 0), ("20B", 20), ("500kib", 512000), ("1TiB", 1 << 40)]:
            self.assertEqual(size(number), expected)
        for invalid in ("1kb", "1.5KiB", "-1", "1_0", " 3KB", "１２"):
            with self.assertRaises(argparse.ArgumentTypeError):
                size(invalid)
        self.assertEqual(token_list("0,34,987"), (0, 34, 987))
        for invalid in ("12,", "-1", "1.0", "2, 1"):
            with self.assertRaises(argparse.ArgumentTypeError):
                token_list(invalid)

    def test_metadata_and_plan(self):
        info, = self.invoke("inspect", "--inventory", "--scan", "--context", 33, "--weight-cache", "8KiB")
        self.assertGreater(len(info["weights"]), 10)
        self.assertTrue(info["scanned"])
        self.assertEqual(info["max_context_pages"], 3)
        plan, = self.invoke("plan", "--byte-offset", 3, "--max-sequences", 4, "--template", "plain",
                            "--kv-budget", "24KiB", "--prefix-pages", 4, "--cache-dtype", "bf16")
        self.assertEqual(plan["cache"]["pages"], 36)
        self.assertEqual(plan["cache"]["resident_bytes"], 36 * 512)
        self.assertEqual(plan["chat_template"], "plain")

    def test_tokens(self):
        one, = self.invoke("tokenize", "--byte-offset", 3, "--prompt", "一", "--bos")
        self.assertEqual(one["tokens"], [1, *[b+3 for b in "一".encode()]])
        two, = self.invoke("tokenize", "--byte-offset", 3, "--ids", ",".join(map(str, one["tokens"])))
        self.assertEqual(two["text"], "一")

    def test_parallel_plan_without_shared_library(self):
        plan, = self.invoke("plan", "--byte-offset", 3, "--tensor-parallel", 3,
                            "--pipeline-parallel", 2, "--rank-order", "5,0,1,4,2,3",
                            "--stage-lengths", "1,1", "--microbatches", 2)
        self.assertEqual(plan["parallel"]["layout"]["mesh"]["ranks"], 6)
        self.assertEqual(plan["parallel"]["layout"]["mesh"]["groups"]["pipeline"][0], [5, 4])
        self.assertEqual(plan["parallel"]["microbatches"], 2)
        self.invoke("plan", "--byte-offset", 3, "--expert-parallel", 2, code=2)
        self.invoke("plan", "--byte-offset", 3, "--tensor-parallel", 3, "--rank-resident-bytes", 12, code=2)
        self.invoke("plan", "--byte-offset", 3, "--verify-ccl", code=2)
        self.invoke("plan", "--byte-offset", 3, "--stage-lengths", "2", code=2)

    def test_expert_options(self):
        path = self.target / "config.json"
        for flags in (("--native-experts",), ("--expert-cache", "1KiB"), ("--expert-workers", 3),
                      ("--host-experts", path), ("--host-experts", path, "--pipeline-parallel", 2),
                      ("--native-experts", "--native-library", path, "--native-module", path,
                       "--expert-workers", 2)):
            with self.subTest(flags=flags):
                self.invoke("plan", "--byte-offset", 3, *flags, code=2)

    def test_constrained_pattern_generation(self):
        args = ["--prompt", "test", "--byte-offset", 3, "--max-tokens", 9, "--temperature", 0,
                "--guided-regex", r"(Tag|ID):\d{2,5}"]
        normal, = self.invoke("generate", *args)
        expected = normal["choices"][0]["text"]
        self.assertRegex(expected, r"^(Tag|ID):\d{2,5}$")
        draft, = self.invoke("generate", *args, "--speculate", 3, "--draft", self.target)
        self.assertEqual(draft["choices"][0]["text"], expected)
        self.assertEqual(draft["usage"], normal["usage"])
        self.assertEqual(draft["usage"]["completion_tokens"], min(9, len(expected) + 1))
        self.invoke("generate", *args, "--guided-choice", "ID:22", code=2)
        self.invoke("generate", "--ids", "1,4", "--guided-regex", "", code=2)

    def test_generate_json_schema(self):
        schema = self.dir / "schema.json"
        schema.write_text(json.dumps({"type": "object", "properties": {"ready": {"type": "boolean"}},
                                      "required": ["ready"]}))
        args = ["--json-schema", schema, "--byte-offset", 3, "--max-tokens", 16, "--prompt", "Ready?"]
        output, = self.invoke("generate", *args)
        value = json.loads(output["choices"][0]["text"])
        self.assertEqual(list(value), ["ready"])
        self.assertIs(type(value["ready"]), bool)
        self.invoke("generate", *args, "--guided-regex", "x", code=2)
        self.invoke("generate", "--ids", "1", "--json-schema", schema, code=2)
        schema.write_text("invalid schema")
        self.invoke("generate", *args, code=2)

    def test_raw_generate(self):
        options = ["--ids", "1,5,8", "--max-tokens", 10, "--logprobs", 2, "--audit"]
        raw, = self.invoke("generate", *options)
        other, = self.invoke("generate", *options, "--speculate", 4, "--draft", self.target,
                             "--draft-seed", 82, "--draft-kv-budget", "64KiB")
        self.assertEqual(other["tokens"], raw["tokens"])
        self.assertGreater(other["usage"]["accepted"], 0)
        self.assertEqual(len(raw["scores"]), len(raw["tokens"]))
        chunks = self.invoke("generate", *options, "--stream")
        self.assertEqual(raw["usage"], chunks[-1]["usage"])
        self.assertEqual(raw["tokens"], [i for c in chunks for i in c["tokens"]])

    def test_generate(self):
        chat = self.dir / "chat.json"
        chat.write_text(json.dumps({"messages": [{"role": "user", "content": "Hello"}]}))
        options = ["--byte-offset", 3, "--max-tokens", 6, "--guided-choice", "β", "--logprobs", 2]
        record, = self.invoke("generate", *options, "--prompt", "Hi")
        self.assertEqual(record["choices"][0]["text"], "β")
        encoded, = self.invoke("tokenize", "--byte-offset", 3, "--messages", chat, "--template", "plain")
        events = self.invoke("generate", *options, "--messages", chat, "--template", "plain", "--stream")
        self.assertEqual(events[-1]["usage"]["prompt_tokens"], encoded["count"])
        self.assertEqual(events[-1]["choices"], [])
        text = "".join(e["choices"][0]["delta"].get("content", "") for e in events[:-1])
        self.assertEqual(text, "β")

    def test_scoring(self):
        score, = self.invoke("score", "--ids", "1,2,3,4", "--prefix", 2, "--examples", 5, "--top", 3)
        self.assertEqual(score["tokens"], 2)
        self.assertEqual(len(score["examples"][0]["alternatives"]), 3)
        text, = self.invoke("score", "--prompt", "a", "--byte-offset", 3, "--bos")
        self.assertEqual(text["tokens"], 1)
        rank, = self.invoke("rank", "--prompt", "a", "--byte-offset", 3, "--choice", "b", "--choice", "d")
        ids, = self.invoke("rank", "--ids", "100", "--choice-ids", "101", "--choice-ids", "103")
        self.assertEqual(rank, ids)
        rows = self.dir / "inputs.jsonl"
        rows.write_text('{"document":[1,2,3,4],"prefix":2}\n{"prompt":[100],"choices":[[101],[103]]}\n')
        doc, answer, final = self.invoke("evaluate", rows, "--ids-only")
        self.assertAlmostEqual(doc["logprob"], score["logprob"])
        self.assertEqual(answer["winner"], rank["winner"])
        self.assertEqual(final["questions"], 1)
        self.assertEqual(final["documents"], 1)
        self.assertEqual(final["tokens"], 2)

    def test_batch(self):
        rows = self.dir / "requests.jsonl"
        job = {"prompt": "test", "guided_choice": ["ok"]}
        rows.write_text("\n".join(map(json.dumps, (job, {"prompt": 1}, dict(job, stream=True)))))
        events = self.invoke("batch", rows, "--byte-offset", 3, "--keep-going", code=1)
        self.assertEqual(events[0]["response"]["choices"][0]["text"], "ok")
        self.assertEqual(events[1]["line"], 2)
        self.assertIn("error", events[1])
        self.assertEqual(events[2]["chunk"]["choices"][0]["text"], "o")
        self.assertTrue(events[-2]["done"])
        self.assertEqual(events[-1], {"completed": 2, "failed": 1})

    def test_validation(self):
        for cmd in [
            ("generate", "--prompt", "a", "--byte-offset", 3, "--template", "plain", "--system", "hello"),
            ("tokenize", "--prompt", "a", "--byte-offset", 3, "--template", "plain"),
            ("generate", "--messages", "unused", "--bos", "--template", "plain"),
            ("tokenize", "--ids", "1", "--bos", "--byte-offset", 3),
            ("generate", "--ids", "1", "--batch-delay", 0.001),
            ("generate", "--ids", "1", "--max-requests", 4),
            ("generate", "--ids", "1", "--name", "aigpu"),
            ("generate", "--ids", "1", "--native-library", "bad", "--native-module", "bad",
             "--query-tile", 32),
            ("generate", "--ids", "1", "--byte-offset", 3),
            ("generate", "--ids", "1", "--draft-seed", 3),
            ("generate", "--ids", "1,9999"),
            ("generate", "--ids", "1", "--native-blocks", 1),
            ("generate", "--ids", "1", "--draft", self.target),
            ("generate", "--messages", self.dir / "missing", "--template", "plain"),
            ("generate", "--prompt", "hi", "--byte-offset", 3, "--stop", "ok", "--guided-choice", "y"),
            ("plan", "--byte-offset", 3, "--kv-budget", 24),
            ("score", "--ids", "0"),
            ("rank", "--ids", "1", "--choice", "text"),
            ("serve", "--listen", "0.0.0.0"),
            ("serve", "--api-key-env", "AIGPU_UNIT_TEST_MISSING_KEY"),
        ]:
            with self.subTest(argv=cmd):
                self.invoke(*cmd, code=2)

    def test_process_output_isolation(self):
        script = """
import atexit, os, sys
from aigpu_serve.__main__ import run
from aigpu_serve import cli
old = cli._inspect
def native_diagnostic(args, target):
    os.write(1, b'progress warning\\n')
    atexit.register(os.write, 1, b'closing library\\n')
    return old(args, target)
cli._inspect = native_diagnostic
sys.exit(run())
"""
        data = subprocess.run([sys.executable, "-W", "error", "-c", script, "inspect", self.target],
                              capture_output=True, check=True, timeout=20)
        self.assertEqual(json.loads(data.stdout)["context"], 128)
        self.assertEqual(data.stderr, b"progress warning\nclosing library\n")

    def test_local_process(self):
        key = "test-only-012345"
        env = dict(os.environ, AIGPU_UNIT_TEST_KEY=key)
        command = [sys.executable, "-W", "error", "-m", "aigpu_serve", "serve", str(self.target),
                   "--port", "0", "--byte-offset", "3", "--api-key-env", "AIGPU_UNIT_TEST_KEY",
                   "--template", "plain", "--name", "test/b2"]
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as process:
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    self.assertTrue(selector.select(timeout=20))
                line = process.stdout.readline()
                if not line:
                    self.fail(process.communicate(timeout=5)[1])
                info = json.loads(line)
                self.assertTrue(info["authentication"])
                self.assertNotIn(key.encode(), line)
                uri = urlsplit(info["base_url"])
                conn = HTTPConnection(uri.hostname, uri.port, timeout=10)
                try:
                    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
                    data = {"model": info["model"], "prompt": "Hi", "guided_choice": ["test"]}
                    conn.request("POST", uri.path + "/completions", json.dumps(data), headers)
                    response = conn.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(json.load(response)["choices"][0]["text"], "test")
                finally:
                    conn.close()
                process.send_signal(signal.SIGTERM)
                out, err = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0, err)
                self.assertEqual(json.loads(out)["status"], "stopped")
                self.assertNotIn(key.encode(), out + err)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
