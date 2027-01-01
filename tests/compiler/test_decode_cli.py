# SPDX-License-Identifier: Apache-2.0
"""Executable decoder workflows, pinned owner tables and raw safetensors proposals."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import hashlib
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aigpu_cc import InvalidIR, decode as d, frontend, routing
from aigpu_cc.decode.cli import main
from aigpu_cc.ir import loads
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.training.data import signature
from test_decode_simx import POLICY, chain, draw


class Workloads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schedule = chain()
        cls.plan = cls.schedule.plan
        cls.turn = cls.schedule.turns[0]
        cls.initial = cls.schedule.initial
        cls.model = cls.turn.model
        cls.prompt = d.Prompt(cls.initial, cls.model, cls.turn.requests, policy=POLICY)
        cls.response = cls.prompt.verify()
        cls.state = cls.response.after

    def setUp(self):
        sandbox = TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.requests = self.root/"requests.json"
        self.tokens = self.root/"tensors"
        self.cache = self.root/"cache"
        self.spec = self.root/"layer.json"
        self.deployment = self.root/"model"
        self.spec.write_bytes(self.plan.spec.dumps())
        self.digest = routing.Archive(self.model).write(self.deployment)
        self.cache_pin = d.save(self.state, self.cache)
        self.controls = {"requests": [
            {"key": "alice", "adapter": "red", "active": 2, "accept": 1, "action": "start"},
            {"key": "bob", "adapter": "blue", "active": 2, "action": "start", "position": 19},
        ]}
        self.requests.write_bytes(encode_json(self.controls))
        frontend.write_checkpoint(self.tokens, {r.key: r.tokens for r in self.turn.requests})
        self.source = ["--requests", self.requests, "--tokens", self.tokens,
                       "--rtol", POLICY.context.rtol, "--atol", POLICY.context.atol]
        self.previous = ["--cache", self.cache, "--cache-sha256", self.cache_pin]

    def invoke(self, command, *extra, error=None):
        args = [command, self.deployment, self.spec, "--sha256", self.digest, "--grouped", *extra]
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(list(map(str, args)))
        if error:
            self.assertEqual(rc, 1, err.getvalue())
            self.assertIn(error, err.getvalue())
            self.assertEqual(out.getvalue(), "")
        else:
            self.assertEqual(rc, 0, err.getvalue())
            return json.loads(out.getvalue())

    def test_all_status_and_export_modes(self):
        self.assertEqual(self.invoke("status")["snapshot_sha256"], self.initial.digest)
        status = self.invoke("status", *self.previous)
        self.assertEqual(status["snapshot_sha256"], self.state.digest)
        self.assertEqual(status["needs_reset"], [])
        target = self.root/"image.json"
        graph = self.invoke("graph", "-o", target)
        self.assertEqual(graph["plan_sha256"], self.plan.digest)
        self.assertEqual(loads(target.read_bytes()), self.plan.graph)
        path = self.root/"input"
        bound = self.invoke("inputs", *self.source, "-o", path)
        step = d.Step(self.initial, self.turn)
        self.assertEqual(bound["step_sha256"], step.digest)
        self.assertEqual(frontend.read_checkpoint(self.plan.graph, path), step.inputs)
        placed = self.invoke("plan", *self.source)
        self.assertEqual(placed["placements"][0]["accepted"], [1, 2, 0])
        self.assertEqual(placed["placements"][0]["start_positions"], [0, 19, 0])
        self.assertEqual(placed["prompt_sha256"], self.prompt.digest)
        updated = self.schedule.turns[-1].model
        self.deployment = self.root/"hot"
        self.digest = routing.Archive(updated).write(self.deployment)
        self.assertEqual(self.invoke("status", *self.previous)["needs_reset"], ["alice"])

    def test_retain_and_rewind(self):
        subset = self.root/"kept"
        record = self.invoke("retain", *self.previous, "--keys", "bob", "-o", subset)
        restored = d.load(self.plan, subset, expected_sha256=record["cache_sha256"])
        self.assertEqual(restored, self.state.retain(["bob"]))
        target = self.root/"back"
        lengths = self.root/"remove.json"
        lengths.write_text(json.dumps({"bob": 2}))
        after = self.invoke("rewind", *self.previous, "--lengths", lengths, "-o", target)
        undone = d.load(self.plan, target, expected_sha256=after["cache_sha256"])
        self.assertEqual(undone.lane("bob").position, 19)
        self.assertEqual(undone.lane("alice"), self.state.lane("alice"))

    def test_user_and_pinned_proposal(self):
        job = d.read_prompt(self.initial, self.model, self.requests, self.tokens, policy=POLICY)
        self.assertEqual(job, self.prompt)
        target = self.root/"packed"
        summary = self.invoke("pack", *self.source, "-o", target)
        pin = summary["proposal_sha256"]
        proposal = d.load_proposal(self.initial, self.model, target, expected_sha256=pin, policy=POLICY)
        self.assertEqual(proposal, job)
        ctx = self.root/"contexts"
        state = self.root/"after"
        report = self.invoke("check", "--proposal", target, "--proposal-sha256", pin,
                             "--atol", .001, "--rtol", .002, "--contexts", ctx, "--accepted-only",
                             "--trace", "alice", 3, 1, "--audit", "--cache-out", state)
        self.assertEqual(report["response_sha256"], self.response.digest)
        self.assertEqual(report["trace"]["position"], 1)
        self.assertEqual(report["isolation"]["queries"], 4)
        self.assertEqual(report["isolation_sha256"], d.audit(self.response).digest)
        self.assertEqual(d.load(self.plan, state, expected_sha256=report["cache_sha256"]), self.state)
        expected = self.response.accepted()
        graph = signature({k: t.type for k, t in expected.items()})
        self.assertEqual(frontend.read_checkpoint(graph, ctx), expected)
        with self.assertRaisesRegex(InvalidIR, "different predecessor"):
            d.load_proposal(self.state, self.model, target, expected_sha256=pin)
        with self.assertRaisesRegex(InvalidIR, "different predecessor"):
            d.load_proposal(self.initial, self.schedule.turns[-1].model, target, expected_sha256=pin)

    def test_pause_and_reset_without_tokens(self):
        controls = {"requests": [
            {"key": "alice", "adapter": "blue", "active": 0, "action": "reset"},
        ], "retire": ["bob"]}
        self.requests.write_bytes(encode_json(controls))
        job = d.read_prompt(self.state, self.model, self.requests)
        self.assertEqual(job.verify().after.cache.valid, (0, 0, 0))
        target = self.root/"paused"
        pin = d.save_proposal(job, target)
        self.assertFalse((target/"tokens").exists())
        self.assertEqual(d.load_proposal(self.state, self.model, target, expected_sha256=pin), job)
        with self.assertRaises(InvalidIR):
            d.write_contexts(job.verify(), self.root/"empty")
        with self.assertRaises(InvalidIR):
            d.load_proposal(self.state, self.model, target, expected_sha256=pin, max_bytes=0)
        self.invoke("check", "--requests", self.requests, *self.previous, "--contexts", self.root/"c",
                    error="no context tensors")
        self.invoke("check", *self.source, *self.previous, error="token checkpoint")

    def test_limits_before_reading_tokens(self):
        with patch.object(frontend, "read_checkpoint", side_effect=AssertionError("opened payload early")):
            with self.assertRaisesRegex(InvalidIR, "read limit"):
                d.read_prompt(self.initial, self.model, self.requests, self.tokens, max_bytes=31)
            with self.assertRaisesRegex(InvalidIR, "work budget"):
                d.read_prompt(self.initial, self.model, self.requests, self.tokens, limits=d.Limits(max_work=1))
            with self.assertRaisesRegex(d.Conflict, "existing sequence"):
                d.read_prompt(self.state, self.model, self.requests, self.tokens)
            for broken in ([], {}, {"requests": []}, {"requests": [None]},
                           {"requests": [], "reverse": True}, {"requests": [{"key": "x"}]}):
                self.requests.write_bytes(encode_json(broken))
                with self.assertRaises(InvalidIR):
                    d.read_prompt(self.initial, self.model, self.requests, self.tokens)
            for extra in ({"active": -1}, {"active": True}, {"accept": 3}, {"adaptor": "blue"},
                          {"adapter": "oops"}, {"position": 2**40-1}, {"active": 2**30}):
                spec = {"requests": [{**self.controls["requests"][0], **extra}]}
                self.requests.write_bytes(encode_json(spec))
                with self.assertRaises(InvalidIR):
                    d.read_prompt(self.initial, self.model, self.requests, self.tokens)
        self.requests.write_bytes(b'{"requests":[],"requests":[]}')
        with self.assertRaises(InvalidIR):
            d.read_prompt(self.initial, self.model, self.requests, self.tokens)

    def test_mismatched_checkpoint(self):
        for i, record in enumerate(({"alice": draw(6, (2, 4))},
                                    {"alice": draw(6, (2, 4)), "bob": draw(8, (1, 4))},
                                    {"alice": draw(7, (2, 4)), "bob": draw(1, (2, 4), "bf16")})):
            folder = self.root/f"other-{i}"
            frontend.write_checkpoint(folder, record)
            with self.assertRaises(InvalidIR):
                d.read_prompt(self.initial, self.model, self.requests, folder)
        target = self.root/"long"
        lengthy = replace(self.turn.requests[0], tokens=draw(19, (7, 4)))
        job = d.Prompt(self.initial, self.model, [lengthy])
        pin = d.save_proposal(job, target)
        self.invoke("inputs", "--proposal", target, "--proposal-sha256", pin, "-o", self.root/"bad",
                    error="single physical step")
        with self.assertRaisesRegex(InvalidIR, "digest"):
            d.load_proposal(self.initial, self.model, target, expected_sha256="0"*64)
        path = target/"tokens"/"model.safetensors"
        data = path.read_bytes()
        path.write_bytes(data[:-1]+bytes((data[-1]^1,)))
        with self.assertRaisesRegex(InvalidIR, "pinned checkpoint"):
            d.load_proposal(self.initial, self.model, target, expected_sha256=pin)

    def test_cache_pins_and_restoration(self):
        def restore(pin):
            return d.load(self.plan, self.cache, expected_sha256=pin)
        self.assertEqual(restore(self.cache_pin), self.state)
        for wrong in ("", None, "abcd", "0"*64):
            with self.assertRaises(InvalidIR):
                restore(wrong)
        with self.assertRaisesRegex(InvalidIR, "different program"):
            d.load(replace(self.plan, packing=d.Packing()), self.cache, expected_sha256=self.cache_pin)
        with self.assertRaises(InvalidIR):
            d.load(self.plan, self.cache, expected_sha256=self.cache_pin, max_bytes=1)
        with self.assertRaises(FileExistsError):
            d.save(self.state, self.cache)
        extra = self.cache/"extra"
        extra.write_bytes(b"x")
        with self.assertRaises(InvalidIR):
            restore(self.cache_pin)
        extra.unlink()
        manifest = self.cache/"owners.json"
        original = json.loads(manifest.read_bytes())
        for edit in (dict(key="bob"), dict(position=2), dict(adapter="unknown"),
                     dict(bank_sha256="a"*64), dict(origin=True), dict(epoch=2)):
            meta = {**original, "owners": [{**original["owners"][0], **edit}, original["owners"][1]]}
            raw = encode_json(meta)
            manifest.write_bytes(raw)
            with self.assertRaises(InvalidIR):
                restore(hashlib.sha256(raw).hexdigest())

    def test_explicit_and_exclusive_switches(self):
        self.invoke("check", *self.source, "--accepted-only", error="use --accepted-only")
        self.invoke("check", *self.source, "--cache", self.cache, error="supply --cache")
        self.invoke("check", *self.source, "--trace", "alice", 1, 2, error="valid sequence key")
        self.invoke("check", *self.source, "--trace", "bob", 4, 0, error="valid sequence key")
        self.invoke("check", *self.source, "--proposal-sha256", self.digest, error="supply --proposal")
        self.invoke("check", "--proposal", self.cache, "--proposal-sha256", self.digest,
                    "--tokens", self.tokens, error="use --tokens only")
        self.invoke("check", *self.source, "--read-bytes", 0, error="byte limit")
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            self.invoke("status", "--sha256", self.digest)
