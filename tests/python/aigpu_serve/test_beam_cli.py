# SPDX-License-Identifier: Apache-2.0
"""Local beam output, resource admission and JSON Lines recovery."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aigpu_serve import Decoder, ModelConfig, NumericalError, Request, Sampling
from aigpu_serve.adapters import save_peft
from aigpu_serve.beam import BeamOptions, beam_search
from aigpu_serve.cli import main

from adapter_fixture import make_adapter
from model_fixture import base, export


class BeamCommands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = TemporaryDirectory()
        cls.addClassCleanup(root.cleanup)
        cls.folder = Path(root.name)
        cls.model = cls.folder / "llama"
        data = base(vocab_size=259, max_position_embeddings=128, num_hidden_layers=1)
        export(cls.model, data, max_shard_bytes=16384)
        config = ModelConfig.from_dict(data)
        cls.adapter = make_adapter(config, seed=82, strength=.28, base_model="tiny/decoder")
        save_peft(cls.folder / "sports", cls.adapter)
        cls.manifest = cls.folder / "adapters.json"
        cls.manifest.write_text(json.dumps({
            "version": 1, "base_model": "tiny/decoder",
            "adapters": {"team": {"directory": "sports"}},
            "models": {"sports/v1": [{"adapter": "team"}]},
        }))

    def run_cli(self, *args, command="beam", status=0, error=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([command, str(self.model), *map(str, args)])
        self.assertEqual(code, status, (args, out.getvalue(), err.getvalue()))
        if error is None:
            self.assertEqual(err.getvalue(), "")
        else:
            self.assertEqual(json.loads(err.getvalue())["error"]["code"], error)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def corpus(self, docs, *args, **kw):
        source = self.folder / "jobs.jsonl"
        source.write_text("\n" + "\n".join(json.dumps(data) for data in docs) + "\n")
        return self.run_cli("--byte-offset", 3, source, *args, command="beam-batch", **kw)

    def test_raw_matches_api(self):
        flags = ("--ids", "1,51,22", "--width", 3, "--results", 3, "--length-penalty", .4,
                 "--audit", "--max-tokens", 6, "--prefill-chunk", 2, "--decode-batch", 2, "--logprobs", 2)
        report, = self.run_cli(*flags)
        job = Request("gold", (1, 51, 22), Sampling(max_tokens=6, eos=(2,), top_logprobs=2))
        with Decoder.open(self.model) as model:
            reference = beam_search(model, job, BeamOptions(width=3, results=3, length_penalty=.4,
                                                           prefill_chunk=2, decode_batch=2))
        self.assertEqual(report["usage"]["calls"], reference.usage.calls)
        self.assertEqual(report["reservation"]["pages"], reference.reservation.pages)
        for index, (row, path) in enumerate(zip(report["choices"], reference.items, strict=True)):
            self.assertEqual(row["index"], index)
            self.assertNotIn("text", row)
            self.assertEqual(row["scores"], [choice.as_record() for choice in path.choices])
            self.assertEqual(row["score"], path.score)
            self.assertEqual(row["parents"], list(path.parents))
            self.assertEqual(row["tokens"] + row["stop_tokens"], list(path.ids))
        *events, final = self.run_cli(*flags, "--stream")
        self.assertEqual(final, report)
        self.assertTrue(all("text" not in event for event in events))
        self.assertEqual([i for e in events for i in e["tokens"]], report["choices"][0]["tokens"])

    def test_multibyte_deltas_and_json(self):
        *events, final = self.run_cli("--prompt", "go", "--byte-offset", 3, "--max-tokens", 8,
                                      "--guided-regex", "鹿(β|ç|犬)", "--width", 4, "--results", 4,
                                      "--stream", "--logprobs", 2, "--audit")
        self.assertEqual([event["round"] for event in events], list(range(1, len(events)+1)))
        self.assertEqual(events[0]["text"], "")
        self.assertEqual(events[2]["text"], "鹿")
        self.assertEqual({item["text"] for item in final["choices"]}, {"鹿β", "鹿ç", "鹿犬"})
        self.assertEqual("".join(event["text"] for event in events), final["choices"][0]["text"])
        self.assertEqual(sum(len(event["tokens"]) for event in events), len(final["choices"][0]["tokens"]))
        self.assertTrue(all(item["finish_reason"] == "stop" and item["stop_tokens"] == [2]
                            for item in final["choices"]))

        path = self.folder / "schema.json"
        path.write_text(json.dumps({"enum": ["abc", "αβ", "ab"]}))
        report, = self.run_cli("--byte-offset", 3, "--prompt", "Test", "--json-schema", path,
                               "--width", 3, "--results", 3, "--logprobs", 0)
        self.assertEqual({json.loads(c["text"]) for c in report["choices"]}, {"abc", "αβ", "ab"})
        for row in report["choices"]:
            self.assertEqual(len(row["scores"]), row["scored_tokens"])
            self.assertEqual(row["scores"][-1]["token"], 2)
            self.assertEqual(row["scores"][-1]["top_logprobs"], [])

    def test_adapter_raw_and_chat(self):
        args = ("--adapter-manifest", self.manifest, "--variant", "sports/v1", "--results", 2)
        raw, = self.run_cli(*args, "--ids", "1,78", "--max-tokens", 4)
        self.assertEqual(raw["model"], "sports/v1")
        self.assertEqual(raw["adapters"][0]["fingerprint"], self.adapter.fingerprint)
        plain, = self.run_cli("--ids", "1,78", "--results", 2, "--max-tokens", 4)
        self.assertNotEqual(plain["choices"], raw["choices"])
        chat = self.folder / "messages.json"
        chat.write_text(json.dumps({"messages": [{"role": "user", "content": "Pick a side."}]}))
        report, = self.run_cli(*args, "--template", "plain", "--byte-offset", 3, "--messages", chat,
                               "--guided-choice", "our", "--guided-choice", "their")
        self.assertEqual(report["adapters"], raw["adapters"])
        self.assertEqual({item["text"] for item in report["choices"]}, {"our", "their"})

    def test_jsonl_scope_and_aggregates(self):
        first = {"prompt": "n", "guided_choice": ["on", "off"], "stream": True,
                 "search": {"width": 3, "results": 2, "stopping": "never"}}
        second = {"messages": [{"role": "user", "content": "binary"}],
                  "guided_json": {"type": "boolean"}, "search": {"length_penalty": -.5}}
        *rows, totals = self.corpus([first, second], "--width", 4, "--results", 3,
                                   "--template", "plain", "--audit")
        left, right = [r for r in rows if r["type"] == "result"]
        self.assertEqual((left["line"], right["line"]), (2, 3))
        self.assertEqual(left["search"]["width"], 3)
        self.assertEqual(right["search"]["width"], 4)
        self.assertEqual(right["search"]["length_penalty"], -.5)
        self.assertEqual({r["text"] for r in right["choices"]}, {"false", "true"})
        self.assertEqual(totals["completed"], 2)
        self.assertEqual(totals["failed"], 0)
        self.assertEqual(totals["peak_pages"], max(r["usage"]["peak_pages"] for r in (left, right)))
        for key, value in totals["usage"].items():
            self.assertEqual(value, left["usage"][key] + right["usage"][key])
        self.assertEqual("".join(r["text"] for r in rows if r["type"] == "delta"),
                         left["choices"][0]["text"])

    def test_corpus_rejects_conflicts_and_continues(self):
        errors = [
            {"n": 2}, {"prompt": ["one", "two"]}, {"seed": 4}, {"echo": True}, {"priority": 1},
            {"stream": True, "stream_options": {"include_usage": False}},
            {"stop": "hide"}, {"search": None}, {"search": {"width": 5}},
            {"search": {"results": 2}}, {"search": {"width": 0}},
            {"search": {"audit": False}}, {"search": {"stopping": "fast"}},
            {"temperature": 0, "top_k": 3}, {"model": "unknown"},
        ]
        jobs = [{"prompt": "test", **kw} for kw in errors] + [{"prompt": "ok", "max_tokens": 1}]
        *bad, good, summary = self.corpus(jobs, "--keep-going", status=1)
        self.assertEqual([r["line"] for r in bad], list(range(2, len(errors) + 2)))
        self.assertTrue(all("error" in item and item["type"] == "error" for item in bad))
        self.assertEqual(good["type"], "result")
        self.assertEqual((summary["failed"], summary["completed"]), (len(errors), 1))
        self.assertEqual(summary["usage"]["calls"], 1)
        self.assertEqual(self.corpus(jobs, status=2, error="invalid_request"), [])

    def test_fail_fast_on_model_errors(self):
        with patch.object(Decoder, "forward", side_effect=NumericalError("invalid internal result")) as run:
            self.assertEqual(self.corpus([{"prompt": "a"}, {"prompt": "b"}], "--keep-going",
                                         status=1, error="nonfinite"), [])
            run.assert_called_once()

    def test_admission_before_forward(self):
        with patch.object(Decoder, "forward", side_effect=AssertionError("unexpected call")):
            for flags in (("--width", 0), ("--results", 6), ("--byte-offset", 3),
                          ("--json-schema", "absent.json"), ("--variant", "absent"),
                          ("--temperature", 0, "--top-p", .5)):
                with self.subTest(flags=flags):
                    self.assertEqual(self.run_cli("--ids", "1", *flags, status=2,
                                                  error="invalid_request"), [])
            for flags in (("--kv-budget", 10), ("--score-bytes", "1KiB"), ("--history-items", 1),
                          ("--width", 128, "--results", 128, "--max-tokens", 12, "--logprobs", 255)):
                with self.subTest(flags=flags):
                    self.assertEqual(self.run_cli("--ids", "1", *flags, status=2,
                                                  error="capacity_exceeded"), [])


if __name__ == "__main__":
    unittest.main()
