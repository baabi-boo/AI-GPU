# SPDX-License-Identifier: Apache-2.0
"""Pinned revisions, durable branch publication and actual cross-process restart."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import os
import stat
from threading import Barrier
from unittest.mock import patch

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.checkpoint as v
from aigpu_ccl.checkpoint import frames
import aigpu_ccl.managed as m
from managed_case import schema
from vault_case import Local


class Branch(Local):
    def setUp(self):
        super().setUp()
        self.target = self.path / "branch"

    def history(self):
        self.start(2)
        values = {"x": np.arange(33, dtype="f4")}
        plan = m.Placement.partition(schema(values), self.size)
        for i in range(4):
            fields = {"x": values["x"] + i}
            inputs = self.distribute(plan, fields)
            self.save(plan, inputs, expected=i, label=f"after-{i}")
        return values, plan

    def test_older_history(self):
        values, plan = self.history()
        before = self.vault.resize(v.Retention(entries=13), generation=4).catalog
        point = self.vault.snapshot("after-2", generation=5)
        self.assertEqual(point.generation, 5)
        self.assertEqual(point.entry, before.lookup(3))
        selection = point.select(history=2)
        self.assertEqual(selection.entries, before.entries[1:3])
        self.assertEqual(selection.policy, before.policy)
        self.assertEqual(selection.files, 6)
        self.assertEqual(selection.logical, 2 * values["x"].nbytes)
        result = point.branch(self.target, history=2)
        self.assertEqual(result.selection, selection)
        self.assertEqual(result.source, point)
        self.assertEqual(result.vault.path, self.target)
        self.assertEqual(result.tip.generation, 3)
        self.assertEqual(result.tip.entry, point.entry)
        self.assertNotEqual(result.vault.identity, self.vault.identity)
        observed = result.vault.audit()
        self.assertEqual(observed.frames, result.frames)
        self.assertEqual(observed.compressed, result.compressed)
        self.assertEqual(observed.logical, selection.logical)
        self.assertEqual(observed.catalog.earliest, 2)
        self.assertEqual(observed.catalog.latest, 3)
        self.assertEqual(observed.catalog.policy, before.policy)
        self.assertEqual(observed.catalog.bytes, selection.bytes)
        self.assertEqual(sum(item.files for item in result.verified), 6)
        self.assertEqual(sum(item.bytes for item in result.verified), selection.bytes)
        self.assertEqual(sum(item.logical for item in result.verified), selection.logical)
        self.assertFalse(observed.orphans)
        self.assertEqual(result.tip.inspect(), point.inspect())
        self.assertTrue(point.compare(result.tip).equal)
        for record in selection.entries:
            for name in record.files():
                original = self.vault.path / name
                file = self.target / name
                self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
                self.assertFalse(file.samefile(original))
                self.assertEqual(file.read_bytes(), original.read_bytes())
        self.assertEqual(self.vault.catalog(), before)
        self.vault.compact(generation=5)
        self.assertEqual(self.vault.catalog().earliest, 4)
        for revision in [2, 3]:
            expected = {"x": values["x"] + revision - 1}
            self.check(plan, expected, self.restore(plan, revision=revision, vault=result.vault))
        actual = self.distribute(plan, {"x": -values["x"]})
        self.save(plan, actual, vault=result.vault, expected=3, generation=3, label="changed")
        self.assertEqual(result.vault.catalog().latest, 4)
        self.assertFalse(self.vault.snapshot().compare(result.vault.snapshot()).equal)

    def test_preflight(self):
        self.history()
        snap = self.vault.snapshot(2)
        self.assertRaises(ValueError, snap.select, history=0)
        self.assertRaises(TypeError, snap.select, history=True)
        self.assertRaises(TypeError, snap.select, policy=4)
        self.assertRaises(ValueError, snap.branch, self.target, history=3)
        self.assertRaises(v.Full, snap.branch, self.target, history=2, policy=v.Retention(1))
        self.assertRaises(v.Full, snap.branch, self.target, policy=v.Retention(bytes=snap.entry.bytes-1))
        self.assertFalse(self.target.exists())
        self.assertRaises(ValueError, snap.branch, self.vault.path / "nested")
        self.assertRaises(FileExistsError, snap.branch, self.vault.path)
        policy = v.Retention(1, snap.entry.bytes)
        branch = snap.branch(self.target, policy=policy)
        self.assertEqual(branch.selection.headroom, 0)
        self.assertEqual(branch.vault.catalog().policy, policy)
        self.assertRaises(FileExistsError, snap.branch, self.target)
        self.assertEqual(branch.tip.verify(), snap.verify())

    def test_stale_source(self):
        _, plan, inputs, entry = self.publish(2, label="seed")
        snap = self.vault.snapshot(generation=1)
        self.assertEqual(snap.entry, entry)
        self.assertRaises(KeyError, self.vault.snapshot, "unknown")
        self.assertRaises(v.Conflict, self.vault.snapshot, generation=0)
        other = snap.branch(self.target)
        self.save(plan, inputs, expected=1)
        self.assertRaises(v.Conflict, snap.branch, self.path / "bad")
        self.assertFalse((self.path / "bad").exists())
        for fn in [snap.verify, snap.inspect, snap.select]:
            self.assertRaises(v.Conflict, fn)
        self.assertRaises(v.Conflict, snap.compare, other.tip)
        self.assertRaises(v.Conflict, other.tip.compare, snap)
        now = self.vault.snapshot(1)
        self.assertTrue(now.compare(other.tip).equal)
        self.assertRaises(v.Conflict, replace(now, entry=replace(entry, label="edited")).inspect)
        self.assertRaises(ValueError, replace, now, generation=0)
        self.vault.path.rename(self.path / "different")
        v.Vault.create(self.vault.path)
        self.assertRaises(OSError, now.verify)

    def test_corruption(self):
        _, _, _, entry = self.publish(2)
        snap = self.vault.snapshot()
        part = self.vault.path / list(entry.files())[-1]
        original = part.read_bytes()
        part.write_bytes(original[:-1] + bytes((original[-1] ^ 5,)))
        self.assertRaises(v.Corrupt, snap.verify)
        self.assertRaises(v.Corrupt, snap.branch, self.target)
        failed = v.Vault(self.target)
        self.assertFalse(failed.catalog().entries)
        self.assertTrue(failed.collect(generation=0, remove=True))
        self.assertFalse(failed.audit().orphans)
        part.write_bytes(original)
        self.assertEqual(snap.verify().entry, entry)
        other = self.path / "valid"
        part.rename(other)
        part.symlink_to(other)
        self.assertRaises(OSError, snap.branch, self.path / "links")
        self.assertEqual(v.Vault(self.path / "links").catalog().generation, 0)

    def test_post_copy_readback(self):
        self.publish(2)
        snap = self.vault.snapshot()
        original = frames._pwrite

        def damage(fd, data, offset):
            # Keep the file size fixed. Change a payload byte after a
            # real successful write to the target's owner file.
            original(fd, data, offset)
            if data.startswith(b"ACCLPRT1"):
                os.pwrite(fd, bytes((data[-1] ^ 1,)), len(data)-1)

        with patch.object(frames, "_pwrite", damage):
            self.assertRaises(v.Corrupt, snap.branch, self.target)
        branch = v.Vault(self.target)
        self.assertFalse(branch.catalog().entries)
        self.assertGreater(len(branch.collect(remove=True)), 0)
        self.assertEqual(snap.verify().entry, self.vault.catalog().lookup())

    def test_directory_sync(self):
        self.publish()
        snap = self.vault.snapshot()
        original = os.fsync
        directories = 0

        def interrupt(fd):
            nonlocal directories
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                directories += 1
                # Empty index, parent sync, then pre- and post-rename.
                if directories == 5:
                    raise OSError("target catalog sync interrupted")
            return original(fd)

        with patch.object(os, "fsync", interrupt):
            self.assertRaises(v.CommitUncertain, snap.branch, self.target)
        self.assertEqual(v.Vault(self.target).snapshot().verify(), snap.verify())
        self.assertFalse(self.vault.collect())

    def test_parallel(self):
        self.publish()
        snap = self.vault.snapshot()
        barrier = Barrier(2)

        def branch():
            barrier.wait(timeout=30)
            try:
                return snap.branch(self.target)
            except FileExistsError:
                return None

        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(branch) for _ in range(2)]
            results = [future.result(timeout=60) for future in jobs]
            self.assertEqual(results.count(None), 1)
            target = next(item.tip for item in results if item is not None)
            counters = [pool.submit(a.compare, b) for a, b in [(snap, target), (target, snap)]]
            self.assertTrue(all(job.result(timeout=60).passed for job in counters))

    def test_large_uncompressed(self):
        self.start(1)
        data = {"x": np.arange(1024 * 270, dtype="u4")}
        plan = m.Placement.partition(schema(data), 1)
        self.save(plan, self.distribute(plan, data), encoding=v.Encoding(4096, 0))
        tip = self.vault.snapshot()
        result = tip.branch(self.target)
        self.assertGreater(result.selection.bytes, 1 << 20)
        self.assertEqual(result.frames, 270)
        self.assertEqual(result.compressed, 0)
        self.assertTrue(tip.compare(result.tip).passed)

    def test_topology_experiment(self):
        script = Path(__file__).with_name("sparse_owner.py")

        def run(vault, size, epoch):
            worker = c.Worker.python(script, (vault.path, str(epoch)))
            with c.Job.launch([worker] * size, epoch + 421, socket_bytes=4096) as job:
                result = job.wait(90000).check()
            self.assertEqual(len(result.workers), size)
            self.assertEqual(vault.snapshot().inspect().schema.size, size)

        run(self.vault, 2, 1)
        base = self.vault.snapshot()
        other = base.branch(self.target)
        run(self.vault, 3, 2)
        run(other.vault, 4, 2)
        origin = self.vault.snapshot("epoch-1")
        expected = self.vault.snapshot()
        measured = other.vault.snapshot()
        self.assertEqual(expected.entry.generation, measured.entry.generation)
        self.assertNotEqual(expected.inspect().identity, measured.inspect().identity)
        self.assertFalse(origin.compare(expected).equal)
        self.assertTrue(expected.compare(measured).passed)
        self.assertTrue(expected.compare(measured, rules=v.Rules(v.Tolerance())).passed)
