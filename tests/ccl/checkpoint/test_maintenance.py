# SPDX-License-Identifier: Apache-2.0

from fractions import Fraction
import os

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.checkpoint as v
import aigpu_ccl.managed as m
from managed_case import schema, tensors
from vault_case import Local


class Maintenance(Local):
    def test_exclusive_path_and_identity(self):
        with self.assertRaises(FileExistsError):
            v.Vault.create(self.vault.path)
        self.assertEqual(v.Vault(self.vault.path).identity, self.vault.identity)
        self.assertEqual(self.vault.catalog().generation, 0)
        with self.assertRaises(KeyError):
            self.vault.inspect()
        with self.assertRaises(ValueError):
            self.vault.resize(v.Retention(), generation=0)
        old = self.path / "old"
        self.vault.path.rename(old)
        new = v.Vault.create(self.vault.path)
        self.assertNotEqual(new.identity, self.vault.identity)
        with self.assertRaises(OSError):
            self.vault.audit()
        os.replace(old / "catalog.ags", new.path / "catalog.ags")
        with self.assertRaises(v.Corrupt):
            new.catalog()

    def test_verify_parallel(self):
        values, src, _, entry = self.publish(5)
        record = self.vault.inspect()
        audit = self.vault.audit()
        self.assertEqual(audit.logical, src.logical_bytes)
        self.assertEqual(audit.logical, sum(value.nbytes for value in values.values()))
        for size in [1, 3, 7]:
            self.start(size)
            speeds = tuple(range(size, 0, -1))
            plan = v.Assignment(record, size, speeds=speeds)
            self.assertGreaterEqual(plan.peak, plan.average)
            self.assertEqual(plan.average, Fraction(entry.logical + record.stored, sum(speeds)))
            results = self.run_ranks(lambda i: self.vault.verify(
                self.groups[i], speeds=speeds, call=c.Call(512), leader=size-1))
            ranks = []
            for rank, result in enumerate(results):
                self.assertEqual(result.entry, entry)
                self.assertEqual(result.assignment, plan)
                self.assertEqual(result.frames, audit.frames)
                self.assertEqual(result.compressed_frames, audit.compressed)
                self.assertEqual(result.local.rank, rank)
                self.receipt(result.receipt, rank, 512)
                self.assertEqual(result.receipt.stages[-1].kind, "checked")
                ranks.extend(result.local.owners)
            self.assertEqual(sorted(ranks), list(entry.parts()))
        for weights in ((0, 1), (True, 2), (2,), [2, 1, 3]):
            with self.assertRaises((TypeError, ValueError)):
                v.Assignment(record, 2, speeds=weights)
        self.reject(lambda i: self.vault.verify(self.groups[i], speeds=[i+1] * self.size),
                    (ValueError,))

    def test_rewrite(self):
        values, src, _, first = self.publish(3, label="before")
        self.start(4)
        plan = m.Placement.partition(src.schema, 4, {"raw": 1, "dense": 2, "zz_complex": 1})
        target = v.Vault.create(self.path / "target")
        original = self.vault.estimate(plan)
        results = self.run_ranks(lambda i: self.vault.rewrite(
            self.groups[i], plan, expected=0, revision="before", generation=1, label="copy",
            destination=target, target_generation=0, encoding=v.Encoding(8192, 0),
            leader=3, call=c.Call(19)))
        for rank, result in enumerate(results):
            self.assertEqual(result.source, first)
            self.assertEqual(result.cost, original[rank])
            self.assertEqual(result.saved.entry.label, "copy")
            self.receipt(result.saved.receipt, rank, 19)
        self.assertEqual(target.audit().compressed, 0)
        self.check(plan, values, self.restore(plan, vault=target))
        self.run_ranks(lambda i: self.vault.rewrite(
            self.groups[i], plan, expected=1, revision=1, target_generation=1))
        self.assertEqual(self.vault.catalog().latest, 2)
        report = self.vault.compare("before", generation=2)
        self.assertTrue(report.equal)
        self.assertEqual(report.changed, 0)
        self.assertGreater(report.io, 0)
        self.assertGreater(report.arrays, 0)
        self.assertEqual(report.left.ranks, 3)
        self.assertEqual(report.right.ranks, 4)
        self.check(plan, values, self.restore(plan))
        with self.assertRaises(ValueError):
            self.vault.compare("before", budget=m.Budget(arrays=report.arrays - 1))
        with self.assertRaises(v.Conflict):
            self.vault.compare("before", generation=1)

    def test_comparison_coordinates(self):
        self.start()
        values = tensors()
        values["large"] = np.zeros((4, 65537), dtype="u1")
        first = m.Placement.partition(schema(values), self.size)
        last = m.Placement.partition(schema(values), self.size, {"kernel": 1, "large": 1})
        inputs = self.distribute(first, values)
        self.save(first, inputs)
        values["gain"].view("u4")[0] ^= 1
        values["gain"][1] = 0.
        values["large"][[3, 0, 0, 2], [1, 65536, 65535, 2]] = 19
        values["step"][...] = -18
        values["z"][2] += 2
        expected_bytes = {}
        for rank, shard in enumerate(inputs):
            updated = first.local(rank).extract(values)
            for key, field in shard.arrays().items():
                before = np.frombuffer(field.tobytes(), "u1")
                after = np.frombuffer(updated[key].tobytes(), "u1")
                expected_bytes[key] = expected_bytes.get(key, 0) + int(np.count_nonzero(before != after))
        self.save(last, self.distribute(last, values), expected=1)
        previous = None
        for geometry in [None, first, last.permute((2, 0, 1)), first.root(2)]:
            report = self.vault.compare(1, placement=geometry)
            self.assertFalse(report.equal)
            self.assertEqual(report.bytes, sum(expected_bytes.values()))
            self.assertEqual(report.changed, 8)
            fields = {diff.name: diff for diff in report.fields}
            for key, diff in fields.items():
                self.assertEqual(diff.bytes, expected_bytes[key])
                self.assertEqual(diff.elements, values[key].size)
            self.assertEqual(fields["large"].first, (0, 65535))
            self.assertEqual(fields["large"].last, (3, 1))
            self.assertEqual(fields["gain"].first, (0,))
            self.assertEqual(fields["gain"].last, (1,))
            self.assertEqual(fields["z"].first, (2,))
            self.assertEqual(fields["step"].last, ())
            self.assertIsNone(fields["bias"].first)
            if previous is not None:
                self.assertEqual(fields, previous)
            previous = fields

    def test_revision_guards_and_retention(self):
        values, placement, inputs, first = self.publish(label="a")
        result = self.vault.resize(v.Retention(2), generation=1)
        self.assertEqual(result.latest, first)
        self.assertEqual(result.deferred, ())
        self.assertEqual(result.catalog.generation, 2)
        self.assertEqual(self.vault.resize(v.Retention(2), generation=2), result)
        self.save(placement, inputs, expected=1, label="b", generation=2)
        second = self.vault.catalog().lookup("b")
        self.assertEqual(second.generation, 3)
        self.save(placement, inputs, expected=2, label="c")
        state = self.vault.catalog()
        self.assertEqual((state.earliest, state.latest), (2, 3))
        self.assertEqual(state.lookup(2), second)
        self.assertEqual(self.vault.audit().orphan_bytes, 0)
        self.assertFalse(any((self.vault.path / name).exists() for name in first.files()))
        with self.assertRaises(v.Conflict):
            self.vault.resize(v.Retention(4), generation=3)
        with self.assertRaises(v.Full):
            self.vault.resize(v.Retention(1, 2), generation=4)
        with self.assertRaises(v.Conflict):
            self.vault.compact(generation=3)
        with self.assertRaises(KeyError):
            self.vault.inspect("a")
        self.assertEqual(self.vault.catalog(), state)
        self.assertEqual(self.vault.compact(generation=4, earliest="b").catalog, state)
        compact = self.vault.compact(generation=4)
        self.assertEqual(compact.catalog.earliest, 3)
        self.assertEqual(compact.catalog.generation, 5)
        self.save(placement, inputs, expected=3, label="a", generation=5)
        self.assertEqual(self.vault.catalog().lookup("a").number, 4)
        self.check(placement, values, self.restore(placement, revision="c", generation=6))

    def test_byte_eviction(self):
        _, plan, inputs, entry = self.publish()
        self.vault.resize(v.Retention(4, entry.bytes), generation=1)
        self.save(plan, inputs, expected=1, generation=2)
        state = self.vault.catalog()
        self.assertEqual(state.bytes, entry.bytes)
        self.assertEqual(state.latest, state.earliest)
        self.assertEqual(self.vault.audit().catalog, state)

    def test_orphans(self):
        _, _, _, first = self.publish()
        ordinary = [".publishing-" + "1"*32, "part-" + "2"*32 + "-7f.ags",
                    "manifest-" + "3"*32 + ".ags"]
        directory = self.vault.path
        for name in ordinary:
            (directory / name).write_bytes(b"orphan")
        (directory / "notes").write_bytes(b"held")
        (directory / ("part-" + "2"*32 + "-80.ags")).touch()
        (directory / ("manifest-" + "4"*32 + ".ags")).mkdir()
        (directory / ("manifest-" + "5"*32 + ".ags")).symlink_to(directory / "notes")
        report = self.vault.audit()
        self.assertEqual(report.orphan_bytes, 18)
        self.assertEqual(tuple(item.name for item in report.orphans), tuple(sorted(ordinary)))
        self.assertTrue(report.orphans[0].temporary)
        self.assertEqual(report.orphans, self.vault.collect())
        self.assertEqual(report.orphans, self.vault.collect(generation=1, remove=True))
        self.assertEqual(self.vault.collect(), ())
        self.assertTrue((directory / "notes").exists())
        self.assertEqual(len(list(directory.iterdir())), len(tuple(first.files())) + 5)
