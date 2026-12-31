# SPDX-License-Identifier: Apache-2.0

from array import array
import copy
import ctypes as ct
from dataclasses import replace
import errno
import itertools
import random

import aigpu_drm as d
from fixture import Client, PAGE


class PrivateMemory(Client):
    def test_mapping_guards_and_permissions(self):
        lease = self.reserve()
        window = d.Window(end=64 * PAGE, before=2 * PAGE, after=PAGE, high=True)
        direct = self.own(lease.allocate(PAGE + 127, d.Domain.LOCAL))
        virtual = self.own(direct.map(window=window))
        self.assertIsNone(direct.info.address)
        self.assertEqual(virtual.info.address, window.end - 3 * PAGE)
        self.assertEqual((direct.size, direct.info.storage_bytes), (PAGE + 127, 2 * PAGE))
        snapshot, (mapping,) = lease.mappings()
        self.assertEqual(snapshot.revision, lease.memory().revision)
        self.assertEqual(mapping.object, direct.info.object)
        self.assertEqual(mapping.address, virtual.info.address)
        part = self.own(virtual.slice(203, 212))
        version = part.info.version
        self.assertTrue(part.overlaps(direct))
        self.assertTrue(direct.contains(part))
        self.assertFalse(part.contains(direct))
        self.assertFalse(part.overlaps(virtual.slice(415)))
        self.assertEqual(part.info.address, mapping.address + 203)
        data = array("I", [i * 73 for i in range(53)])
        expected = data.tobytes()
        part.write(memoryview(data), expected=version)
        data[0] = 122
        self.assertEqual(direct.slice(203, 212).read(), expected)
        for method in (part.inspect, part.read):
            with self.status(d.Status.BUSY):
                method(expected=version)
        with self.status(d.Status.BUSY):
            part.write(data, expected=version)
        with self.status(d.Status.INVALID_ARGUMENT):
            part.protect(d.Access.READ)
        virtual.protect(d.Access.READ)
        self.assertEqual(part.info.access, d.Access.READ)
        self.assertFalse(part.info.sealed)
        with self.status(d.Status.ACCESS_DENIED):
            part.write(data)
        direct.seal()
        self.assertTrue(part.info.sealed)
        with self.status(d.Status.ACCESS_DENIED):
            virtual.protect(d.Access.READ_WRITE)
        direct.close()
        virtual.close()
        lease.close()
        self.assertEqual(part.inspect(), expected)
        part.close()
        self.assertEqual(self.file.cleanup().mappings, 1)

    def test_numeric_and_buffer_boundaries(self):
        lease = self.reserve()
        region = self.mapped(lease, 8, d.Domain.SYSTEM)
        with self.assertRaises(TypeError):
            lease.allocate(True)
        with self.assertRaises(TypeError):
            self.file.reserve(d.Quota(queues=2.0))
        with self.assertRaises(TypeError):
            region.prefetch(1)
        with self.assertRaises(TypeError):
            lease.allocate(8, mapped=1)
        with self.assertRaises(TypeError):
            lease.policy = d.Domain.LOCAL
        with self.assertRaises(ValueError):
            region.fill(bytes(17))
        with self.assertRaises(ValueError):
            region.write(memoryview(bytearray(16))[::2])
        with self.assertRaises(ValueError):
            region.write(bytes(9))
        with self.status(d.Status.INVALID_ARGUMENT):
            region.write(bytes(7))
        with self.assertRaises(ValueError):
            region.slice(9)
        with self.assertRaises(ValueError):
            self.file.reserve(d.Quota(local_bytes=1))
        with self.assertRaises(ValueError):
            self.file.reserve(d.Quota(slice=1))
        with self.assertRaises(ValueError):
            self.file.configure(1, itertools.repeat(d.Slice(d.Resources())))
        for invalid in (-1, 1 << 64, 1 << 200):
            with self.assertRaises(ValueError):
                region.read(expected=invalid)

        class DishonestLength(bytes):
            def __len__(self):
                return 8

        with self.status(d.Status.INVALID_ARGUMENT):
            region.write(DishonestLength(b"a"))
        self.assertEqual(region.read(), bytes(8))

    def test_payload_formats(self):
        lease = self.reserve()
        region = self.mapped(lease, 8, d.Domain.LOCAL)

        class Pair(ct.Structure):
            _fields_ = (("Position", ct.c_uint32), ("Other", ct.c_uint32))

        for scalar in (ct.c_char_p, ct.c_wchar_p, ct.c_void_p, ct.py_object, ct.POINTER(ct.c_int)):
            for bad in (scalar(), (scalar * 1)()):
                with self.subTest(format=memoryview(bad).format), self.assertRaises(TypeError):
                    region.write(bad)
        with self.assertRaises(TypeError):
            region.write(Pair())
        region.write((ct.c_uint16 * 4)(2, 3, 5, 7))
        self.assertEqual(region.read(), array("H", [2, 3, 5, 7]).tobytes())

    def test_independent_cache_owners(self):
        lease = self.reserve()
        cache = self.own(lease.cache())
        first = self.own(cache.retain())
        second = self.own(copy.copy(cache))
        cache.close()
        self.assertTrue(cache.closed)
        with self.assertRaises(RuntimeError):
            cache.retain()
        first.enable()
        first.close()
        self.assertFalse(second.closed)
        self.assertEqual(second.policy, d.WorkingSet())

    def test_manual_progress_and_retry(self):
        lease = self.reserve()
        cache = self.own(lease.cache())
        foreign = self.own(self.reserve().cache())
        region = self.own(lease.allocate(PAGE + 16, d.Domain.MANAGED))
        self.assertIsNone(cache.fault())
        self.assertEqual(region.inspect(), bytes(PAGE + 16))
        data = random.Random(351).randbytes(region.size)
        with self.status(d.Status.BUSY, errno.EAGAIN):
            region.write(data)
        receipt = cache.fault()
        self.assertEqual(receipt.object, region.info.object)
        with self.assertRaises(ValueError):
            foreign.cancel(receipt)
        cache.resolve(receipt, d.Domain.SYSTEM)
        with self.assertRaises(d.DriverError) as got:
            region.write(data)
        self.assertEqual(got.exception.progress.completed, PAGE)
        self.assertEqual(region.inspect(), data[:PAGE] + bytes(16))
        blocked = cache.fault()
        self.assertEqual(blocked.page_offset, PAGE)
        cache.cancel(blocked)
        region.prefetch(d.Domain.LOCAL)
        with region.slice(PAGE) as tail:
            tail.write(data[PAGE:])
        self.assertEqual(region.read(), data)
        region.discard(expected=region.info.version)
        lease.policy = d.FaultPolicy.PREFER_LOCAL
        self.assertEqual(region.read(), bytes(region.size))
        self.assertEqual(lease.statistics().resolved_local, 2)


class WorkingSet(Client):
    def test_transfer_and_victims(self):
        lease = self.reserve(d.Quota(1, PAGE, 2 * PAGE))
        cache = self.own(lease.cache())
        settings = d.WorkingSet(eviction=d.Reclaim(3), fallback=False)
        cache.enable(settings)
        self.assertEqual(cache.policy, settings)
        region = self.mapped(lease, 4 * PAGE)
        first = self.own(region.slice(0, PAGE))
        active = self.own(region.slice(0, 3 * PAGE))
        last = self.own(region.slice(3 * PAGE))
        pinned = d.Advice(4, d.Domain.LOCAL, True)
        cache.advise(first, pinned)
        lease.policy = d.FaultPolicy.MANUAL
        with self.status(d.Status.BUSY):
            active.fill(b"R")
        fault = cache.fault()
        preview = cache.service(fault, preview=True)
        self.assertEqual(len(preview.demand), 3)
        self.assertEqual((preview.assigned_local, preview.assigned_system), (1, 2))
        actual = cache.service(fault)
        self.assertEqual(replace(preview, preview=False), actual)
        self.assertIsNone(cache.fault())
        with self.status(d.Status.BUSY):
            cache.service(fault)
        active.fill(b"R")
        before = self.own(cache.survey(first, active, region))
        self.assertEqual(len(before), 4)
        self.assertEqual(before.totals().eligible_bytes, 2 * PAGE)
        self.assertEqual(before.page(0).advice, pinned)
        self.assertEqual(before.locate(region.info.object, 2 * PAGE + 1), 2)
        self.assertIsNone(before.locate(region.info.object, region.size))
        self.assertEqual(before.candidates(domain=d.Domain.SYSTEM), (1, 2))
        self.assertEqual(before.candidates(d.Reclaim(clean_only=True)), ())
        self.assertEqual(before.totals(d.Reclaim(0)).dirty_bytes, 3 * PAGE)
        lease.policy = d.FaultPolicy.WORKING_SET
        cache.fill(last, b"L")
        self.assertEqual(region.inspect(), b"R" * (3 * PAGE) + b"L" * PAGE)
        self.assertEqual((cache.info().saved_bytes, cache.info().encoded_bytes), (PAGE, 256))
        after = self.own(cache.survey(region))
        changes = after.since(before)
        self.assertEqual(changes.changed, 4)
        self.assertEqual(changes.transitions[d.Location.SYSTEM][d.Location.SAVED], 1)
        self.assertEqual(changes.transitions[d.Location.ABSENT][d.Location.SYSTEM], 1)
        self.assertEqual([p.location for p in after], [d.Location.LOCAL, d.Location.SAVED,
                                                      d.Location.SYSTEM, d.Location.SYSTEM])
        self.assertEqual(cache.statistics().peak_pages, 3)
        history = cache.history()
        self.assertEqual((history.cursor, history.lost, history.saturated), (2, 0, False))
        first_action, second_action = history.records
        self.assertEqual((first_action.ticket, first_action.requests), (fault.ticket, 3))
        self.assertEqual((second_action.automatic, second_action.displaced), (1, 1))
        self.assertEqual(cache.history(after=2).records, ())
        pressure = d.Pressure(limit=1, minimum=1, domain=d.Domain.SYSTEM)
        plan = cache.trim(pressure, preview=True)
        self.assertEqual((len(plan.victims), plan.eligible), (1, 2))
        self.assertEqual(plan.victims[0].before.offset, 2 * PAGE)
        self.assertEqual(cache.trim(pressure), replace(plan, preview=False))
        evicted = cache.evict(last, expected=last.info.version)
        self.assertEqual((evicted.evicted_bytes, evicted.encoded_bytes), (PAGE, 256))
        self.assertEqual(cache.info().saved_bytes, 3 * PAGE)
        self.assertEqual(after.totals().saved_bytes, PAGE)
        self.board.audit()

    def test_bounded_residency(self):
        lease = self.reserve(d.Quota(1, 0, 2 * PAGE))
        with lease.cache() as cache:
            cache.enable(d.WorkingSet(d.Domain.SYSTEM, d.Reclaim()))
            view = self.mapped(lease, 12 * PAGE)
            cache.fill(view, b"x\0yz")
            self.assertEqual(view.inspect(), b"x\0yz" * (view.size // 4))
            self.assertEqual(cache.info().saved_bytes, 10 * PAGE)
            for page in range(12):
                with view.slice(page * PAGE, PAGE) as part:
                    self.assertEqual(part.read(), b"x\0yz" * (PAGE // 4))
            self.assertGreaterEqual(cache.statistics().restored_bytes, 10 * PAGE)
            self.assertEqual(cache.info().resident_system, 2 * PAGE)
            with self.assertRaises(ValueError):
                cache.enable(d.WorkingSet(d.Domain.MANAGED))
            with self.assertRaises(ValueError):
                cache.trim(d.Pressure(1, 2))
            with self.assertRaises(ValueError):
                cache.advise(view, d.Advice(priority=8))
        with self.assertRaises(RuntimeError):
            cache.statistics()
