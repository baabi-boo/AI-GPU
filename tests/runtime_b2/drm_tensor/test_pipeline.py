# SPDX-License-Identifier: Apache-2.0
"""Repeated graph submission, dependency failures and typed host readbacks."""

from concurrent.futures import ThreadPoolExecutor
import copy

import numpy as np

import aigpu_drm as d
from aigpu_drm.tensor import (
    Bundle, CopyLimits, CopyPlan, History, Pipeline, PipelineLimits, ReadbackError, Scalar,
)
from devices import Live


class Replay(Live):
    def setUp(self):
        super().setUp()
        self.host = self.own(self.runtime.host(workers=3))

    def pipeline(self, steps=(), **options):
        return self.own(Pipeline(self.runtime, self.host, self.lease, steps, **options))

    def test_named_views(self):
        source = self.empty((4, 3), np.float32)
        first = self.own(source[::2])
        second = self.own(source[1::2])
        outcome = self.own(source.transpose())
        inputs = {"b": second, "a": first}
        outputs = {"transpose": outcome, "reversed": source.flip(0)}
        pipeline = self.pipeline(inputs=inputs, outputs=outputs)
        self.assertEqual(pipeline.inputs.names, ("a", "b"))
        self.assertEqual(pipeline.outputs.names, ("reversed", "transpose"))
        self.assertEqual(pipeline.plan().stats.nodes, 20)
        arrays = np.arange(12, dtype=np.float32).reshape((4, 3))
        run = self.own(pipeline.submit({"a": arrays[::2], "b": arrays[1::2]}))
        reference = arrays.copy()
        arrays.fill(-1)
        with copy.copy(run) as alias:
            run.close()
            with alias.completion() as ticket:
                ticket.wait()
            result = alias.arrays()
            np.testing.assert_array_equal(result["transpose"], reference.T)
            np.testing.assert_array_equal(result["reversed"], reference[::-1])
            result["transpose"].fill(0)
            np.testing.assert_array_equal(alias.arrays()["transpose"], reference.T)
            profile = alias.profile()
            self.assertEqual(len(profile), 20)
            self.assertTrue(all(step.status is d.Status.SUCCESS for step in profile))
            self.assertTrue(all(step.finish_ns >= step.start_ns >= step.queued_ns for step in profile))
            self.assertEqual([step.name for step in profile[:4]], ["upload a"]*2 + ["upload b"]*2)
        self.assertEqual(pipeline.synchronize().status, d.Status.SUCCESS)

    def test_shared_stream_serialization(self):
        source = self.empty((7, 12), np.uint16)
        shifted = self.own(source.flip(0))
        first = self.pipeline(inputs={"src": source}, outputs={"dst": shifted})
        second = self.own(copy.copy(first))
        reference = np.arange(84, dtype=np.uint16).reshape(source.shape)

        def launch(index):
            active = (first, second)[index & 1]
            return active.submit({"src": reference + index})

        with ThreadPoolExecutor(4) as pool:
            runs = [self.own(r) for r in pool.map(launch, range(12))]
        for item in (source, shifted, first, second):
            item.close()
        for index in reversed(range(len(runs))):
            np.testing.assert_array_equal(runs[index].arrays()["dst"], reference[::-1] + index)
        self.board.audit()

    def test_body_and_checkpoint(self):
        self.lease.policy = d.FaultPolicy.SYSTEM
        source = self.empty((3, 5), np.float16)
        dest = self.empty((5, 3), np.float16, domain=d.Domain.MANAGED)
        steps = self.own(CopyPlan(self.lease, dest, source.transpose(), limits=CopyLimits(batch=2)))
        snapshot = self.own(Bundle(self.lease, {"model": dest}))
        history = self.own(History(self.runtime, snapshot.schema))
        with self.host.stream() as stream, stream.bridge(self.lease) as bridge:
            with history.command(bridge, snapshot) as save, self.runtime.marker("bound") as marker:
                pipeline = self.pipeline([marker, steps, save], inputs={"model": source},
                                         outputs={"query": dest}, budget=d.Budget(faults=10))
        steps.close()
        for i in range(3):
            data = (np.arange(15, dtype=np.float16)+i).reshape(source.shape)
            with pipeline.submit({"model": data}) as run:
                np.testing.assert_array_equal(run.arrays()["query"], data.T)
                self.assertEqual(run.profile()[1].name, "bound")
            with history.read(i + 1) as current:
                np.testing.assert_array_equal(current.read("model"), data.T)
        self.assertEqual(history.log().latest, 3)

    def test_dependencies_and_empty_output(self):
        source = self.empty((3,), Scalar.BF16)
        raw = np.array([0x3f80, 0xffc0, 0x8000], dtype=np.uint16)
        send = self.pipeline(inputs={"a": source})
        recv = self.pipeline(outputs={"b": source})
        with send.submit({"a": raw}, bits=True) as operation:
            with operation.completion() as ready, recv.submit(after=[ready]) as query:
                np.testing.assert_array_equal(query.arrays(bits=True)["b"], raw)
                self.assertEqual(query.cancel(), 0)
            self.assertEqual(operation.arrays(), {})
        with self.assertRaises(ValueError):
            send.submit()
        with self.assertRaises(ValueError):
            recv.outputs.unpack(b"short", bits=True)

    def test_readback_admission(self):
        source = self.upload(np.arange(3, dtype=np.float32))
        # Both 4-byte graph nodes fit individually. The 8-byte
        # readback is too large for a single worker staging allocation.
        with self.runtime.host(workers=1, staging_limit=4) as host:
            with Pipeline(self.runtime, host, self.lease, outputs={"y": source[::2]}) as pipeline:
                with self.assertRaises(ReadbackError) as failure:
                    pipeline.submit()
                self.assertEqual(failure.exception.status, d.Status.OUT_OF_MEMORY)
                with failure.exception.graph as admitted:
                    admitted.wait()
                    self.assertEqual(len(admitted.profile()), 2)
                    self.assertEqual(admitted.arrays(), {})

    def test_fault_recovery(self):
        source = self.empty((2, 5), np.float32, domain=d.Domain.MANAGED)
        flow = self.pipeline(inputs={"x": source}, outputs={"y": source})
        inputs = {"x": np.ones(source.shape, dtype="f4")}
        with flow.submit(inputs) as response, self.assertRaises(d.ExecutionError):
            response.arrays()
        with self.assertRaises(d.ExecutionError):
            flow.synchronize()
        with self.lease.cache() as cache:
            cache.resolve(cache.fault(), d.Domain.LOCAL)
        flow.reset()
        with flow.submit(inputs) as response:
            np.testing.assert_array_equal(response.arrays()["y"], 1)

    def test_invalid(self):
        x = self.empty((3, 5), "i8")
        with self.assertRaises(ValueError):
            self.pipeline()
        with self.assertRaises(ValueError):
            self.pipeline(inputs={"a": x, "b": x[:, ::2]})
        with self.assertRaises(ValueError):
            self.pipeline(inputs={"a": x[0].broadcast_to(x.shape)})
        with self.assertRaises(ValueError):
            self.pipeline(outputs={"a": x.transpose()}, limits=PipelineLimits(nodes=3))
        with self.assertRaises(ValueError):
            self.pipeline(inputs={"x": x}, outputs={"y": x}, limits=PipelineLimits(staging=x.nbytes))
        with self.assertRaises(ValueError):
            self.pipeline(outputs={"a": x}, budget=d.Budget())
        pipeline = self.pipeline(inputs={"x": x})
        with self.assertRaises(TypeError):
            pipeline.submit({"x": np.ones(x.shape, "i4")})
        self.assertEqual(x.version, 1)
