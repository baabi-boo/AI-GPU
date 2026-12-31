# SPDX-License-Identifier: Apache-2.0
"""Audit completed experiments and reject partial or inconsistent evidence."""

from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json

from aigpu_ccl import checkpoint as cp, rankbench as b, rankcheck as c
from aigpu_ccl.rankbench.input import encode
from aigpu_ccl.rankcheck import archive, compare, trial

from paired_case import SESSIONS, SMALL, Work


@contextmanager
def edit(path, transform):
    original = path.read_bytes()
    path.write_bytes(transform(original))
    try:
        yield
    finally:
        path.write_bytes(original)


def corrupt(data):
    raw = bytearray(data)
    raw[-1] ^= 1
    return bytes(raw)


class Archive(Work):
    def test_publication_budget(self):
        # Admit the plan but leave too little room for the first worker receipt.
        template = c.plan(SMALL, SESSIONS)
        limit = len(template.json()) + 500
        options = c.Protocol(report_bytes=limit)
        job = c.plan(SMALL, SESSIONS, protocol=options)
        with self.assertRaises(c.Interrupted) as failure:
            job.execute(self.output)
        self.assertEqual(failure.exception.stage, "receipt 000-baseline")
        self.assertEqual(failure.exception.completed, ())
        self.assertIsInstance(failure.exception.__cause__, ValueError)
        self.assertFalse((self.output / "summary.json").exists())
        self.assertFalse((self.output / "000-baseline.json").exists())
        self.assertEqual(cp.Vault(self.output / "000-baseline").audit().catalog.latest, 1)
        with self.assertRaises(FileNotFoundError):
            c.audit(self.output, SESSIONS)
        with self.assertRaises(FileExistsError):
            job.execute(self.output)

    def test_create_once_and_total_cap(self):
        store = archive.Writer(self.output, c.Protocol())
        store.store("event.json", '{"id":1}')
        with self.assertRaises(FileExistsError):
            store.store("event.json", '{"id":2}')
        self.assertEqual((self.output / "event.json").read_text(), '{"id":1}')
        folder = self.root / "other"
        entry = archive.Writer(folder, c.Protocol(report_bytes=8))
        entry.store("event.json", '{"id":2}')
        with self.assertRaises(ValueError):
            entry.finish({"passed": True})
        self.assertFalse((folder / "summary.json").exists())

    def test_receipts_and_vault(self):
        job = c.plan(SMALL, SESSIONS)
        report = job.execute(self.output)
        pinned = report.sha256
        with self.assertRaisesRegex(ValueError, "summary digest"):
            c.audit(self.output, SESSIONS, expected="0" * 64)
        summary = self.output / "summary.json"
        self.assertEqual(hashlib.sha256(summary.read_bytes()).hexdigest(), pinned)
        alternate = report.as_dict()
        alternate["passed"] = not alternate["passed"]
        with edit(summary, lambda _: encode(alternate).encode()):
            with self.assertRaisesRegex(ValueError, "summary differs"):
                c.audit(self.output, SESSIONS)
        alternate = report.as_dict()
        alternate["files"][1]["name"] = "other.json"
        with edit(summary, lambda _: encode(alternate).encode()):
            with self.assertRaisesRegex(ValueError, "receipt changed"):
                c.audit(self.output, SESSIONS)
        for item in report.as_dict()["files"]:
            path = self.output / item["name"]
            with self.subTest(path=path), edit(path, corrupt):
                with self.assertRaisesRegex(ValueError, "receipt changed"):
                    c.audit(self.output, SESSIONS, expected=pinned)
        vault = cp.Vault(self.output / "000-baseline")
        payload = next(vault.path.glob("part-*.ags"))
        with edit(payload, corrupt), self.assertRaises(cp.Corrupt):
            c.audit(self.output, SESSIONS)
        self.assertEqual(c.audit(self.output, SESSIONS, expected=pinned), report)
        vault.resize(cp.Retention(), generation=1)
        with self.assertRaisesRegex(ValueError, "retention policy"):
            c.audit(self.output, SESSIONS)

    def test_admission_failure_preserves_source(self):
        prior = self.root / "origin"
        origin = b.run(SMALL, SESSIONS, prior)
        vault = cp.Vault(prior)
        failed = replace(origin.boundary, answers="0" * 64)
        start = c.Restart(vault.snapshot(), 1, failed)
        before = vault.audit()
        with self.assertRaises(c.Interrupted) as caught:
            c.run(SMALL, SESSIONS, self.output, start=start)
        self.assertIsInstance(caught.exception.__cause__, b.Interrupted)
        self.assertEqual(caught.exception.stage, "execution 000-baseline")
        self.assertFalse((self.output / "000-proposed").exists())
        self.assertEqual(vault.audit(), before)
        self.assertEqual(cp.Vault(self.output / "000-baseline").audit().catalog.entries,
                         before.catalog.entries)

    def test_measured_counters(self):
        tested = c.plan(SMALL, SESSIONS)
        tested.execute(self.output)
        slot = tested.envelope.slots[0]
        source = self.output / slot.name
        old = (self.output / (slot.name + ".json")).read_text()
        value = trial.verify(tested, slot, source, old)
        for field in ("wire_bytes", "targets", "published_bytes", "calls", "frames"):
            data = json.loads(old)
            data["summary"][field] += 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                trial.verify(tested, slot, source, encode(data))
        for field in ("calls", "frames", "epoch", "checkpoint_bytes", "data_payload"):
            data = json.loads(old)
            data["phases"][0][field] += 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                trial.verify(tested, slot, source, encode(data))
        for field, changed in (("rank", 1), ("pid", 0), ("pid", False)):
            data = json.loads(old)
            data["phases"][0]["workers"][0][field] = changed
            with self.subTest(field=field), self.assertRaises(ValueError):
                trial.verify(tested, slot, source, encode(data))
        data = json.loads(old)
        data["phases"][0]["training"]["digest"] = "abc"
        with self.assertRaises(ValueError):
            trial.verify(tested, slot, source, encode(data))
        data = json.loads(old)
        worker = data["phases"][0]["workers"][0]
        worker["operations"]["train"]["traffic"]["send_waits"] = -1
        with self.assertRaises(ValueError):
            trial.verify(tested, slot, source, encode(data))
        row = value.phases[0]
        self.assertTrue(compare._phase(0, row, row).equal)
        for field in ("state", "answers"):
            changed = json.loads(old)["phases"][0]
            changed["before"]["boundary"][field] = "1" * 64
            decision = compare._phase(0, row, changed)
            self.assertFalse(getattr(decision, field))
            self.assertFalse(decision.equal)
        changed = json.loads(old)["phases"][0]
        changed["after"]["quality"]["groups"][0]["queries"] += 1
        self.assertFalse(compare._phase(0, row, changed).quality)
        changed = json.loads(old)["phases"][0]
        changed["training"]["digest"] = "a" * 64
        self.assertFalse(compare._phase(0, row, changed).steps)
        changed["after"]["updates"] += 1
        with self.assertRaises(ValueError):
            compare._phase(0, row, changed)
