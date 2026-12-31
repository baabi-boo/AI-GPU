# SPDX-License-Identifier: Apache-2.0
"""Independent checkout, sparse replay, revision races and graph capture."""

from concurrent.futures import ThreadPoolExecutor
import copy
from dataclasses import replace
import threading

import numpy as np

import aigpu_drm as d
from aigpu_drm.tensor import Bundle, Change, History, Packing, Snapshot
from devices import Live, PAGE


class Revisioned(Live):
    def setUp(self):
        super().setUp()
        self.values = np.arange(PAGE * 4, dtype=np.uint32)
        arrays = {"model.params": self.values}
        self.assets = self.own(Bundle.from_arrays(self.lease, arrays, options=Packing(mapped=False)))
        self.history = self.own(History(self.runtime, self.assets.schema))

    def test_compaction_and_delta(self):
        with self.assertRaises(ValueError):
            self.history.edit(self.file)
        base = self.own(self.assets.snapshot())
        first = self.history.append(base, expected=0)
        with self.assets.at("model.params") as x, x[1:3] as y:
            y.write(np.array([72, 95], dtype=np.uint32))
        target = self.own(self.assets.snapshot())
        update = self.own(target.since(base))
        second = self.history.apply(update, expected=first.number)
        self.assertEqual(second.dependency, first.number)
        self.assertEqual(second.depth, 1)
        start = self.history.export(1)
        end = self.history.export()
        self.assertEqual(end.revision, second)
        self.assertEqual(self.history.log().entries, (first, second))
        self.history.compact()
        self.assertEqual(self.history.log().entries[0].dependency, 0)
        with self.assertRaises(d.DriverError):
            self.history.read(1)
        with start.decode(self.runtime) as original, end.decode(self.runtime) as patch:
            self.assertIsInstance(original, Snapshot)
            self.assertIsInstance(patch, Change)
            with original.apply(patch) as replay, self.history.read() as current:
                self.assertEqual(current.encode(), replay.encode())
                self.assertEqual(replay.encode(), target.encode())
        for item in (start, end):
            invalid = replace(item.revision, checksum=item.revision.checksum ^ 1)
            with self.assertRaises(ValueError):
                replace(item, revision=invalid).decode(self.runtime)

    def test_optimistic_race(self):
        first = self.history.capture(self.assets, expected=0)
        barrier = threading.Barrier(2)
        writers = [self.own(self.history.edit(self.file)) for _ in range(2)]
        for i, edit in enumerate(writers):
            self.assertEqual(edit.base, first.number)
            with edit.at("model.params") as tensor:
                tensor.write(self.values + i + 1)

        def run(edit):
            with edit.bundle() as checkout:
                guards = checkout.versions()
            barrier.wait(timeout=30)
            try:
                return edit.commit(versions=guards)
            except d.DriverError as error:
                return error.status

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(run, writers))
        successful = [i for i, value in enumerate(results) if isinstance(value, d.Revision)]
        self.assertEqual(len(successful), 1)
        win, = successful
        self.assertIs(results[1-win], d.Status.BUSY)
        self.assertEqual(self.history.log().latest, 2)
        with writers[win].at("model.params") as x:
            x.write(self.values)
        with self.history.read() as latest:
            np.testing.assert_array_equal(latest.read("model.params"), self.values + win + 1)
        with self.assertRaises(d.DriverError):
            writers[win].commit()
        with self.history.edit(self.file, revision=1) as stale, self.assertRaises(d.DriverError):
            stale.commit()

    def test_lifetime_and_abort(self):
        self.history.capture(self.assets)
        with self.history.edit(self.file) as draft:
            clone = self.own(copy.copy(draft))
            with draft.at("model.params") as x:
                x.write(self.values * 2)
        self.assertTrue(draft.closed)
        self.assertFalse(clone.closed)
        self.assertEqual(self.history.log().latest, 1)
        with self.history.read() as latest:
            np.testing.assert_array_equal(latest.read("model.params"), self.values)
        alias = self.own(copy.copy(self.history))
        self.history.close()
        self.assertTrue(self.history.closed)
        clone.commit()
        with alias.read() as latest:
            np.testing.assert_array_equal(latest.read("model.params"), self.values * 2)
        with Bundle.from_arrays(self.lease, {"incompatible": self.values}) as mismatch:
            with self.assertRaises(ValueError):
                alias.capture(mismatch)

    def test_deferred_capture(self):
        host = self.own(self.runtime.host(workers=2))
        stream = self.own(host.stream())
        bridge = self.own(stream.bridge(self.lease))
        versions = self.assets.versions()
        command = self.own(self.history.command(bridge, self.assets, versions=versions, expected=0))
        with self.assets.at("model.params") as tensor:
            tensor.write(self.values + 2)
        with stream.submit(command) as stop, self.assertRaises(d.ExecutionError):
            stop.wait()
        self.assertEqual(self.history.log().latest, 0)
        stream.reset()
        with self.history.command(bridge, self.assets, expected=0) as capture:
            self.assets.close()
            with stream.submit(capture) as ticket:
                ticket.wait()
        with self.history.read() as latest:
            np.testing.assert_array_equal(latest.read("model.params"), self.values + 2)
