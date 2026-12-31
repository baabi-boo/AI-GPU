# SPDX-License-Identifier: Apache-2.0

from concurrent.futures import ThreadPoolExecutor
import copy
import errno
import gc
import os
import pickle
import subprocess
import sys
import threading
import unittest

import aigpu_drm as d
from fixture import Client, LIBRARY, PAGE


class Administrative(Client):
    def test_layout_ownership(self):
        admin = self.own(self.board.open(51, administrator=True))
        initial = admin.inventory()
        self.assertEqual(initial.available, d.Resources())
        self.assertEqual((initial.vectors, initial.revision), (4, 1))
        self.assertEqual(initial.visible[0].spec.owner_uid, d.PUBLIC)
        self.assertGreater(initial.max_contexts, 1)
        self.assertTrue(initial.capabilities & 1)
        slices = (
            d.Slice(d.Resources(1, 1, 1, 3, 8 * PAGE, 4 * PAGE), 12),
            d.Slice(d.Resources(4, 8, 2, 0xC8, 16 * PAGE, 8 * PAGE), 11),
        )
        with self.status(d.Status.ACCESS_DENIED, errno.EPERM):
            self.file.configure(1, slices)
        revision = admin.configure(1, iter(slices))
        (visible,) = self.file.inventory().visible
        self.assertEqual((visible.index, visible.spec), (1, slices[1]))
        self.assertEqual(len(admin.inventory().visible), 2)
        with self.status(d.Status.BUSY):
            admin.configure(1, [])
        quota = d.Quota(2, PAGE, 2 * PAGE, required_lanes=0x80, slice=1, revision=revision)
        lease = self.reserve(quota)
        spec = lease.reservation
        self.assertTrue(spec.ready)
        self.assertEqual((spec.lanes, spec.local_bytes, spec.system_bytes), ((3, 7), PAGE, 2 * PAGE))
        self.assertEqual((spec.revision, spec.slice), (revision, 1))
        with self.status(d.Status.BUSY):
            admin.configure(revision, [])
        self.assertEqual(admin.control(revision, 1, d.Action.DRAIN).state, d.SliceState.DRAINING)
        lease.close()
        self.assertEqual(self.file.cleanup().leases, 1)
        self.assertEqual(admin.control(revision, 1, d.Action.RESUME).state, d.SliceState.ACTIVE)
        events = self.file.events()
        self.assertTrue(events.records)
        self.assertFalse(events.skipped)
        self.assertEqual(events.records[-1].sequence, events.cursor)
        self.file.acknowledge(events.cursor)
        self.assertFalse(self.file.events(events.cursor).records)
        self.assertEqual(admin.configure(revision, []), revision + 1)
        self.board.audit()
        self.board.unplug()
        with self.status(d.Status.CLOSED, errno.ENODEV):
            self.file.inventory()

    def test_reset_releases_quota(self):
        admin = self.own(self.board.open(administrator=True))
        lease = self.reserve()
        region = self.mapped(lease, domain=d.Domain.SYSTEM)
        region.write(b"x" * PAGE)
        updated = admin.control(1, 0, d.Action.RESET)
        self.assertEqual(updated.resets, 1)
        self.assertFalse(lease.reservation.ready)
        with self.assertRaises(d.DriverError):
            region.read()
        with self.status(d.Status.BUSY):
            admin.control(1, 0, d.Action.RESUME)
        old = lease.reservation.context
        region.close()
        lease.close()
        admin.control(1, 0, d.Action.RESUME)
        replacement = self.reserve()
        self.assertEqual(replacement.reservation.lanes, (0,))
        self.assertNotEqual(replacement.reservation.context, old)
        self.board.audit()

    def test_sensor_deltas_hysteresis_and_ecc(self):
        board = self.own(self.runtime.mock(limits=d.Limits()))
        admin = self.own(board.open(administrator=True))
        peer = self.own(board.open(72, administrator=True))
        self.assertIsNone(admin.health().last)
        with self.status(d.Status.ACCESS_DENIED):
            board.open(72).health()
        warm = d.Sample(1, 500, (80000, -101, None, 0), 302000000, 1200, 802, 2250000,
                        d.Ecc(d.ErrorKind.CORRECTED, d.Unit.CACHE, 0, 2, 56, 7))
        board.publish(warm)
        snapshot = admin.health()
        self.assertEqual(snapshot.limits, d.Limits())
        self.assertEqual(snapshot.last.sample, warm)
        self.assertEqual(snapshot.last.warm, d.Sensors.DIE0)
        self.assertTrue(snapshot.last.power_alarm)
        self.assertEqual(snapshot.corrected, 2)
        fault = d.Sample(2, 750, (79000, None, None, None), 295000000,
                         ecc=d.Ecc(d.ErrorKind.UNCORRECTABLE, d.Unit.CHANNEL, 1))
        board.publish(fault)
        damaged = admin.health()
        self.assertEqual(damaged.last.ticket, 2)
        self.assertEqual(damaged.last.warm, d.Sensors.DIE0)
        self.assertTrue(damaged.last.power_alarm)
        self.assertEqual(damaged.quarantined, d.Quarantine(channels=2))
        self.assertEqual(damaged.uncorrectable, 1)
        with self.status(d.Status.BUSY):
            admin.recover(damaged, damaged.quarantined)
        board.publish(d.Sample(3, 900, (65000, 65000, 62000, 62000), 120000000))
        recovered = admin.health()
        self.assertFalse(recovered.last.warm)
        self.assertFalse(recovered.last.power_alarm)
        with self.status(d.Status.BUSY):
            admin.recover(damaged, damaged.quarantined)
        with self.assertRaises(ValueError):
            peer.recover(recovered, recovered.quarantined)
        self.assertEqual(admin.recover(recovered, recovered.quarantined), recovered.generation + 1)
        latest = admin.health()
        self.assertEqual(latest.recoveries, 1)
        self.assertEqual(latest.quarantined, d.Quarantine())
        self.assertEqual(latest.last.quarantined, damaged.quarantined)
        board.audit()

    def test_gap_and_critical(self):
        board = self.own(self.runtime.mock(limits=d.Limits()))
        with board.open(administrator=True) as admin:
            board.publish(d.Sample(2, 55, (101000, 61000, None, None)))
            report = admin.health()
            self.assertTrue(report.quarantined.reasons & d.Reason.GAP)
            self.assertTrue(report.quarantined.reasons & d.Reason.THERMAL)
            self.assertEqual(report.last.gap, 1)
            self.assertEqual(report.last.critical, d.Sensors.DIE0)
            with self.assertRaises(ValueError):
                board.publish(d.Sample(3, 56, (60000,)))
            with self.assertRaises(ValueError):
                board.publish(d.Sample(3, 56, fan_rpm=1 << 32))
            self.assertEqual(admin.health().generation, report.generation)


class Ownership(Client):
    def test_alias_lifetime(self):
        lease = self.reserve()
        other = copy.copy(lease)
        root = self.own(lease.allocate(PAGE))
        with self.assertRaises(TypeError):
            copy.deepcopy(lease)
        with self.assertRaises(TypeError):
            pickle.dumps(root)
        with self.assertRaises(TypeError):
            d.Lease()
        lease.close()
        lease.close()
        self.assertTrue(lease.closed)
        with self.assertRaises(RuntimeError):
            lease.memory()
        with self.assertRaises(RuntimeError):
            with lease:
                self.fail("cannot reenter a closed object")
        with other:
            self.assertTrue(other.owns(root))
        self.assertTrue(other.closed)
        root.fill(b"x")
        self.assertEqual(root.read(), b"x" * PAGE)
        self.assertEqual(self.file.cleanup().leases, 0)
        root.close()
        self.assertEqual(self.file.cleanup().leases, 1)
        for _ in range(20):
            self.file.reserve().allocate(PAGE).fill(b"abcx")
        gc.collect()
        self.assertEqual(self.file.cleanup().leases, 21)

    def test_foreign_api(self):
        lease = self.reserve()
        region = self.mapped(lease)
        other_api = d.Runtime(LIBRARY)
        with other_api.mock() as board, board.open() as file, file.reserve() as peer:
            with self.assertRaises(ValueError):
                peer.owns(region)
            with self.assertRaises(ValueError):
                peer.checkpoint({"foreign": region})
            with self.assertRaises(ValueError):
                peer.program([d.Instruction.fill64(region, 0)])
        same_api = self.reserve()
        self.assertFalse(same_api.owns(region))
        with self.status(d.Status.WRONG_CONTEXT):
            same_api.program([d.Instruction.fill64(region, 0)])
        self.assertTrue(lease.owns(region))

    def test_concurrent_close(self):
        lease = self.reserve()
        master = self.mapped(lease, PAGE, d.Domain.SYSTEM)
        master.write(b"Z" * PAGE)
        shared = master.retain()
        race = threading.Barrier(5)

        def reader():
            with shared.retain() as kept:
                race.wait(timeout=30)
                for _ in range(100):
                    try:
                        data = shared.inspect()
                    except RuntimeError as error:
                        self.assertEqual(str(error), "object is closed")
                        break
                    self.assertEqual(data, b"Z" * PAGE)
                self.assertEqual(kept.read(), b"Z" * PAGE)

        with ThreadPoolExecutor(4) as pool:
            futures = [pool.submit(reader) for _ in range(4)]
            race.wait(timeout=30)
            shared.close()
            for future in futures:
                future.result()
        self.assertTrue(shared.closed)
        self.assertTrue(lease.owns(master))

    @unittest.skipUnless(hasattr(os, "fork"), "fork required")
    def test_inherited_ref_rejected(self):
        # Use a fresh, single-threaded Python process with no running host workers.
        program = """
import os
import aigpu_drm as d
runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
board = runtime.mock()
pid = os.fork()
if not pid:
    try:
        board.audit()
    except RuntimeError as e:
        os._exit(0 if "fork" in str(e) else 3)
    os._exit(4)
_, status = os.waitpid(pid, 0)
board.audit()
board.close()
raise SystemExit(os.waitstatus_to_exitcode(status))
"""
        subprocess.run([sys.executable, "-W", "error", "-B", "-c", program], check=True, timeout=45)
