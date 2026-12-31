# SPDX-License-Identifier: Apache-2.0

from concurrent.futures import ThreadPoolExecutor
import random
from threading import Barrier

import aigpu_drm as d
from fixture import Client, PAGE


class Archives(Client):
    def setUp(self):
        super().setUp()
        self.lease = self.reserve()
        self.region = self.mapped(self.lease, 3 * PAGE)
        self.data = random.Random(541).randbytes(2 * PAGE) + bytes(PAGE)
        first = self.region.slice(0, 2 * PAGE)
        first.prefetch(d.Domain.LOCAL)
        first.write(self.data[:2 * PAGE])
        self.alias = self.own(self.region.slice(PAGE - 13, 31))
        self.entries = {"whole": self.region, "network.q-2": self.alias}
        self.image = self.own(self.lease.checkpoint(self.entries, limits=d.ImageLimits(bindings=2)))

    def test_metadata_and_restore(self):
        exact = self.image.info()
        self.assertEqual((exact.bindings, exact.mappings, exact.objects, exact.pages), (2, 1, 1, 3))
        self.assertEqual((exact.logical_bytes, exact.absent_bytes, exact.local_bytes), (3 * PAGE, PAGE, 2 * PAGE))
        self.assertEqual(self.image.info(d.Storage.SYSTEM).system_bytes, 2 * PAGE)
        self.assertEqual(self.image.info(d.Storage.COLD).saved_bytes, 2 * PAGE)
        self.assertEqual(self.image.read("network.q-2", 1, 13), self.data[PAGE-12:PAGE+1])
        self.assertEqual(self.image.read("whole"), self.data)
        view, root = self.image.views()
        self.assertEqual(view.name, "network.q-2")
        self.assertEqual(view.address, root.address + PAGE - 13)
        self.assertEqual(view.object, root.object)
        self.assertEqual(self.image.object(root.object), d.ImageObject(d.Domain.MANAGED, False, 3*PAGE, 3*PAGE, 3))
        self.assertEqual(self.image.page(0, 2).location, d.Location.ABSENT)
        self.assertEqual(self.image.page(0, 0).location, d.Location.LOCAL)
        archive = self.image.encode()
        self.assertEqual(len(archive), exact.archive_bytes)
        with self.runtime.image(bytearray(archive)) as saved:
            self.assertEqual(saved.encode(), archive)
            quota = d.Quota(1, 0, PAGE)
            with self.status(d.Status.OUT_OF_MEMORY):
                saved.restore(self.file, quota)
            window = d.Window(begin=112 * PAGE)
            with saved.restore(self.file, quota, storage=d.Storage.COLD, relocate=window) as restored:
                lease = self.own(restored.lease())
                alias = self.own(restored.at("network.q-2"))
                whole = self.own(restored.at("whole"))
                with self.status(d.Status.INVALID_ARGUMENT):
                    restored.at("missing")
        self.assertTrue(lease.owns(whole))
        self.assertTrue(whole.contains(alias))
        self.assertEqual(alias.info.address, window.begin + PAGE - 13)
        self.assertEqual(whole.inspect(), self.data)
        with lease.cache() as cache:
            self.assertEqual(cache.info().saved_bytes, 2 * PAGE)
            self.assertEqual(cache.info().resident_system, 0)
            cache.enable(d.WorkingSet(eviction=d.Reclaim()))
            self.assertEqual(whole.read(), self.data)
        with self.image.restore(self.file, storage=d.Storage.SYSTEM, policy=d.FaultPolicy.SYSTEM) as restored:
            with restored.lease() as second:
                self.assertEqual(second.policy, d.FaultPolicy.SYSTEM)
                self.assertEqual(second.memory().system_bytes, 2 * PAGE)
                self.assertEqual(restored.at("whole").read(), self.data)

    def test_versions_and_limits(self):
        old = self.region.info.version
        self.region.slice(0, 8).fill(b"z")
        with self.status(d.Status.BUSY):
            self.lease.checkpoint({"guard": d.Binding(self.region, old)})
        current = self.region.info.version
        with self.lease.checkpoint({"a": d.Binding(self.region, current)}) as updated:
            self.assertEqual(updated.read("a", 0, 8), b"z" * 8)
        for invalid in ["", ".", "-", "x" * 64, "alias\0hide", "q/k", "☃", "a\n"]:
            with self.assertRaises(ValueError):
                self.lease.checkpoint({invalid: self.region})
            with self.assertRaises(ValueError):
                self.image.read(invalid)
        with self.assertRaises(TypeError):
            self.lease.checkpoint([(1, self.region)])
        with self.assertRaises(TypeError):
            self.lease.checkpoint({"a": self.file})
        with self.assertRaises(ValueError):
            self.image.read("network.q-2", size=1 << 62)
        with self.assertRaises(KeyError):
            self.image.read("missing")
        with self.status(d.Status.INVALID_ARGUMENT):
            self.lease.checkpoint({"alias": self.alias})
        with self.assertRaises(d.DriverError):
            self.lease.checkpoint(self.entries, limits=d.ImageLimits(bindings=1))
        with self.assertRaises(ValueError):
            self.runtime.image(self.image.encode(), limits=d.ImageLimits(encoded_bytes=128))

    def test_delta_and_corruption(self):
        self.region.slice(0, PAGE).fill(b"x")
        cache = self.own(self.lease.cache())
        second = self.own(self.region.slice(PAGE, PAGE))
        cache.advise(second, d.Advice(3, d.Domain.SYSTEM))
        cache.evict(second)
        target = self.own(self.lease.checkpoint(self.entries))
        delta = self.own(target.since(self.image))
        info = delta.info
        self.assertEqual((info.modified_pages, info.content_changed), (2, 1))
        self.assertEqual((info.placement_changed, info.advice_changed), (1, 1))
        self.assertEqual(info.base_checksum, self.image.info().checksum)
        self.assertEqual(info.result_checksum, target.info().checksum)
        self.assertLess(info.archive_bytes, target.info().archive_bytes)
        with self.runtime.delta(delta.encode()) as decoded:
            with self.status(d.Status.INVALID_ARGUMENT):
                target.apply(decoded)
            with self.image.apply(decoded) as updated:
                self.assertEqual(updated.encode(), target.encode())
                self.assertEqual(updated.read("whole"), b"x" * PAGE + self.data[PAGE:])
        for raw, decode in ((self.image.encode(), self.runtime.image), (delta.encode(), self.runtime.delta)):
            for position in (0, len(raw) // 2, -1):
                corrupted = bytearray(raw)
                corrupted[position] ^= 0x10
                with self.status(d.Status.MALFORMED_DATA):
                    decode(corrupted)
            with self.status(d.Status.MALFORMED_DATA):
                decode(raw[:-1])

    def test_history_survives_compaction(self):
        self.region.slice(0, PAGE).fill(b"Y")
        changed = self.own(self.lease.checkpoint(self.entries))
        delta = self.own(changed.since(self.image))
        with self.runtime.journal(d.Retention(entries=3)) as journal:
            self.assertEqual(journal.history().latest, 0)
            first = journal.append(self.image, expected=0)
            self.assertEqual(first.number, 1)
            self.assertFalse(first.dependency)
            with self.status(d.Status.BUSY):
                journal.append(changed, expected=0)
            second = journal.apply(delta, expected=1)
            self.assertEqual((second.number, second.dependency, second.depth), (2, 1, 1))
            history = journal.history()
            record = self.own(journal.record())
            journal.compact()
            self.assertEqual(journal.history().entries[0].dependency, 0)
            with self.status(d.Status.OUT_OF_RANGE):
                journal.read(1)
            self.assertEqual(journal.read(2).encode(), changed.encode())
            for _ in range(6):
                journal.append(changed)
            self.assertLessEqual(len(journal.history().entries), 3)
            self.assertEqual(journal.read().encode(), changed.encode())
        self.assertEqual(history.entries, (first, second))
        self.assertEqual(record.info, second)
        self.assertEqual(record.encode(), delta.encode())

    def test_concurrent_first_publish(self):
        with self.runtime.journal() as journal:
            ready = Barrier(6)

            def append():
                ready.wait(timeout=30)
                try:
                    return journal.append(self.image, expected=0)
                except d.DriverError as failure:
                    self.assertEqual(failure.status, d.Status.BUSY)
                    return None

            with ThreadPoolExecutor(6) as pool:
                attempts = [pool.submit(append) for _ in range(6)]
                results = [future.result() for future in attempts]
            self.assertEqual(sum(item is not None for item in results), 1)
            self.assertEqual(journal.history().latest, 1)
            self.assertEqual(journal.read().encode(), self.image.encode())
