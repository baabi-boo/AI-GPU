# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace
import json
import os
import unittest
from unittest.mock import patch

from aigpu_ccl import checkpoint as v, rankbench as b, ranker as r, sparse as s
from aigpu_ccl.rankbench import exchange, input

from bench_case import CORPUS, Directory, SESSIONS, STUDY


class Configuration(Directory):
    def test_defaults(self):
        raw = '{"model":{"rows":3,"width":10},"phases":[{"updates":1,"workers":2}]}'
        expected = b.Study(b.Model(3, 10), (b.Phase(2, 1),))
        self.assertEqual(b.parse(raw), expected)
        self.assertEqual(b.parse(raw.encode()), expected)
        self.assertEqual(b.parse(b.serialize(STUDY)), STUDY)

    def test_methods(self):
        for method in (s.AdaGrad(False, 1.5), s.AdamW(amsgrad=True),
                       s.Lion(.8, .9), s.SGD(.5, nesterov=True)):
            policy = s.Policy(method, rate=.125, decay=.05, schedule=s.Schedule(4, 50, .125))
            experiment = replace(STUDY, optimizer=policy)
            self.assertEqual(b.parse(b.serialize(experiment)), experiment)
        with self.assertRaises(ValueError):
            replace(STUDY, optimizer=s.Policy(s.FTRL()))

    def test_json_errors(self):
        for data in ("[]", "{}", b"\xff", b"\0", "true", '{"phases": [],"model": {}}',
                     '{"model":1,"model":2}', '{"v":1e1000}', '{"x":NaN}', '{"a":-Infinity}',
                     " " * input.MAX_STUDY + "{}", "[" * 5000 + "]" * 5000):
            with self.subTest(repr(data)[:50]), self.assertRaises(ValueError):
                b.parse(data)
        path = self.base / "large"
        path.write_bytes(b" " * (input.MAX_STUDY + 1))
        with self.assertRaisesRegex(ValueError, "exceeds"):
            b.load(path)

    def test_nested_unknown_keys(self):
        raw = b.record(STUDY)
        for key in ("model", "limits", "encoding", "optimizer", "objective"):
            values = {**raw, key: {**raw[key], "unknown": None}}
            with self.assertRaisesRegex(ValueError, "unknown"):
                b.parse(json.dumps(values))
        cases = (
            {"optimizer": {"schedule": {"epochs": 2}}},
            {"objective": {"context": {"history": 2}}},
            {"phases": [{"workers": 2, "updates": 1, "limit": 0}]},
            {"optimizer": {"name": "SGD", "method": {"beta1": .9}}},
            {"limits": 2}, {"optimizer": {"name": None}}, {"phases": [[]]},
            {"optimizer": {"name": "FTRL"}}, {"model": {"width": True}},
            {"objective": {"seed": True}}, {"cutoffs": [2, 2]}, {"mystery": "ignored"},
        )
        for fields in cases:
            with self.subTest(fields), self.assertRaises((ValueError, TypeError)):
                b.parse(json.dumps({**raw, **fields}))

    def test_placement_validation(self):
        for workers, updates, settings in (
            (0, 0, {}), (2, True, {}), (2, 65537, {}), (2, 1, {"lengths": [2, -3]}),
            (2, 3, {"permutation": (1, 1)}), (2, 1, {"leader": 2}), (2, 0, {"lengths": ()}),
            (129, 1, {}), (1, 2, {"permutation": [1]}),
        ):
            with self.assertRaises((ValueError, TypeError)):
                b.Phase(workers, updates, **settings)
        with self.assertRaises(ValueError):
            replace(STUDY, phases=(b.Phase(2, 1, lengths=(1, 2)),))
        with self.assertRaises(ValueError):
            b.Phase(2, 1, (1, 2)).table(STUDY.model)
        with self.assertRaises(ValueError):
            replace(STUDY, phases=(b.Phase(1, 0),) * 129)

    def test_limits(self):
        for limits in (dict(corpus_bytes=0), dict(shuffle_bytes=True), dict(arrays=1 << 33),
                       dict(system_bytes=4097), dict(socket_bytes=-1), dict(phase_ms=0),
                       dict(call_ms=86_400_001)):
            with self.assertRaises((ValueError, TypeError)):
                b.Limits(**limits)
        for fields in (dict(padding=-1), dict(rows=2), dict(dtype="float64"),
                       dict(initial_seed=1 << 65), dict(radius=0), dict(holdout=0)):
            with self.assertRaises(ValueError):
                replace(STUDY.model, **fields)
        with self.assertRaises(ValueError):
            replace(STUDY, model=replace(STUDY.model, minimum=4))
        with self.assertRaises(ValueError):
            replace(STUDY, cutoffs=(1, 16))

    def test_files(self):
        self.prepare()
        loaded = b.load(self.config)
        self.assertEqual(loaded, STUDY)
        corpus = b.sessions(loaded, self.data)
        self.assertEqual(corpus.fingerprint, CORPUS.fingerprint)
        self.data.write_bytes(b" 1\t02\t13\r\n3 4 7")
        self.assertEqual(b.sessions(loaded, self.data).items.tolist(), [1, 2, 13, 3, 4, 7])

    def test_bad_corpus(self):
        self.prepare()
        for data in (b"", b"\n", b"1 2 3\n\n", b"1 -1", b"1 02 15", b"1 2 00000000003", b"1",
                     b"1 2", b"1 2.0 3", b"1\n\x00", b"\xff\x00", b" " * (input.MAX_LINE + 1)):
            self.data.write_bytes(data)
            with self.assertRaises(ValueError):
                b.sessions(STUDY, self.data)
        self.prepare()
        with self.assertRaisesRegex(ValueError, "corpus"):
            b.sessions(replace(STUDY, limits=b.Limits(corpus_bytes=30)), self.data)

    def test_staging(self):
        exchange.stage(self.base, STUDY, CORPUS)
        vault = v.Vault.create(self.path)
        program = b.plan(STUDY, CORPUS)
        ticket = exchange.Ticket(0, 7, 0, 0, 0, str(self.path), vault.identity.hex(),
                                 program.trainer_id, program.corpus_id, program.sessions,
                                 program.events, None)
        path = exchange.launch(self.base, ticket)
        actual, study, trainer = exchange.join(path)
        self.assertEqual(actual, ticket)
        self.assertEqual(study, STUDY)
        self.assertEqual(trainer.identity.hex(), program.trainer_id)
        item_file = self.base / "items.u32"
        raw = item_file.read_bytes()
        for data in (raw[:-1], raw + b"\0", b"\x02" + raw[1:]):
            item_file.write_bytes(data)
            with self.assertRaises(ValueError):
                exchange.join(path)
        item_file.write_bytes(raw)
        changed = replace(STUDY, optimizer=s.Policy())
        (self.base / "study.json").write_text(b.serialize(changed), encoding="ascii")
        with self.assertRaisesRegex(ValueError, "recipe"):
            exchange.join(path)
        other = v.Vault.create(self.base / "different")
        with self.assertRaisesRegex(ValueError, "repository"):
            replace(ticket, directory=str(other.path)).open()

    def test_missing_library(self):
        with patch.dict(os.environ, AIGPU_DRM_LIB=""):
            with self.assertRaisesRegex(ValueError, "AIGPU_DRM_LIB"):
                b.run(STUDY, CORPUS, self.path)
            self.assertFalse(self.path.exists())


class Planning(unittest.TestCase):
    def test_epoch_tails(self):
        for batch in (1, 3, 4, 9, 19):
            modified = replace(STUDY, objective=replace(STUDY.objective, batch_size=batch))
            for start in (0, 4, 18, 123456789):
                program = b.plan(modified, CORPUS, updates=start)
                self.assertEqual(program.first_update, start)
                self.assertEqual(program.next_update, start + modified.updates)
                self.assertEqual(program.permutation_bytes, 4 * CORPUS.training)
                for i, plan in enumerate(program.phases):
                    trainer = modified.trainer(CORPUS, i)
                    for rank, owner in enumerate(plan.owners):
                        windows = [trainer.schedule.window(step, rank, len(plan.owners))
                                   for step in range(plan.first_update, plan.next_update)]
                        self.assertEqual(owner.targets, sum(w.local_size for w in windows))
                        work = sum(w.size for w in windows) * 7 * (owner.stop - owner.start)
                        self.assertEqual(owner.learning_products, work)
                        self.assertEqual((owner.start, owner.stop), trainer.table.interval(rank))

    def test_idle_and_partial_owners(self):
        plan = b.plan(STUDY, CORPUS)
        first, second, last = plan.phases
        self.assertEqual(first.training_targets, 9)
        self.assertEqual(second.owners[0].start, second.owners[0].stop)
        self.assertTrue(second.owners[0].optimizer_bytes)
        self.assertFalse(second.owners[0].weight_bytes)
        self.assertEqual(second.owners[2].stop, 15)
        self.assertEqual(second.owners[2].peak_pages_bytes, 2 * second.owners[2].state_pages_bytes)
        self.assertEqual(last.owners[0].peak_pages_bytes, last.owners[0].state_pages_bytes)
        self.assertEqual(last.training_targets, 0)
        self.assertFalse(any(o.checkpoint_frames for o in last.owners))

    def test_rejections(self):
        for limits in (b.Limits(system_bytes=4096), b.Limits(corpus_bytes=1),
                       b.Limits(arrays=1024), b.Limits(shuffle_bytes=40)):
            with self.assertRaises(ValueError):
                b.plan(replace(STUDY, limits=limits), CORPUS)
        with self.assertRaisesRegex(ValueError, "must train"):
            b.plan(replace(STUDY, phases=(b.Phase(2, 0),)), CORPUS)
        with self.assertRaises(ValueError):
            b.plan(STUDY, CORPUS, updates=(1 << 64) - 3)
        with self.assertRaisesRegex(ValueError, "catalog and split"):
            b.plan(STUDY, r.Sessions.from_sequences(SESSIONS, 20))
        with self.assertRaisesRegex(ValueError, "padding"):
            b.plan(STUDY, r.Sessions.from_sequences([[0, 1, 2]], 15))

    def test_dry_run_needs_no_library(self):
        with patch.dict(os.environ, AIGPU_DRM_LIB="", AIGPU_CCL_LIBRARY=""):
            document = b.plan(STUDY, CORPUS).as_dict()
        self.assertEqual(document["events"], 17)
        self.assertEqual(document["validation"], 4)
        self.assertEqual(document["batches"], 3)
