# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace
import hashlib
import json
import math
import os
import struct
import subprocess
import sys

from aigpu_ccl import Group, Session, checkpoint as v, rankbench as b, ranker as r, sparse as s
from aigpu_drm import Runtime

from bench_case import CORPUS, Directory, STUDY


def _digest(trainer, data, updates, depth=None):
    """Compute an independent observation from a single unpartitioned owner."""
    kind = b"RANS" if depth else b"RSTA"
    root = hashlib.sha256(b"AI-GPU/rankbench/v1" + kind + trainer.identity + struct.pack("<Q", updates))
    if depth:
        root.update(struct.pack("<I", depth))
    for name, array in data:
        raw = array.tobytes()
        shape = len(array), len(raw) // len(array)
        root.update(name.encode("ascii") + b"\0" + struct.pack("<QQ", *shape))
        for pos in range(0, len(raw), 8192):
            root.update(hashlib.sha256(raw[pos:pos + 8192]).digest())
    return root.hexdigest()


def observe(study, corpus, vault, result):
    """Restore under a different placement and read every optimizer and prediction bit."""
    runtime = Runtime(os.environ["AIGPU_DRM_LIB"])
    trainer = replace(study, phases=(b.Phase(1, 0),)).trainer(corpus)
    session, = Session.local(1, 719)
    with session, Group(session) as group, runtime.mock() as board:
        with board.open() as file, file.reserve() as lease:
            with trainer.restore(group, lease, vault, updates=result.updates) as restored:
                values = restored.output.inspect()
                values["control"] = trainer.optimizer.layout.control(result.updates)
                with restored.output.model() as model:
                    forward = model.arrays(bits=True)
                fields = [("weights", forward[trainer.table.name]), *sorted(values.items())]
                validation = trainer.evaluate(group, restored.output, cutoffs=study.cutoffs,
                                              capacity=1, keep=True)
                matches = validation.matches
                answers = [("ids", matches.ids), ("scores", matches.scores)]
                return b.Boundary(_digest(trainer, fields, result.updates),
                                  _digest(trainer, answers, result.updates, study.cutoffs[-1]))


class OwnershipChanges(Directory):
    def test_training_then_probe(self):
        result = b.run(STUDY, CORPUS, self.path, epoch=43)
        vault = v.Vault(self.path)
        self.assertEqual(result.boundary, observe(STUDY, CORPUS, vault, result))
        self.assertEqual(result.updates, 5)
        self.assertEqual((result.generation, result.revision), (2, 2))
        rows = json.loads(result.json())
        self.assertEqual(rows, result.as_dict())
        self.assertEqual(rows["format"], "aigpu.rankbench.v1")
        self.assertEqual(rows["cursor"]["boundary"]["state"], result.boundary.state)
        self.assertEqual(rows["summary"]["targets"], 17)
        self.assertEqual(rows["cursor"]["vault_id"], vault.identity.hex())
        self.assertEqual(rows["summary"]["calls"], sum(row["calls"] for row in rows["phases"]))
        first, second, probe = rows["phases"]
        prior = None
        losses = []
        for ordinal, (phase, report) in enumerate(zip(STUDY.phases, rows["phases"], strict=True)):
            self.assertEqual(report["epoch"], 43 + ordinal)
            self.assertEqual(len(report["workers"]), phase.workers)
            children = {worker["pid"] for worker in report["workers"]}
            self.assertEqual(len(children), phase.workers)
            self.assertNotIn(os.getpid(), children)
            if prior is not None:
                self.assertEqual(prior["boundary"], report["before"]["boundary"])
                for group, found in zip(prior["quality"]["groups"],
                                        report["before"]["quality"]["groups"], strict=True):
                    self.assertEqual(group["name"], found["name"])
                    self.assertEqual(group["queries"], found["queries"])
                    for one, two in zip(group["cutoffs"], found["cutoffs"], strict=True):
                        self.assertAlmostEqual(one["recall"], two["recall"])
                        self.assertAlmostEqual(one["ndcg"], two["ndcg"])
                        self.assertEqual(one["catalog"]["positions"], two["catalog"]["positions"])
            self.assertGreater(report["wire_bytes"], report["data_payload"])
            wire = 0
            for op, stage in report["operations"].items():
                counts = [worker["operations"][op] for worker in report["workers"]]
                sent = sum(row["traffic"]["sent_bytes"] for row in counts)
                self.assertEqual(sent, stage["sent_bytes"])
                self.assertEqual(sum(row["traffic"]["received_bytes"] for row in counts), sent)
                self.assertEqual(stage["owner_wall"]["count"], phase.workers)
                self.assertTrue(all(entry["native_ns"] > 0 for entry in counts))
                wire += sent
            self.assertEqual(wire, report["wire_bytes"])
            if phase.updates:
                prior = report["after"]
                self.assertNotEqual(prior["boundary"], report["before"]["boundary"])
                training = report["training"]
                losses.append(training["mean_loss"] * training["counts"]["targets"])
                self.assertEqual(training["counts"]["targets"], report["owner_activity"]["targets"])
                self.assertEqual(report["files"]["published_bytes"], report["checkpoint_bytes"])
                self.assertEqual(report["operations"]["save"]["sent_payload"], 0)
        self.assertAlmostEqual(rows["summary"]["mean_loss"], math.fsum(losses) / 17)
        self.assertIsNone(probe["training"])
        self.assertEqual(probe["files"]["published_bytes"], 0)
        self.assertEqual(first["files"]["input_bytes"], 0)
        self.assertGreater(second["files"]["input_bytes"], 0)
        self.assertEqual(second["workers"][0]["activity"]["owner_fetches"], 0)
        self.assertGreater(second["workers"][0]["activity"]["targets"], 0)
        self.assertEqual(vault.compare(1, 2).equal, False)
        self.assertEqual(vault.audit().orphans, ())

    def test_uninterrupted_equivalence(self):
        once = replace(STUDY, phases=(b.Phase(2, 6),))
        reference = b.run(once, CORPUS, self.base / "continuous")
        first = b.run(replace(STUDY, phases=(b.Phase(2, 2),)), CORPUS, self.path)
        study = replace(STUDY, phases=(b.Phase(2, 4),), encoding=v.Encoding(4096, 0),
                        model=replace(STUDY.model, initial_seed=488), block_rows=2)
        result = b.resume(study, CORPUS, v.Vault(self.path), generation=1, updates=2,
                          boundary=first.boundary, epoch=87)
        self.assertEqual(result.updates, reference.updates)
        self.assertEqual(result.boundary, reference.boundary)
        summary = result.as_dict()["phases"][0]
        self.assertEqual(summary["compressed_frames"], 0)
        self.assertEqual(summary["training"]["last"], reference.as_dict()["phases"][0]["training"]["last"])

    def test_multiblock_restart(self):
        study = replace(STUDY, model=b.Model(500, 17, "bfloat16"),
                        phases=(b.Phase(2, 1), b.Phase(3, 0, (55, 219, 226), (2, 0, 1))),
                        block_rows=64)
        data = r.Sessions.from_sequences([[0, 1, 499, 5], [44, 8, 2]], 500)
        result = b.run(study, data, self.path)
        vault = v.Vault(self.path)
        self.assertEqual(result.boundary, observe(study, data, vault, result))
        rows = result.as_dict()
        first, second = rows["phases"]
        self.assertGreater(first["checkpoint_frames"], 8)
        self.assertGreater(second["files"]["extra_decoded_bytes"], 0)
        self.assertGreater(sum(worker["recovery"]["skipped"] for worker in second["workers"]), 0)
        cost = vault.estimate(study.trainer(data, 1).optimizer.layout.storage)
        self.assertEqual(sum(item.bytes for item in cost), second["files"]["input_bytes"])

    def test_unopposed_idle(self):
        data = r.Sessions.from_sequences([[0, 1, 0]], 2)
        study = b.Study(b.Model(2, 3), (b.Phase(3, 1, (0, 2, 0)),),
                        optimizer=s.Policy(s.SGD(), .01), cutoffs=(1, 2))
        result = b.run(study, data, self.path)
        row = result.as_dict()["phases"][0]
        self.assertEqual(row["training"]["counts"]["unopposed"], 1)
        self.assertEqual(row["training"]["mean_loss"], 0)
        self.assertEqual(row["workers"][2]["written"], 0)
        self.assertEqual(row["workers"][2]["before"]["start"], 1)
        self.assertEqual(row["owner_activity"]["learning_products"], 6)
        self.assertEqual(row["checkpoint_frames"], 2)

    def test_rejected_restarts_and_retention(self):
        once = replace(STUDY, phases=(b.Phase(1, 1),))
        empty = v.Vault.create(self.path, policy=v.Retention(entries=1))
        with self.assertRaises(v.Conflict):
            b.resume(once, CORPUS, empty, updates=1, generation=0)
        result = b.resume(once, CORPUS, empty, updates=0, generation=0)
        before = empty.catalog()
        other = r.Sessions.from_sequences([[0, 2, 7]], CORPUS.rows)
        with self.assertRaisesRegex(ValueError, "padding"):
            b.resume(once, other, empty, updates=1, generation=1)
        with self.assertRaises(v.Conflict):
            b.resume(once, CORPUS, empty, updates=1, generation=0)
        with self.assertRaises(v.Conflict):
            b.resume(once, CORPUS, empty, updates=0, generation=1)
        with self.assertRaises(v.Conflict):
            b.resume(once, CORPUS, empty, updates=2, generation=1)
        with self.assertRaises(v.Conflict):
            b.resume(replace(once, optimizer=s.Policy()), CORPUS, empty, updates=1, generation=1)
        with self.assertRaises(FileExistsError):
            b.run(STUDY, CORPUS, self.path)
        self.assertEqual(before, empty.catalog())
        current = b.resume(once, CORPUS, empty, updates=1, generation=1, boundary=result.boundary)
        self.assertEqual(current.updates, 2)
        self.assertEqual(empty.catalog().earliest, 2)
        self.assertEqual(empty.audit().orphans, ())


class Commands(Directory):
    def cli(self, *args, code=0):
        command = (sys.executable, "-W", "error", "-B", "-m", "aigpu_ccl.rankbench", *args)
        result = subprocess.run(command, check=False, capture_output=True, timeout=120, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        if not code:
            return json.loads(result.stdout)
        self.assertEqual(result.stdout, "")
        return result.stderr

    def test_example(self):
        self.prepare(replace(STUDY, phases=(b.Phase(1, 2),)))
        plan = self.cli("plan", self.config, self.data)
        result = self.cli("run", self.config, self.data, self.path, "--retain", "1")
        self.assertEqual(result["plan"], plan)
        cursor = result["cursor"]
        self.assertEqual(cursor["updates"], 2)
        before = self.cli("inspect", self.path, "--audit")
        self.assertEqual(before["audit"]["orphans"], 0)
        self.prepare(replace(STUDY, phases=(b.Phase(2, 0),)))
        args = ("resume", self.config, self.data, self.path, "--updates", "2", "--generation", "1")
        evidence = cursor["boundary"]
        verified = self.cli(*args, "--state", evidence["state"], "--answers", evidence["answers"])
        self.assertEqual(cursor, verified["cursor"])
        self.assertIsNone(verified["summary"]["mean_loss"])
        self.assertEqual(before, b.status(v.Vault(self.path), audit=True))
        self.assertIn("together", self.cli(*args, "--state", evidence["state"], code=2))

    def test_mismatched_observations_do_not_publish(self):
        once = replace(STUDY, phases=(b.Phase(1, 1),))
        self.prepare(once)
        result = b.run(once, CORPUS, self.path)
        for field, diagnostic in (("state", "model or optimizer state"), ("answers", "held-out predictions")):
            expected = replace(result.boundary, **{field: "0" * 64})
            stderr = self.cli("resume", self.config, self.data, self.path, "--updates", "1",
                              "--generation", "1", "--state", expected.state,
                              "--answers", expected.answers, code=1)
            self.assertIn(f"{diagnostic} changed across restart", stderr)
            self.assertIn("observed revision 1", stderr)
            self.assertEqual(v.Vault(self.path).catalog().latest, 1)

    def test_worker_veto_and_retry(self):
        study = b.Study(STUDY.model, (b.Phase(1, 1),), optimizer=s.Policy(s.SGD(), rate=1e12))
        self.prepare(study)
        error = self.cli("run", self.config, self.data, self.path, code=1)
        self.assertIn("training skipped", error)
        self.assertIn("observed revision 0", error)
        vault = v.Vault(self.path)
        self.assertEqual(vault.catalog().latest, 0)
        repair = replace(study, optimizer=s.Policy(s.SGD(), rate=.01))
        self.assertEqual(b.resume(repair, CORPUS, vault, generation=0, updates=0).revision, 1)
