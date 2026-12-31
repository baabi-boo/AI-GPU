# SPDX-License-Identifier: Apache-2.0
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import threading
import unittest

from aigpu_serve import (Closed, Conflict, Engine, InvalidRequest, Limits, NotFound,
                         Request, ResourceLimit, TokenGraph)
from aigpu_serve.dispatch import Cancelled, Dispatcher, DispatchLimits, SlowReader
from aigpu_serve.engine import BackendFailure, DeadlineExceeded
from test_engine import Toy, expected, request


class BarrierModel(Toy):
    def __init__(self):
        super().__init__()
        self.running = threading.Event()
        self.release = threading.Event()
        self.tid = []

    def forward(self, batch):
        self.tid.append(threading.get_ident())
        self.running.set()
        if not self.release.wait(10):
            raise RuntimeError("test abandoned worker")
        return super().forward(batch)


def factory(model, *, pages=64, limits=None):
    return lambda: Engine(model, pages=pages, prefix_pages=4, limits=limits, audit=True)


class DispatcherTest(unittest.TestCase):
    def barrier(self, **options):
        model = BarrierModel()
        owner = Dispatcher(factory(model), limits=DispatchLimits(**options))
        self.addCleanup(owner.close, timeout=10)
        self.addCleanup(model.release.set)
        return model, owner

    def test_owner(self):
        model = BarrierModel()
        ids = []
        model.release.set()

        @contextmanager
        def build():
            ids.append(threading.get_ident())
            with factory(model)() as engine:
                yield engine
            ids.append(threading.get_ident())

        with Dispatcher(build) as server:
            self.assertTrue(server.accepting)
            self.assertEqual((server.vocab, server.context), (13, 48))
            out = server.generate([request("a", [5, 2]), request("b", [4])])
            for reply, prompt in zip(out, ([5, 2], [4])):
                self.assertEqual(reply.require_success().tokens, expected(prompt, 5))
            self.assertTrue(server.wait_idle(3))
            stats = server.snapshot()
            stats["histograms"].clear()
            self.assertTrue(server.snapshot()["histograms"])
            self.assertEqual(stats["dispatch"]["outstanding"], 0)
        self.assertEqual(len(ids), 2)
        self.assertEqual(set(ids + model.tid), {ids[0]})
        self.assertNotEqual(ids[0], threading.get_ident())
        self.assertTrue(server.close())
        self.assertTrue(server.closed)
        self.assertFalse(server.accepting)
        with self.assertRaises(Closed):
            server.submit(request("c", [3]))

    def test_queued_deadline(self):
        model, server = self.barrier()
        live = server.submit(request("busy", [1, 3]))
        self.assertTrue(model.running.wait(5))
        slow = server.submit(request("deadline", [0], timeout=.001))
        self.assertIsNone(slow.read(.01))
        self.assertFalse(server.wait_idle(0))
        model.release.set()
        with self.assertRaises(DeadlineExceeded):
            slow.collect()
        self.assertEqual(live.collect()[0].finish, "length")
        self.assertTrue(server.wait_idle(2))
        self.assertEqual(server.snapshot()["dispatch"]["counters"]["group_errors"], 1)

    def test_cancel_one(self):
        model, server = self.barrier()
        with server.submit_many((request("first", [5]), request("other", [3]))) as stream:
            self.assertTrue(model.running.wait(5))
            self.assertTrue(stream.cancel("first"))
            self.assertFalse(stream.cancel("first"))
            with self.assertRaises(NotFound):
                stream.cancel("missing")
            model.release.set()
            first, other = stream.collect()
        self.assertEqual(first.finish, "cancelled")
        self.assertEqual(first.tokens, expected([5], 1))
        self.assertEqual(other.tokens, expected([3], 5))
        self.assertFalse(stream.cancel())
        with self.assertRaises(StopIteration):
            stream.read()
        self.assertTrue(server.wait_idle(1))

    def test_abandon_while_running(self):
        model, server = self.barrier(max_requests=3, prompt_tokens=5, group_size=2)
        running = server.submit(request("slow", [1, 2]))
        self.assertTrue(model.running.wait(5))
        pending = server.submit(request("waiting", [3]))
        with self.assertRaises(Conflict):
            server.submit(request("waiting", [2]))
        with self.assertRaises(ResourceLimit):
            server.submit(request("too-big", [1, 2, 3]))
        with self.assertRaises(ResourceLimit):
            server.submit_many([request("x", [2]), request("y", [4])])
        with self.assertRaises(ResourceLimit):
            server.submit_many(request(str(i), [2]) for i in range(3))
        self.assertTrue(running.cancel())
        self.assertTrue(pending.cancel())
        self.assertFalse(pending.cancel())
        self.assertTrue(running.done)
        with self.assertRaises(Cancelled):
            running.read(0)
        model.release.set()
        self.assertTrue(server.wait_idle(3))
        self.assertEqual(server.snapshot()["dispatch"]["prompt_tokens"], 0)
        self.assertEqual(len(model.calls), 1)
        with server.submit(request("waiting", [2])) as new:
            self.assertFalse(pending.cancel())
            self.assertEqual(new.collect()[0].tokens, expected([2], 5))

    def test_slow_consumer(self):
        for limit in [dict(stream_events=1), dict(stream_scores=2)]:
            with Dispatcher(factory(Toy()), limits=DispatchLimits(**limit)) as server:
                slow = server.submit(request("slow", [2], length=8, top_logprobs=2))
                faster = server.submit(request("fast", [3], length=1))
                self.assertTrue(server.wait_idle(5))
                self.assertTrue(slow.done)
                self.assertEqual(slow.queued, 0)
                with self.assertRaises(SlowReader):
                    slow.collect()
                self.assertEqual(faster.collect()[0].tokens, expected([3], 1))
                self.assertEqual(server.snapshot()["dispatch"]["counters"]["overflows"], 1)
                self.assertFalse(server.snapshot()["active"])

    def test_idle_includes_final_snapshot(self):
        started = threading.Event()
        publish = threading.Event()

        class Observed(Engine):
            cancelled = False

            def cancel(self, name):
                result = super().cancel(name)
                self.cancelled = True
                return result

            def snapshot(self):
                if self.cancelled:
                    started.set()
                    if not publish.wait(10):
                        raise RuntimeError("test abandoned snapshot")
                return super().snapshot()

        limits = DispatchLimits(stream_events=1)
        with Dispatcher(lambda: Observed(Toy(), pages=8), limits=limits) as server:
            try:
                slow = server.submit(request("one", [2], length=6))
                self.assertTrue(started.wait(5))
                self.assertTrue(slow.done)
                self.assertFalse(server.wait_idle(0))
            finally:
                publish.set()
            self.assertTrue(server.wait_idle(5))
            with self.assertRaises(SlowReader):
                slow.collect()
            state = server.snapshot()
            self.assertEqual(state["active"], 0)
            self.assertEqual(state["dispatch"]["outstanding"], 0)

    def test_input_checks(self):
        with Dispatcher(factory(Toy(), pages=6, limits=Limits(max_waiting=1))) as server:
            with self.assertRaises(InvalidRequest):
                server.submit_many([])
            with self.assertRaises(InvalidRequest):
                server.submit(request("x", [999]))
            with self.assertRaises(Conflict):
                server.submit_many([request("z", [1]), request("z", [2])])
            with self.assertRaises(ResourceLimit):
                server.submit(request("big", [2] * 25))
            with server.submit_many([request("a", [3]), request("b", [2])]) as stream:
                with self.assertRaises(ResourceLimit):
                    stream.read()
            self.assertTrue(server.wait_idle(3))
            self.assertEqual(server.snapshot()["dispatch"]["outstanding"], 0)
            self.assertEqual(server.generate([request("a", [2])])[0].finish, "length")

    def test_grammar_isolation(self):
        model, server = self.barrier()
        graph = TokenGraph.choices([[7, 2, 1]], model.vocab)
        opts = request("test", [0], length=3).sampling
        with server.submit(Request("answer", [3], opts, grammar=graph)) as stream:
            self.assertTrue(model.running.wait(5))
            graph.rows[0].clear()
            graph.rows[1].clear()
            model.release.set()
            self.assertEqual(stream.collect()[0].tokens, (7, 2, 1))

    def test_close_and_drain(self):
        for drain in (True, False):
            model, server = self.barrier()
            stream = server.submit(request("waiting", [1]))
            self.assertTrue(model.running.wait(5))
            with self.assertRaises(DeadlineExceeded):
                server.close(drain=drain, timeout=0)
            self.assertFalse(server.accepting)
            with self.assertRaises(Closed):
                server.submit(request("late", [3]))
            model.release.set()
            self.assertTrue(server.close(drain=drain, timeout=5))
            if drain:
                self.assertEqual(stream.collect()[0].tokens, expected([1], 5))
            else:
                with self.assertRaises(Closed):
                    stream.collect()

    def test_unexpected_worker_failure(self):
        class Faulty(Engine):
            def step(self):
                raise RuntimeError("hidden device state")

        def failure():
            raise RuntimeError("cannot create model")

        with self.assertRaisesRegex(BackendFailure, "RuntimeError"):
            Dispatcher(failure)
        with Dispatcher(lambda: Faulty(Toy(), pages=48)) as server:
            stream = server.submit(request("a", [1]))
            with self.assertRaises(BackendFailure) as error:
                stream.collect()
            self.assertNotIn("hidden device state", str(error.exception))
            self.assertTrue(server.closed)
            self.assertTrue(server.snapshot()["dispatch"]["failed"])
            with self.assertRaises(BackendFailure):
                server.submit(request("b", [2]))

    def test_worker_recovers_from_model_failure(self):
        with Dispatcher(factory(Toy(fault="nan"))) as server:
            out = server.generate([request("bad", [1]), request("healthy", [1])])
            self.assertEqual(out[0].finish, "error")
            self.assertIsNone(out[0].error.__traceback__)
            self.assertEqual(out[1].tokens, expected([1], 5))
            self.assertTrue(server.accepting)

    def test_concurrent_streams(self):
        model = Toy()
        with Dispatcher(factory(model, pages=48,
                                limits=Limits(max_sequences=7, max_batch=5, token_budget=12,
                                              prefill_chunk=3, speculation=4))) as server:
            def caller(i):
                ids = [(i + t) % model.vocab for t in range(2 + i % 8)]
                size = 2 + i % 9
                with server.submit(request(str(i), ids, length=size)) as stream:
                    return stream.collect()[0].require_success().tokens == expected(ids, size)

            with ThreadPoolExecutor(12) as pool:
                self.assertTrue(all(pool.map(caller, range(70))))
            self.assertTrue(server.wait_idle(5))
            counters = server.snapshot()["dispatch"]["counters"]
            self.assertEqual(counters["submitted"], 70)
            self.assertEqual(counters["released"], 70)
            self.assertGreater(max(map(len, model.calls)), 1)


class AsyncStreamTest(unittest.IsolatedAsyncioTestCase):
    async def test_iteration(self):
        with Dispatcher(factory(Toy())) as server:
            with server.submit(request("a", [1])) as stream:
                replies = [event async for event in stream]
                self.assertTrue(replies[-1].done)
                self.assertEqual(tuple(t for event in replies for t in event.tokens), expected([1], 5))

    async def test_cancel_wait(self):
        model = BarrierModel()
        with Dispatcher(factory(model)) as server:
            try:
                stream = server.submit(request("a", [2]))
                self.assertTrue(await asyncio.to_thread(model.running.wait, 5))
                task = asyncio.create_task(anext(stream))
                await asyncio.sleep(0)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertTrue(stream.done)
            finally:
                model.release.set()
