# SPDX-License-Identifier: Apache-2.0
"""Exercise the opt-in file handoff from the operator and service interfaces."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_serve import InvalidRequest, ModelConfig, Request, Sampling
from aigpu_serve.adapters import save_peft
from aigpu_serve.cli import main
from aigpu_serve.deployment import Deployment, LocalCheckpoint, TextOptions
from aigpu_serve.http_server import HttpOptions, LocalServer
from aigpu_serve.kv_io import InvalidArchive, TransferLimits
from aigpu_serve.prefill import Ticket

from adapter_fixture import make_adapter
from model_fixture import base, export
from test_http import send


class ArchiveCommands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.model = Path(folder.name) / "model"
        config = base(vocab_size=259, max_position_embeddings=128)
        export(cls.model, config, max_shard_bytes=16384)
        cls.config = ModelConfig.from_dict(config)

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.archive = self.root / "prompt.kv"
        self.text = ["--byte-offset", 3, "--prompt", "hello"]
        self.raw = ["--ids", "1,5,4,3,2,1"]
        self.consume = ["--prefix-archive", self.archive]
        self.app = Deployment(LocalCheckpoint(self.model), text=TextOptions(byte_offset=3), audit=True)

    def invoke(self, cmd, *options, expected=0):
        argv = [cmd, *([] if cmd == "prefix-info" else [str(self.model)]), *map(str, options)]
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            actual = main(argv)
        self.assertEqual(actual, expected, (argv, out.getvalue(), err.getvalue()))
        if expected:
            self.assertFalse(out.getvalue())
            return json.loads(err.getvalue())["error"]["code"]
        self.assertFalse(err.getvalue())
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def issue(self, *flags):
        record, = self.invoke("prefill", *flags, "--output", self.archive)
        return record["ticket"]

    def test_diagnostics_exclude_prompt_and_pin_digest(self):
        record, = self.invoke("prefill", *self.text, "--leave", 2, "--output", self.archive,
                              "--durable", "--compression", 3, "--prefill-chunk", 2, "--audit")
        ticket = record["ticket"]
        self.assertEqual(record["prefill"]["calls"], 2)
        self.assertEqual(ticket["tokens"], 3)
        self.assertEqual(ticket["wire_bytes"], self.archive.stat().st_size)
        flags = ["--prefix-sha256", ticket["sha256"], "--archive-bytes", ticket["wire_bytes"]]
        info, = self.invoke("prefix-info", self.archive, *flags)
        self.assertNotIn("hello", json.dumps(info))
        self.assertNotIn("token_ids", info)
        self.assertEqual(info["compressed_pages"], 1)
        for key in ticket:
            self.assertEqual(info[key], ticket[key])
        response, = self.invoke("generate", *self.consume, *flags, "--prompt", "help", "--byte-offset", 3,
                                "--guided-choice", "x", "--max-tokens", 3)
        self.assertEqual(response["choices"][0]["text"], "x")
        self.assertEqual(response["usage"]["prompt_tokens_details"]["cached_tokens"], 3)
        for command in (("prefix-info", self.archive), ("generate", *self.consume, *self.text)):
            self.assertEqual(self.invoke(*command, "--prefix-sha256", "0"*64, expected=2),
                             "invalid_kv_archive")
            self.assertEqual(self.invoke(*command, "--archive-bytes", info["wire_bytes"]-1, expected=2),
                             "capacity_exceeded")

    def test_raw_and_stream_match_cold(self):
        sent = self.issue(*self.raw, "--page-size", 2, "--cache-dtype", "i8")
        args = [*self.raw, "--page-size", 2, "--cache-dtype", "i8", "--max-tokens", 5, "--logprobs", 1]
        gold, = self.invoke("generate", *args)
        regular, = self.invoke("generate", *args, *self.consume)
        events = self.invoke("generate", *args, *self.consume, "--stream")
        self.assertEqual(gold["tokens"], regular["tokens"])
        self.assertEqual(gold["tokens"], [x for chunk in events for x in chunk["tokens"]])
        self.assertEqual(events[-1]["usage"], regular["usage"])
        self.assertEqual(regular["usage"]["cached_tokens"], sent["tokens"])
        self.assertEqual(regular["usage"]["model_tokens"], gold["usage"]["model_tokens"]-sent["tokens"])
        self.invoke("generate", *self.raw, *self.consume, expected=2)  # geometry mismatch

    def test_adapter_manifest_and_chat(self):
        chat = self.root / "turn.json"
        chat.write_text(json.dumps({"messages": [{"role": "user", "content": "test"}]}))
        manifest = self.root / "catalog.json"
        save_peft(self.root / "adapter", make_adapter(self.config, base_model="tiny"))
        manifest.write_text(json.dumps({
            "version": 1, "base_model": "tiny", "adapters": {"a": {"directory": "adapter"}},
            "models": {"alternate": [{"adapter": "a"}]},
        }))
        prompt = ["--messages", chat, "--template", "plain", "--byte-offset", 3]
        flags = [*prompt, "--adapter-manifest", manifest, "--variant", "alternate"]
        record = self.issue(*flags)
        chunks = self.invoke("generate", *flags, *self.consume, "--stream", "--max-tokens", 3,
                             "--guided-choice", "Ω")
        self.assertEqual(chunks[-1]["usage"]["prompt_tokens_details"]["cached_tokens"], record["tokens"])
        self.assertEqual("".join(c["choices"][0]["delta"].get("content", "") for c in chunks[:-1]), "Ω")
        self.assertEqual(self.invoke("generate", *prompt, *self.consume, expected=2), "invalid_kv_archive")

    def test_refuse_conflicting_and_invalid_inputs(self):
        for extra in (["--variant", "other"], ["--leave", 0], ["--leave", 6], ["--compression", 10],
                      ["--bos"], ["--byte-offset", 0], ["--prefill-chunk", 0], ["--archive-bytes", 1]):
            self.invoke("prefill", *self.raw, "--output", self.archive, *extra, expected=2)
            self.assertFalse(self.archive.exists())
        self.invoke("generate", *self.text, "--prefix-sha256", "0"*64, expected=2)
        self.invoke("generate", *self.text, "--archive-bytes", 10000, expected=2)
        self.issue(*self.raw)
        blob = self.archive.read_bytes()
        self.invoke("prefill", *self.text, "--output", self.archive, expected=1)
        self.assertEqual(blob, self.archive.read_bytes())
        self.invoke("generate", *self.text, *self.consume, expected=2)
        self.invoke("generate", "--ids", "1,5,4,3,2", *self.consume, expected=2)
        self.archive.write_bytes(blob[:-9])
        self.invoke("prefix-info", self.archive, expected=2)

    def test_dispatch_group_snapshot_and_error_isolation(self):
        self.issue(*self.raw)
        ticket = Ticket.reopen(self.archive)
        first, other = (Request(name, (1, 5, 4, 3, 2, 8), Sampling(max_tokens=2)) for name in ("a", "b"))
        with self.app.serve(transfers=TransferLimits()) as api:
            dispatcher = api.dispatcher
            for bad in ({"c": ticket}, {"a": None}, [("a", ticket)], {"a": ticket, "b": ticket}):
                with self.assertRaises(InvalidRequest):
                    dispatcher.submit_many([first], prefixes=bad)
            chosen = {"b": ticket}
            with dispatcher.submit_many([first, other], prefixes=chosen) as stream:
                chosen.clear()
                results = stream.collect()
                self.assertEqual([r.require_success().usage.cached_tokens for r in results], [0, 5])
            self.archive.unlink()
            with dispatcher.submit(first, prefix=ticket) as stream:
                failed, = stream.collect()
                self.assertIsInstance(failed.error, InvalidArchive)
            valid, = dispatcher.generate([other])
            valid.require_success()
            self.assertTrue(dispatcher.wait_idle(5))
        with self.app.serve() as api:
            with self.assertRaises(InvalidRequest):
                api.dispatcher.generate([first], prefixes={"a": ticket})

    def test_many_samples_and_concurrent_consumers(self):
        self.issue(*self.text, "--leave", 2)
        ticket = Ticket.reopen(self.archive)
        body = {"model": "aigpu", "prompt": ["hello", "helm"], "max_tokens": 2,
                "n": 2, "guided_choice": ["X"]}
        with self.app.serve(transfers=TransferLimits()) as api:
            with ThreadPoolExecutor(max_workers=3) as pool:
                futures = [pool.submit(api.complete, body, prefix=ticket) for _ in range(3)]
                for task in futures:
                    response = task.result(timeout=30)
                    self.assertEqual(len(response["choices"]), 4)
                    self.assertEqual(response["usage"]["prompt_tokens_details"]["cached_tokens"], 6)
            chunks = list(api.stream(dict(body, stream=True, stream_options={"include_usage": True}),
                                     prefix=ticket))
            self.assertEqual(chunks[-1]["usage"]["prompt_tokens_details"]["cached_tokens"], 6)
            self.assertTrue(api.dispatcher.wait_idle(5))
            self.assertEqual(api.dispatcher.snapshot()["counters"]["prefix_imports"], 16)

    def test_no_public_archive_or_ticket_fields(self):
        self.issue(*self.text)
        body = {"model": "aigpu", "prompt": "hello", "max_tokens": 1}
        with self.app.serve(transfers=TransferLimits()) as api, LocalServer(api, HttpOptions(port=0)) as server:
            for field in ("prefix", "prefix_archive", "ticket", "prefix_sha256"):
                response, data = send(server, "/v1/completions", {**body, field: str(self.archive)})
                self.assertEqual(response.status, 400)
                self.assertNotIn(bytes(self.archive), data)
            response, data = send(server, "/v1/completions", body)
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(data)["usage"]["prompt_tokens_details"]["cached_tokens"], 0)


if __name__ == "__main__":
    unittest.main()
