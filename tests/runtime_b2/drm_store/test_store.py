# SPDX-License-Identifier: Apache-2.0
"""Durability boundaries, replay, optimistic commits and retention."""

from concurrent.futures import ThreadPoolExecutor
from copy import copy
import os
from pathlib import Path
import select
import subprocess
import sys
from threading import Barrier

import numpy as np

import aigpu_drm as d
import aigpu_drm.store as st
import aigpu_drm.tensor as t
from fixture import Case, values


class Retention(Case):
    def test_creation(self):
        s = self.create()
        self.assertEqual(s.catalog(), st.Catalog(0, st.Policy(), ()))
        self.assertEqual(s.path, self.path)
        self.assertEqual(s.limits, d.ImageLimits())
        self.assertEqual(s.audit().revisions, 0)
        self.assertFalse(self.path.stat().st_mode & 0o077)
        with self.assertRaises(FileExistsError):
            self.create()
        with self.assertRaises(KeyError):
            s.read()
        with self.assertRaises(ValueError):
            s.resize(st.Policy(), generation=0)
        with self.assertRaises(TypeError):
            self.create(self.root / "invalid", policy=None)
        self.assertFalse((self.root / "invalid").exists())
        self.path.rename(self.root / "moved")
        self.create()
        with self.assertRaisesRegex(OSError, "changed"):
            s.catalog()

    def test_depth_reopen(self):
        s = self.create(policy=st.Policy(max_deltas=2))
        catalog = self.fill(s, 7)
        self.assertEqual(catalog.generation, 7)
        self.assertEqual(catalog.latest, 7)
        self.assertEqual(catalog.earliest, 1)
        self.assertLess(catalog.retained_bytes, catalog.full_bytes)
        self.assertEqual([entry.depth for entry in catalog.entries], [0, 1, 2, 0, 1, 2, 0])
        self.assertEqual(catalog.chain(6), catalog.entries[3:6])
        self.assertEqual(catalog.lookup("epoch-5").number, 5)
        again = st.Store(self.runtime, self.path)
        self.assertEqual(again.catalog(), catalog)
        for entry in catalog.entries:
            self.check(again, entry.label)
        self.check(again)
        report = again.audit()
        self.assertEqual(report.tensors, 7)
        self.assertEqual(report.logical_bytes, values(1).nbytes * 7)
        self.assertEqual(report.pages, 3 * 7)
        self.assertEqual(report.orphan_bytes, 0)
        with self.assertRaises(KeyError):
            again.read(8)
        with self.assertRaises(ValueError):
            again.read("")
        with self.assertRaises(TypeError):
            again.read(True)
        with self.assertRaises(KeyError):
            again.read("epoch-8")

    def test_rolling_promotion(self):
        store = self.create(policy=st.Policy(entries=3))
        catalog = self.fill(store, 6)
        self.assertEqual([e.number for e in catalog.entries], [4, 5, 6])
        self.assertEqual([e.depth for e in catalog.entries], [0, 1, 2])
        self.assertEqual(catalog.entries[0].generation, catalog.generation)
        self.assertEqual(sorted(p.name for p in self.path.iterdir()),
                         ["catalog.agt", *(entry.filename for entry in catalog.entries)])
        for revision in (4, 5, 6):
            self.check(store, revision)
        with self.assertRaises(KeyError):
            store.read(3)
        saved = store.export(4)
        delta = store.export(5)
        self.assertEqual(store.compact(4).catalog, catalog)
        promoted = store.compact("epoch-5", generation=6).catalog
        self.assertEqual(promoted.generation, 7)
        self.assertEqual([e.depth for e in promoted.entries], [0, 1])
        self.assertFalse((self.path / saved.entry.filename).exists())
        with saved.open(self.runtime) as base, delta.open(self.runtime) as patch:
            with base.apply(patch) as image:
                np.testing.assert_array_equal(image.read("x"), values(5))
        self.check(store, 5)
        self.check(store, 6)
        self.assertEqual(store.compact().catalog.earliest, 6)
        self.assertFalse(store.audit().orphans)

    def test_resize(self):
        store = self.create()
        state = self.fill(store, 5)
        full = state.lookup().expanded
        with self.assertRaises(st.Full):
            store.resize(st.Policy(bytes=full - 1), generation=state.generation)
        self.assertEqual(store.catalog(), state)
        size = full + state.lookup().bytes
        result = store.resize(st.Policy(bytes=size), generation=5)
        self.assertEqual(result.catalog.earliest, 4)
        self.assertEqual(result.catalog.retained_bytes, size)
        self.assertEqual(store.resize(result.catalog.policy, generation=6), result)
        with self.assertRaises(st.Conflict):
            store.resize(st.Policy(entries=1), generation=5)
        self.check(store, 4)
        slim = store.resize(st.Policy(bytes=full), generation=6)
        self.assertEqual(slim.catalog.earliest, 5)
        with self.image(6) as image:
            record = store.append(image).latest
            self.assertFalse(record.incremental)
        self.check(store)
        with self.assertRaises(st.Full):
            with t.Bundle.from_arrays(self.lease, {"x": np.arange(4096)}) as bundle:
                store.capture(bundle)
        self.assertEqual(store.catalog().latest, 6)
        only = store.resize(st.Policy(entries=1, max_deltas=0), generation=8)
        self.assertEqual(len(only.catalog.entries), 1)
        self.check(store)

    def test_mixed_schema(self):
        s = self.create()
        self.fill(s, 2)
        with t.Bundle.from_arrays(self.lease, {"x": np.array(3)}) as data:
            self.assertFalse(s.capture(data).latest.incremental)
        with t.Bundle.from_arrays(self.lease, {"x": np.array(4)}, options=t.Packing(seal=True)) as frozen:
            self.assertFalse(s.capture(frozen).latest.incremental)
        with self.image(5) as image:
            self.assertFalse(s.append(image).latest.incremental)
            self.assertFalse(s.append(image, incremental=False).latest.incremental)
        self.assertEqual(s.audit().revisions, 6)
        self.check(s, 2)
        self.check(s, 5)

    def test_limits(self):
        s = self.create()
        self.fill(s, 2)
        limited = st.Store(self.runtime, self.path, limits=d.ImageLimits(encoded_bytes=1, bindings=1))
        with self.assertRaises(ValueError):
            limited.read()
        limited = st.Store(self.runtime, self.path, limits=d.ImageLimits(storage_bytes=1))
        with self.image(3) as target, self.assertRaisesRegex(ValueError, "limits"):
            limited.append(target)
        with self.image(3) as target:
            other = d.Runtime(self.runtime.path)
            with t.Snapshot.decode(other, target.encode()) as foreign:
                with self.assertRaisesRegex(ValueError, "runtime"):
                    s.append(foreign)
        self.assertEqual(s.catalog().latest, 2)

    def test_guards(self):
        s = self.create()
        catalog = self.fill(s, 2)
        with self.image(3) as image:
            for guard in ({"expected": 0}, {"generation": 1}, {"label": "epoch-1"}):
                with self.assertRaises(st.Conflict):
                    s.append(image, **guard)
            for bad in ("../x", ".bad", "x" * 64, "a b", "a\x00"):
                with self.assertRaises(ValueError):
                    s.append(image, label=bad)
            with self.assertRaises(TypeError):
                s.append(image, incremental=1)
            self.assertEqual(s.catalog(), catalog)
            s.append(image, expected=2, generation=2, label="x" * 63)
        self.check(s, "x" * 63)

    def test_apply(self):
        s = self.create()
        with self.image(1) as base, self.image(2) as changed, changed.since(base) as patch:
            s.append(base)
            with self.assertRaises(st.Conflict):
                s.apply(patch, expected=2)
            result = s.apply(patch, expected=1, label="next")
            self.assertTrue(result.latest.incremental)
            with self.assertRaises(d.DriverError):
                s.apply(patch, expected=2)
            self.assertEqual(s.catalog().latest, 2)
        self.check(s, "next")

    def test_checkout(self):
        s = self.create()
        self.fill(s, 1)
        with s.checkout(self.file) as current, s.checkout(self.file) as stale:
            handle = copy(current)
            current.close()
            self.assertTrue(current.closed)
            with handle, handle.bundle() as group, group.at("x") as tensor:
                self.assertFalse(handle.closed)
                self.assertEqual(handle.base, 1)
                np.testing.assert_array_equal(tensor.read(), values(1))
                guard = group.versions()
                tensor.write(values(2))
                with self.assertRaises(d.DriverError):
                    handle.commit(versions=guard)
                result = handle.commit(versions=group.versions(), label="next")
                self.assertEqual(result.latest.number, 2)
            with self.assertRaises(st.Conflict):
                stale.commit()
        self.check(s)
        self.check(s, 1)
        self.board.audit()


class Concurrency(Case):
    def test_writer_threads(self):
        store = self.create()
        waiting = Barrier(6)
        with self.image(1) as image:
            def publish(index):
                waiting.wait(timeout=30)
                try:
                    store.append(image, expected=0, label=f"worker{index}")
                    return index
                except st.Conflict:
                    return None

            with ThreadPoolExecutor(6) as pool:
                winners = [x for x in pool.map(publish, range(6)) if x is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(store.catalog().lookup().label, f"worker{winners[0]}")
        self.check(store)

    def test_two_processes(self):
        store = self.create()
        inputs = []
        for index in (1, 2):
            with self.image(index) as snapshot:
                path = self.root / f"image-{index}"
                path.write_bytes(snapshot.encode())
                inputs.append(path)
        worker = Path(__file__).with_name("publish.py")
        jobs = []
        for path in inputs:
            proc = self.stack.enter_context(subprocess.Popen(
                [sys.executable, "-B", "-W", "error", str(worker), str(self.path), str(path)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env={**os.environ, "OPENBLAS_NUM_THREADS": "1"}, text=True))
            jobs.append(proc)
        try:
            for job in jobs:
                available, _, _ = select.select([job.stdout], [], [], 45)
                self.assertTrue(available, "worker did not start")
                self.assertEqual(job.stdout.readline().strip(), "ready")
            for job in jobs:
                job.stdin.write("start\n")
                job.stdin.flush()
            result = [job.communicate(timeout=45) for job in jobs]
            self.assertEqual([job.returncode for job in jobs], [0, 0], result)
        finally:
            for job in jobs:
                if job.poll() is None:
                    job.kill()
        self.assertEqual(sorted(row[0] for row in result), ["committed\n", "conflict\n"])
        winner = 1 if result[0][0] == "committed\n" else 2
        self.check(store, number=winner)
        self.assertEqual(len(store.catalog().entries), 1)
        self.assertFalse(store.collect())
