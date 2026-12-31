# SPDX-License-Identifier: Apache-2.0
"""Immutable global image selection, private outputs and failure boundaries."""

from copy import copy
import json
from pathlib import Path

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_drm as d
import aigpu_drm.store as st
from managed_case import Case, equal, schema, tensors


class Checkpoint(Case):
    def prepare(self, **kwargs):
        self.start(**kwargs)
        self.data = tensors()
        self.src = m.Placement.partition(schema(self.data), self.size)
        self.inputs = self.distribute(self.src, self.data)
        self.store = st.Store.create(self.runtime, self.path / "data")
        self.plan = m.Checkpoint(self.src, 1)

    def save(self, i, **options):
        if i == self.plan.root:
            options.update(store=self.store, scratch=self.leases[i])
        return self.plan.save(self.groups[i], self.inputs[i], **options)

    def read(self, i, plan, **options):
        return plan.load(self.groups[i], self.leases[i], store=self.store if i == plan.root else None,
                         **options)

    def test_publish_and_restore(self):
        self.prepare()
        first = self.run_ranks(lambda i: self.save(i, expected=0, generation=0, label="initial",
                                                   versions=self.inputs[i].versions(), call=c.Call(18)))
        for i, saved in enumerate(first):
            self.receipt(saved.receipt, i, 18)
            self.assertEqual(saved.token, m.Token.select(self.store.catalog()))
            self.assertEqual(saved.token.generation, 1)
            self.assertEqual(saved.token.label, "initial")
            self.assertEqual(saved.work, self.plan.collect.schedule.work(i))
            self.assertEqual(saved.receipt.stages[-1].kind, "published")
        second = self.run_ranks(lambda i: self.save(i, expected=1, label="copy"))
        self.assertEqual(self.store.audit().revisions, 2)
        self.assertTrue(self.store.catalog().lookup().incremental)
        with self.inputs[2].bundle() as group, group.at("bias") as value:
            value.write(np.full(3, -33, dtype="i1"))
        third = self.run_ranks(lambda i: self.save(i, expected=2, generation=2, incremental=False))
        self.assertFalse(self.store.catalog().lookup().incremental)
        modified = tensors()
        modified["bias"][6:] = -33
        with self.store.read() as image:
            equal(modified, image.arrays())
        dest = m.Placement.partition(schema(modified), 3, {"kernel": -1}, root=2)
        plan = m.Checkpoint(dest, 0)
        for selector, observed, expected in (("initial", first[0], self.data), (2, second[1], self.data),
                                              (0, third[2], modified)):
            results = self.run_ranks(lambda i: self.read(i, plan, revision=selector, generation=3))
            for i, result in enumerate(results):
                self.receipt(result.delivery.receipt, i, 0)
                self.assertEqual(result.token.checksum, observed.token.checksum)
                self.assertEqual(result.token.generation, 3)
                self.assertEqual(result.token.revision, observed.token.revision)
                with copy(result) as held:
                    result.close()
                    equal(held.shard.arrays(), dest.local(i).extract(expected))
            for board in self.boards:
                board.audit()

    def test_lost_acknowledgement(self):
        self.prepare()
        root = self.plan.root
        session = self.sessions[root]

        class CancelAfterPublication(st.Store):
            def capture(self, bundle, **options):
                published = super().capture(bundle, **options)
                session.abort()
                return published

        self.store = CancelAfterPublication(self.runtime, self.path / "data")
        errors = self.reject(lambda i: self.save(i, expected=0), (m.Published,))
        self.assertEqual(errors[root].publication.latest.number, 1)
        reopened = st.Store(self.runtime, self.path / "data")
        with reopened.read(1) as image:
            equal(image.arrays(), self.data)

    def test_stale(self):
        self.prepare()
        self.run_ranks(lambda i: self.save(i, expected=0))
        self.reject(lambda i: self.save(i, expected=0), (st.Conflict,))
        self.assertEqual(self.store.audit().revisions, 1)

    def test_stale_generation(self):
        self.prepare()
        self.run_ranks(lambda i: self.save(i, expected=0))
        self.reject(lambda i: self.read(i, self.plan, generation=0), (st.Conflict,))

    def test_missing(self):
        self.prepare()
        self.reject(lambda i: self.read(i, self.plan, revision="lost"), (KeyError,))

    def test_schema(self):
        self.prepare()
        self.run_ranks(lambda i: self.save(i, expected=0))
        self.data["bias"] = self.data["bias"].view("u1")
        plan = m.Checkpoint(m.Placement.partition(schema(self.data), 3), 1)
        self.reject(lambda i: self.read(i, plan), (ValueError,))
        self.assertEqual(self.store.audit().revisions, 1)

    def test_insufficient_metadata(self):
        self.prepare(limits=c.Limits(metadata_bytes=16))
        self.reject(lambda i: self.save(i, expected=0), (ValueError,))
        self.assertFalse(self.store.audit().revisions)

    def test_label_disagreement(self):
        self.prepare()
        self.reject(lambda i: self.save(i, expected=0, label="a" if i else "b"), (ValueError,))
        self.assertFalse(self.store.audit().revisions)

    def test_multiple_publishers(self):
        self.prepare()
        self.reject(lambda i: self.save(i, expected=0, store=self.store), (ValueError,))
        self.assertFalse(self.store.audit().revisions)

    def test_snapshot_rejection(self):
        self.prepare()
        guards = [part.versions() for part in self.inputs]
        with self.inputs[0].bundle() as group, group.at("bias") as tensor:
            tensor.write(tensor.read())
        self.reject(lambda i: self.save(i, expected=0, versions=guards[i]), (d.DriverError,))
        self.assertFalse(self.store.audit().revisions)
        for i, part in enumerate(self.inputs):
            equal(part.arrays(), self.src.local(i).extract(self.data))

    def test_encoding(self):
        for label in ("", "a", "a_" + "0" * 61):
            token = m.Token(3, 9, 789, 0xffffffff, label)
            self.assertEqual(m.Token.decode(token.encode()), token)
        for bad in (b"", b"x" * 64, token.encode() + b"0", token.encode()[:-1] + b"!"):
            with self.assertRaises(ValueError):
                m.Token.decode(bad)
        for invalid in ((0, 1, 1, 0), (3, 2, 1, 0), (1, 1, 0, 0), (1, 1, 1, 1 << 32)):
            with self.assertRaises(ValueError):
                m.Token(*invalid, "")

    def test_new_processes(self):
        script = Path(__file__).with_name("checkpoint_worker.py")
        token = None
        for mode, size, epoch in (("save", 3, 10), ("load", 2, 20)):
            worker = c.Worker.python(script, (mode, self.path))
            with c.Job.launch([worker] * size, epoch) as job:
                report = job.wait(90000).check()
            packets = []
            for i in range(size):
                path = self.path / f"report-{mode}-{i}.json"
                item = json.loads(path.read_text(encoding="ascii"))
                self.assertEqual(item["pid"], report.workers[i].pid)
                self.assertGreater(item["calls"], 2)
                ticket = m.Token(**item["token"])
                if token is None:
                    token = ticket
                self.assertEqual(token, ticket)
                packets.append(item)
            self.assertGreater(sum(x["sent"] for x in packets), 0)
            self.assertEqual(sum(x["sent"] for x in packets), sum(x["received"] for x in packets))
        store = st.Store(self.runtime, self.path / "state")
        self.assertEqual(token, m.Token.select(store.catalog()))
        with store.read("last") as image:
            equal(image.arrays(), tensors())
