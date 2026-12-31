# SPDX-License-Identifier: Apache-2.0

import random

import aigpu_drm as d
from fixture import Client, PAGE


class Playback(Client):
    def setUp(self):
        super().setUp()
        self.host = self.own(self.runtime.host(workers=2, queue_capacity=256, staging_limit=1 << 20))
        self.stream = self.own(self.host.stream())
        self.lease = self.reserve(policy=d.FaultPolicy.SYSTEM)
        self.bridge = self.own(self.stream.bridge(self.lease))
        self.data = random.Random(619).randbytes(2 * PAGE)
        self.staging = self.own(self.host.allocate(len(self.data)))
        self.region = self.mapped(self.lease, len(self.data))

    def test_bridge_and_policy(self):
        target = self.mapped(self.lease, len(self.data), d.Domain.SYSTEM)
        program = self.own(self.lease.program([d.Instruction.copy(target, self.region)]))
        self.stream.upload(self.staging, self.data)
        for command in (
            self.bridge.prefetch(self.region, d.Domain.SYSTEM),
            self.bridge.upload(self.region, self.staging),
            self.bridge.execute(program, d.Budget(cookie=51)),
            self.bridge.fill(self.region, b"X"),
            self.staging.fill(b"Y"),
            self.bridge.download(self.staging, target),
        ):
            with command:
                self.stream.submit(command)
        program.close()
        with self.stream.download(self.staging) as result:
            result.ticket().wait()
            self.assertEqual(result.copy(), self.data)
        self.assertEqual(target.read(), self.data)
        self.assertEqual(self.region.read(), b"X" * len(self.data))
        pattern = bytearray(b"Z")
        command = self.own(self.bridge.fill(self.region, pattern, paged=True))
        pattern[0] = ord("A")
        self.stream.submit(command)
        hint = d.Advice(3, d.Domain.LOCAL)
        self.stream.submit(self.bridge.advise(self.region, hint))
        self.stream.submit(self.bridge.trim(d.Pressure(limit=1)))
        self.stream.submit(self.bridge.evict(self.region)).wait()
        with self.lease.cache() as cache:
            self.assertEqual(cache.info().saved_bytes, self.region.size)
            with cache.survey(self.region) as pages:
                self.assertEqual(pages.page(0).advice, hint)
        self.assertEqual(self.region.inspect(), b"Z" * len(self.data))
        self.stream.submit(self.bridge.discard(self.region))
        self.stream.synchronize()
        self.assertEqual(self.region.inspect(), bytes(len(self.data)))

    def test_diagnostics_and_stream_recovery(self):
        before = self.region.info.version
        fill = self.own(self.bridge.fill(self.region, b"b", expected=before))
        self.region.write(self.data)
        failed = self.own(self.stream.submit(fill))
        with self.assertRaises(d.ExecutionError) as got:
            failed.wait()
        completion = got.exception.completion
        self.assertTrue(completion.done)
        self.assertFalse(completion.succeeded)
        self.assertEqual(completion.status, d.Status.BUSY)
        self.assertEqual(completion.origin, failed.id)
        self.assertEqual(failed.query(), completion)
        self.assertTrue(failed.message())
        self.assertFalse(failed.cancel())
        blocked = self.own(self.stream.submit(self.runtime.marker("after failure")))
        with self.assertRaises(d.ExecutionError) as follow:
            blocked.wait()
        cause = follow.exception.completion
        self.assertEqual((cause.status, cause.cause), (d.Status.DEPENDENCY_FAILED, d.Status.BUSY))
        self.assertEqual(cause.origin, failed.id)
        self.assertEqual(self.stream.query(), cause)
        with self.status(d.Status.DEPENDENCY_FAILED):
            self.stream.synchronize()
        self.stream.reset()
        self.assertTrue(self.stream.query().succeeded)
        self.assertEqual(self.region.read(), self.data)
        ticket = self.own(self.stream.submit(self.bridge.fill(self.region, b"b")))
        ticket.wait()
        self.assertEqual(ticket.profile().completion.status, d.Status.SUCCESS)
        self.assertEqual(ticket.profile().stream, self.stream.info.id)
        self.assertEqual(ticket.profile().context, self.host.id)
        self.assertGreaterEqual(ticket.profile().finish_ns, ticket.profile().start_ns)

    def test_rerecord_and_buffer_lifetime(self):
        stream = self.own(self.host.stream(d.Priority.HIGH))
        event = self.own(self.runtime.event())
        source = bytearray(self.data)
        upload = self.own(self.stream.upload(self.staging, source))
        source[:] = bytes(len(source))
        first, ticket = event.record(self.stream)
        self.own(ticket)
        generation, frozen = event.snapshot()
        self.own(frozen)
        self.assertEqual((generation, frozen.id), (first, ticket.id))
        stream.wait(upload)
        event.wait(stream)
        data = self.own(stream.download(self.staging))
        second, next_ticket = event.record(stream)
        self.own(next_ticket)
        self.assertEqual(second, first + 1)
        self.assertNotEqual(frozen.id, next_ticket.id)
        self.assertEqual(event.snapshot()[1].id, next_ticket.id)
        self.assertTrue(next_ticket.wait().done)
        part = self.own(self.staging.slice(48))
        self.assertTrue(self.staging.contains(part))
        self.assertTrue(self.staging.overlaps(part))
        self.assertFalse(part.overlaps(self.staging.slice(0, 48)))
        self.assertEqual(part.info.offset, 48)
        stream.retire(self.staging).wait()
        self.assertFalse(part.info.active)
        self.assertEqual(data.copy(), self.data)
        self.assertTrue(self.host.synchronize().succeeded)
        self.assertEqual(self.host.queue_stats().outstanding, 0)
        self.assertGreaterEqual(self.host.pool_stats().peak_live_bytes, len(self.data))
        self.assertGreaterEqual(self.host.trim(), 0)
        with self.status(d.Status.RETIRED):
            stream.upload(self.staging, self.data)
        self.host.shutdown()
        with self.status(d.Status.CLOSED):
            stream.submit(self.runtime.marker("after drain"))

    def test_graph_revisions(self):
        graph = self.own(self.runtime.graph())
        buffer = self.own(self.host.allocate(len(self.data)))
        mark = self.own(self.runtime.marker('pre "batch"'))
        self.assertEqual(mark.label, 'pre "batch"')
        self.assertTrue(mark.kind)
        start = self.own(graph.add(mark))
        load = self.own(graph.add(self.staging.upload(self.data), after=[start]))
        copy = self.own(graph.add(buffer.copy_from(self.staging)))
        stamp = self.own(graph.add(self.bridge.upload(self.region, buffer), after=[copy]))
        self.assertEqual((len(graph), start.index, stamp.index), (4, 0, 3))
        self.assertEqual(graph.command(start).label, mark.label)
        with self.status(d.Status.INVALID_ARGUMENT):
            graph.instantiate()
        inferred = self.own(graph.instantiate(infer_hazards=True))
        self.assertEqual(inferred.plan().stats.inferred_edges, 1)
        graph.connect(load, copy)
        graph.connect(start, stamp)
        plan = self.own(graph.instantiate(reduce_transitive=False))
        self.assertEqual(plan.plan().stats.execution_edges, 4)
        graph.disconnect(start, stamp)
        self.assertEqual(graph.instantiate().plan().stats.execution_edges, 3)
        original = self.own(plan.fork())
        self.assertEqual(original.plan().stats.generation, plan.generation)
        self.assertIn("digraph", plan.plan().dot)
        before = self.stream.submit(mark)
        first = self.own(plan.launch(self.stream, after=[before]))
        previous = plan.generation
        changed = self.data[::-1]
        latest = plan.update(previous, [(load, self.staging.upload(changed))])
        with self.status(d.Status.BUSY):
            plan.update(previous, [(load, self.staging.upload(self.data))])
        self.assertEqual(first.generation, previous)
        self.assertEqual(plan.generation, latest)
        self.assertEqual(original.generation, previous)
        first.wait()
        self.assertTrue(first.ticket(stamp).query().succeeded)
        self.assertEqual(first.cancel(), 0)
        self.assertEqual(self.region.inspect(), self.data)
        second = self.own(plan.launch(self.stream))
        second.wait()
        self.assertEqual(self.region.inspect(), changed)
        original.launch(self.stream).wait()
        self.assertEqual(self.region.inspect(), self.data)

    def test_graph_checkpoint_guard(self):
        journal = self.own(self.runtime.journal())
        graph = self.own(self.runtime.graph())
        bindings = {"v": self.region}
        load = self.own(graph.add(self.bridge.fill(self.region, b"\x98")))
        capture = self.own(journal.command(self.bridge, bindings, expected=0))
        done = self.own(graph.add(capture, after=[load]))
        bindings.clear()
        plan = self.own(graph.instantiate())
        self.region.close()
        self.bridge.close()
        with plan.launch(self.stream) as run:
            run.wait()
            self.assertTrue(run.ticket(done).query().succeeded)
        with journal.read() as image:
            self.assertEqual(image.read("v"), b"\x98" * len(self.data))
        with plan.launch(self.stream) as run:
            with self.status(d.Status.BUSY):
                run.ticket(done).wait()
        self.assertEqual(journal.history().latest, 1)

    def test_validation(self):
        for bad in ("\0", "é" * 129):
            with self.assertRaises(ValueError):
                self.runtime.marker(bad)
        with self.assertRaises(TypeError):
            self.host.stream(2)
        with self.assertRaises(ValueError):
            self.stream.synchronize(-1)
        with self.assertRaises(TypeError):
            self.stream.submit(self.runtime.marker("m"), after=[self.lease])
        with self.assertRaises(TypeError):
            self.bridge.upload(self.staging, self.region)
        with self.assertRaises(TypeError):
            self.bridge.download(self.region, self.staging)
        with self.assertRaises(TypeError):
            self.bridge.execute(d.Instruction.fence())
        with self.assertRaises(TypeError):
            self.bridge.fill(self.region, b"x", paged=1)
        with self.assertRaises(ValueError):
            self.staging.slice(len(self.data) + 1)
