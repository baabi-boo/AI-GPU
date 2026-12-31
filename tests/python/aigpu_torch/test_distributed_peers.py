# SPDX-License-Identifier: Apache-2.0
"""Point-to-point traffic must not consume a collective slot on unrelated ranks."""

from datetime import timedelta
import threading

import torch
import torch.distributed as dist

from distributed_case import CollectiveCase, backend


class Messaging(CollectiveCase):
    def test_nonparticipant(self):
        with backend.local(3) as (a, bystander, b):
            src = torch.arange(12, dtype=torch.float32).reshape(4, 3).T
            dest = torch.empty_like(src, device="aigpu:1")
            read = b.recv([dest], 0, 12)
            write = a.send([src], 2, 12)
            self.assertTrue(read.wait())
            self.assertEqual(read.source_rank(), 0)
            self.assertIs(read.result()[0], dest)
            self.assertIs(read.get_future().wait()[0], dest)
            self.assertEqual(write.result(), [])
            self.exact(dest, src)
            self.assertFalse(bystander.peer_stats()["channels"])
            self.assertFalse(any(pg.stats()["submitted"] for pg in (a, bystander, b)))
            self.assertEqual(b.peer_history()[0].source, 0)
            self.assertEqual(a.peer_history()[0].target, 2)
            barriers = [x.barrier() for x in (a, bystander, b)]
            for job in barriers:
                job.wait()
        self.assertTrue(a.peer_stats()["closed"])

    def test_queue_and_wildcard(self):
        with backend.local(3) as (a, b, c):
            outputs = [torch.empty((), dtype=torch.int32) for _ in range(5)]
            reads = [b.recv_anysource([outputs[0]], 5), b.recv(outputs[1], 0, 5),
                     b.recv(outputs[2], 2, 7), b.recv_anysource(outputs[3], 5),
                     b.recv(outputs[4], 0, 5)]
            # The first wildcard must win over the later explicit request.
            writes = [a.send(torch.tensor(i, dtype=torch.int32), 1, 5) for i in (11, 13)]
            self.assertEqual(reads[0]._source_rank(), 0)
            reads[1].wait()
            # A different tag can overtake either of the remaining reads.
            writes.append(c.send(torch.tensor(21, dtype=torch.int32), 1, 7))
            reads[2].wait()
            writes.append(c.send(torch.tensor(19, dtype=torch.int32), 1, 5))
            self.assertEqual(reads[3].source_rank(), 2)
            writes.append(a.send(torch.tensor(15, dtype=torch.int32), 1, 5))
            reads[4].wait()
            for job in writes:
                job.wait()
            self.assertEqual([x.item() for x in outputs], [11, 13, 21, 19, 15])
            self.assertEqual(b.peer_stats()["channels"], 3)
            self.assertEqual(a.peer_stats()["channels"], 1)
            self.assertGreater(b.peer_stats()["traffic_bytes"], 0)

    def test_ring_bidirectional(self):
        def rank(pg):
            i = pg.rank()
            left, right = (i - 1) % pg.size(), (i + 1) % pg.size()
            for device in "cpu", f"aigpu:{i % 2}":
                x = (torch.arange(103, dtype=torch.int64) + i * 1000).to(device)
                a, b = torch.empty_like(x), torch.empty_like(x)
                jobs = [pg.send(x, left, 91), pg.send(x, right, 91),
                        pg.recv(a, right, 91), pg.recv(b, left, 91)]
                scalar = torch.tensor(float(i))
                pg.allreduce(scalar).wait()
                for job in reversed(jobs):
                    job.wait()
                self.exact(a, torch.arange(103) + right * 1000)
                self.exact(b, torch.arange(103) + left * 1000)
                self.assertEqual(scalar.item(), 3.)
            pg._wait_for_pending_works()
            self.assertEqual(pg.peer_stats()["completed"], 8)
            self.assertEqual(pg.peer_stats()["channels"], 4)

        self.run_ranks(rank)

    def test_loopback(self):
        with backend.local(1) as (pg,):
            for n in (0, 1, 4096):
                source = torch.arange(n).to(torch.bfloat16)
                output = torch.empty_like(source)
                send = pg.send(source, 0, 0)
                pg.recv(output, 0, 0).wait()
                send.wait()
                self.exact(output, source)
            self.assertEqual(pg.peer_stats()["channels"], 2)

    def test_shape_rejection(self):
        for shape, dtype in (((1, 3), torch.float32), ((3,), torch.int32)):
            with backend.local(2) as (a, b):
                before = torch.full(shape, -11, dtype=dtype)
                y = before.clone()
                write = a.send(torch.ones(3), 1, 0)
                read = b.recv(y, 0, 0)
                for work in (read, write):
                    with self.assertRaises(Exception):
                        work.wait(timedelta(seconds=5))
                    self.assertTrue(work.is_completed())
                    self.assertFalse(work.is_success())
                self.exact(y, before)
                self.assertTrue(b.stats()["aborted"])
                self.assertEqual(b.peer_stats()["failed"], 1)

    def test_unmatched_timeout_and_abort(self):
        for send in (True, False):
            with backend.local(2) as (a, _):
                a.set_timeout(timedelta(milliseconds=100))
                item = torch.full((3,), 91)
                job = a.send(item, 1, 3) if send else a.recv_anysource(item, 3)
                with self.assertRaises(TimeoutError):
                    job.wait(timedelta(seconds=5))
                self.assertTrue(job.is_completed())
                self.assertTrue(a.stats()["aborted"])
                self.exact(item, torch.full((3,), 91))
        with backend.local(2) as (a, _):
            left = a.send(torch.ones(2), 1, 9)
            right = a.recv(torch.ones(2), 1, 10)
            a.abort()
            for w in (left, right):
                with self.assertRaises(RuntimeError):
                    w.wait(timedelta(seconds=3))
                self.assertTrue(w.is_completed())
            self.assertTrue(a.peer_stats()["aborted"])

    def test_tag_and_resource_limits(self):
        with self.assertRaises(ValueError):
            backend.Settings(peer_channels=True)
        for peer, tag in ((-1, 0), (2, 0), (0, False), (0, -1), (0, 1 << 31)):
            with backend.local(2) as (pg, _), self.assertRaises(ValueError):
                pg.send(torch.ones(2), peer, tag)
        with backend.local(2, settings=backend.Settings(peer_channels=1)) as (a, b):
            first = a.send(torch.ones(2), 1, 2)
            b.recv(torch.empty(2), 0, 2).wait()
            first.wait()
            with self.assertRaisesRegex(RuntimeError, "channel limit"):
                a.send(torch.ones(2), 1, 3)
        with backend.local(2, settings=backend.Settings(pending=1)) as (a, _):
            job = a.recv_anysource(torch.ones(2), 1)
            with self.assertRaisesRegex(RuntimeError, "queue full"):
                a.recv_anysource(torch.ones(2), 2)
            with self.assertRaises(RuntimeError):
                job.wait()

    def test_capacity_after_wait(self):
        with backend.local(2, settings=backend.Settings(pending=1, peer_channels=1)) as (a, b):
            value = torch.empty(1, dtype=torch.int32)
            for i in range(50):
                w = a.send(torch.tensor([i], dtype=torch.int32), 1, 0)
                b.recv(value, 0, 0).wait()
                w.wait()
                self.assertEqual(value.item(), i)
            self.assertEqual(a.peer_stats()["pending"], 0)
            self.assertEqual(b.peer_stats()["pending"], 0)

    def test_disabled(self):
        with backend.local(1, settings=backend.Settings(peer_channels=0)) as (pg,):
            with self.assertRaisesRegex(ValueError, "disabled"):
                pg.recv_anysource(torch.empty(2))

    def test_callback_liveness(self):
        with backend.local(2) as (a, b):
            output = torch.zeros(2)
            done = threading.Event()
            read = a.recv_anysource(output, 11)

            def callback(future):
                self.assertEqual(read._source_rank(), 1)
                with self.assertRaisesRegex(RuntimeError, "peer callback"):
                    a._wait_for_pending_works()
                done.set()
                return future.wait()

            event = read.get_future().then(callback)
            b.send(torch.ones(2), 0, 11).wait()
            self.exact(event.wait()[0], torch.ones(2))
            self.assertTrue(done.is_set())
