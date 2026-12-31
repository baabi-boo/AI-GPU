# SPDX-License-Identifier: Apache-2.0

import errno
import itertools
import random

import aigpu_drm as d
from aigpu_drm import Instruction as Op
from fixture import Client, PAGE


class Submission(Client):
    def test_guarded_lanes(self):
        lease = self.reserve(d.Quota(queues=2))
        ready = self.mapped(lease, 8, d.Domain.SYSTEM)
        source = self.mapped(lease, PAGE, d.Domain.LOCAL)
        target = self.mapped(lease, PAGE, d.Domain.LOCAL)
        first, second = lease.reservation.lanes
        pattern = 0x3141592653589793
        work = self.own(lease.program([
            Op.expect(ready, ready.info.version),
            Op.wait(ready, 123, comparison=d.Compare.GREATER, lane=first),
            Op.copy(target, source, lane=first),
            Op.fence(d.Scope.GPU, lane=first),
            Op.fill64(source, pattern, lane=second),
            Op.signal(ready, 124, lane=second),
        ]))
        self.assertEqual(work.cost.lanes, lease.reservation.queues)
        self.assertEqual(work.cost.written_bytes, 2 * PAGE + 8)
        self.assertEqual(work.cost.submissions, 2)
        source.close()
        with work.run() as report:
            report.check()
            self.assertEqual(report.info.lanes, 2)
            self.assertGreater(report.info.attempts, report.info.completed)
            self.assertEqual(report.info.completed, work.cost.commands)
            self.assertGreater(report.lane(0).waits, 0)
            self.assertEqual(report.lane(1).lane, second)
            with self.status(d.Status.OUT_OF_RANGE):
                report.lane(2)
        self.assertEqual(target.read(), pattern.to_bytes(8, "little") * (PAGE // 8))
        with work.run() as stale:
            self.assertEqual(stale.info.status, -errno.ESTALE)
            with self.status(d.Status.BUSY, errno.ESTALE):
                stale.check()
        self.assertEqual(ready.read(), (124).to_bytes(8, "little"))

    def test_stopped_head(self):
        lease = self.reserve()
        flag = self.mapped(lease, 8, d.Domain.SYSTEM)
        flag.write((135).to_bytes(8, "little"))
        cookie = (1 << 63) + 71
        with lease.program([Op.wait(flag, 140)]) as work, work.run(d.Budget(10, 0, cookie)) as report:
            with self.status(d.Status.BUSY, errno.EINPROGRESS):
                report.check()
            lane = report.lane(0)
            self.assertTrue(lane.has_head)
            self.assertTrue(lane.head.has_observation)
            self.assertEqual((lane.head.cookie, lane.head.observed), (cookie, 135))
            self.assertFalse(report.info.completed)
        with lease.program([Op.wait(flag, 135, comparison=d.Compare.AT_LEAST),
                            Op.wait(flag, 140, comparison=d.Compare.DIFFERENT)]) as work:
            work.run().check()

    def test_invalid_descriptors_and_limits(self):
        lease = self.reserve()
        region = self.mapped(lease, 8, d.Domain.SYSTEM)
        for bad in [Op(d.Operation.FENCE, value=1), Op(d.Operation.COPY, source=region),
                    Op(d.Operation.EXPECT, lane=1, source=region, value=1),
                    Op(d.Operation.SIGNAL, source=region), Op(d.Operation.FENCE, comparison=d.Compare.GREATER),
                    Op(d.Operation.WAIT, source=region, rows=1)]:
            with self.status(d.Status.INVALID_ARGUMENT):
                lease.program([bad])
        with self.status(d.Status.ACCESS_DENIED):
            lease.program([Op.signal(region, 4, lane=8)])
        with self.status(d.Status.INVALID_ARGUMENT):
            Op.signal(region, 4).plan()
        with self.assertRaises(ValueError):
            Op.fence().plan()
        with self.assertRaises(ValueError):
            lease.program(itertools.repeat(Op.fence()))
        with self.assertRaises(ValueError):
            lease.program([Op.fill64(region, 1 << 64)])
        with self.assertRaises(ValueError):
            Op.fill64(region, 99).plan(d.PacketLimits(pages=33))
        with self.assertRaises(TypeError):
            lease.program([Op.wait(region, 0, comparison=0)])
        with self.assertRaises(TypeError):
            Op.copy(lease, region).plan()


class PageMoves(Client):
    def test_overlap_split_and_replay(self):
        lease = self.reserve(d.Quota(1, 0, 3 * PAGE))
        cache = self.own(lease.cache())
        cache.enable(d.WorkingSet(eviction=d.Reclaim(), fallback=False))
        data = random.Random(7701).randbytes(9 * PAGE + 37)
        region = self.mapped(lease, len(data))
        region.write(data)
        skip = 131
        limits = d.PacketLimits(2, 631, 1024)
        with region.slice(skip) as destination, region.slice(0, len(data) - skip) as source:
            move = self.own(Op.copy(destination, source).plan(limits))
        cost = move.cost
        self.assertTrue(cost.reverse)
        self.assertEqual(cost.peak_pages, 2)
        self.assertEqual(cost.payload_bytes, len(data) - skip)
        remaining = len(data) - skip
        for part in move:
            self.assertEqual(part.destination_offset, part.source_offset)
            self.assertLessEqual(part.pages, 2)
            self.assertLessEqual(part.bytes, 631)
            remaining -= part.bytes
            self.assertEqual(part.destination_offset, remaining)
        self.assertEqual(remaining, 0)
        batches = self.own(move.batches(0, packets=7))
        self.assertEqual(len(batches), (cost.commands + 6) // 7)
        self.assertEqual(batches.cost.commands, cost.commands)
        self.assertEqual(batches.program(0).cost.commands, 7)
        move.close()
        with batches.run() as receipt:
            receipt.check()
            self.assertEqual(receipt.info.retired, cost.commands)
            self.assertEqual(receipt.info.complete, len(batches))
            self.assertGreater(receipt.info.service_count, 0)
            last = self.own(receipt.report(receipt.info.reports - 1))
        last.check()
        expected = data[:skip] + data[:-skip]
        self.assertEqual(region.inspect(), expected)
        region.protect(d.Access.READ)
        with batches.run() as stopped:
            with self.status(d.Status.ACCESS_DENIED):
                stopped.check()
            self.assertEqual((stopped.info.retired, stopped.info.reports), (0, 1))
            with self.status(d.Status.OUT_OF_RANGE):
                stopped.report(1)
        region.protect(d.Access.READ_WRITE)
        with self.runtime.host(workers=2) as host, host.stream() as stream:
            with stream.bridge(lease) as bridge:
                plan = self.own(batches.compile(bridge))
            self.assertEqual(plan.plan().stats.nodes, len(batches))
            batches.close()
            with plan.launch(stream) as run:
                run.wait()
        self.assertEqual(region.inspect(), expected[:skip] + expected[:-skip])

    def test_rectangles(self):
        lease = self.reserve()
        src = self.mapped(lease, PAGE, d.Domain.LOCAL)
        dst = self.mapped(lease, PAGE, d.Domain.SYSTEM)
        randomizer = random.Random(854)
        for iteration in range(15):
            data = randomizer.randbytes(PAGE)
            src.write(data)
            dst.fill(b".")
            width = randomizer.randint(1, 43)
            rows = randomizer.randint(2, 8)
            planes = randomizer.randint(1, 5)
            source_pitch = width + randomizer.randrange(7)
            target_pitch = width + randomizer.randrange(11)
            source_plane = rows * source_pitch + 17
            target_plane = rows * target_pitch + 9
            expected = bytearray(b"." * PAGE)
            for z in range(planes):
                for y in range(rows):
                    u = z * source_plane + y * source_pitch
                    v = z * target_plane + y * target_pitch
                    expected[v:v + width] = data[u:u + width]
            operation = Op.blit(dst, src, width, rows, planes=planes, dst_row=target_pitch, src_row=source_pitch,
                                dst_plane=target_plane, src_plane=source_plane)
            with operation.plan() as move, move.batches(0, packets=5) as bounded:
                bounded.run().check()
                self.assertEqual(dst.read(), expected, iteration)
            dst.fill(b".")
            with lease.program([operation]) as program:
                program.run().check()
                self.assertEqual(dst.read(), expected, iteration)
        with Op.fill64(src, (1 << 64) - 1).plan() as fill:
            self.assertTrue(fill.packet(0).signal)
            fill.batches(0).run().check()
        self.assertEqual(src.read(), b"\xff" * PAGE)
        lease.program([Op.blit(dst, src, 64, 8, planes=8)]).run().check()
        self.assertEqual(src.read(), dst.read())
