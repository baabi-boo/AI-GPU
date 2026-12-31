# SPDX-License-Identifier: Apache-2.0
"""Compound real native operations across independent private software boards."""

from copy import copy

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_drm as d
import aigpu_drm.tensor as t
from managed_case import Case, equal, schema, tensors


class Exchange(Case):
    def test_mixed_transport(self):
        self.start(4, limits=c.Limits(metadata_bytes=181, gathered_bytes=1024),
                   options=c.Options(algorithm="pairwise"))
        data = tensors()
        src = m.Placement.partition(schema(data), 4)
        dest = m.Placement.partition(schema(data), 4, {"kernel": 2, "gain": 0}, root=3)
        exchange = m.Exchange(src, dest)
        shards = self.distribute(src, data)
        call = c.Call(1993)
        results = self.run_ranks(lambda i: exchange.run(self.groups[i], shards[i], self.leases[i],
                                                        call=call, versions=shards[i].versions()))
        sent = sum(exchange.schedule.work(i).outbound for i in range(4))
        self.assertGreater(sent, 0)
        for rank, result in enumerate(results):
            self.receipt(result.receipt, rank, 1993)
            self.assertGreater(len(result.receipt.stages), 6)
            self.assertEqual(result.work, exchange.schedule.work(rank))
            self.assertEqual(result.receipt.tensor_totals.payload_bytes, sent)
            self.assertEqual(result.receipt.tensor_totals.combined_elements, 0)
            equal(result.shard.arrays(), dest.local(rank).extract(data))
        reverse = exchange.inverse()
        reversed_ = self.run_ranks(lambda i: reverse.run(self.groups[i], results[i].shard, self.leases[i]))
        for rank, piece in enumerate(reversed_):
            equal(piece.shard.arrays(), shards[rank].arrays())
            self.receipt(piece.receipt, rank, 0)
            equal(piece.shard.arrays(), src.local(rank).extract(data))
        again = self.run_ranks(lambda i: exchange.run(self.groups[i], shards[i], self.leases[i]))
        for rank, result in enumerate(again):
            result.close()
            self.assertGreater(self.groups[rank].cache.hits, 0)
            equal(results[rank].shard.arrays(), dest.local(rank).extract(data))

    def test_empty_ranks(self):
        self.start()
        data = tensors()
        src = m.Placement.partition(schema(data), 3).root(0)
        dest = src.root(2)
        inputs = self.distribute(src, data)
        self.assertTrue(inputs[1].empty)
        with self.assertRaises(ValueError):
            inputs[1].bundle()
        with self.assertRaises(ValueError):
            inputs[1].arrays(versions={"step": 2})
        with inputs[1].freeze() as frozen:
            self.assertTrue(frozen.empty)
            self.assertEqual(frozen.arrays(), {})
        exchange = m.Exchange(src, dest)
        results = self.run_ranks(lambda i: exchange.run(self.groups[i], inputs[i],
                                                        self.leases[i] if i == 2 else None))
        equal(results[2].shard.arrays(), data)
        self.assertEqual(results[0].shard.arrays(), {})
        self.assertEqual(results[1].shard.arrays(), {})
        self.assertEqual(results[1].work.arrays, 0)
        self.assertEqual(results[1].receipt.tensor_totals.payload_bytes, src.logical_bytes)

    def test_signed_source_and_transpose(self):
        self.start(2)
        values = np.arange(3 * 4 * 5, dtype="<i4").reshape(3, 4, 5)
        origin = m.Placement({"source": m.Field.owner(values.shape, values.dtype, 2, 0)})
        target = m.Placement({"target": m.Field.split((5, 3, 4), values.dtype, -1, (1, 3))})
        plan = m.Exchange(origin, target, {"target": m.Select("source", (-1, 0, 1))})
        lease = self.leases[0]
        full = self.own(t.Tensor.from_array(lease, values))
        reversed_view = self.own(full[::-1, :, ::-1])
        bundle = self.own(t.Bundle(lease, {"source": reversed_view}))
        source = [self.own(origin.local(0).bind(bundle)), self.own(origin.local(1).bind())]
        parts = self.run_ranks(lambda i: plan.run(self.groups[i], source[i], self.leases[i]))
        desired = {"target": values[::-1, :, ::-1].transpose(2, 0, 1)}
        for i, result in enumerate(parts):
            equal(result.shard.arrays(), target.local(i).extract(desired))
        back = plan.inverse()
        received = self.run_ranks(lambda i: back.run(self.groups[i], parts[i].shard, self.leases[i]))
        equal(received[0].shard.arrays(), {"source": values[::-1, :, ::-1]})

    def test_bitwise(self):
        self.start(2)
        schema_ = t.Schema({"bf": t.Layout((5,), t.Scalar.BF16),
                            "fn": t.Layout((3,), t.Scalar.E4M3FN),
                            "e5": t.Layout((2,), t.Scalar.E5M2)})
        values = {"bf": np.array([0xffff, 0x8000, 0, 0x7f81, 0x1], "<u2"),
                  "fn": np.array([0x7f, 0xff, 0x81], np.uint8),
                  "e5": np.array([0x7c, 0xfe], np.uint8)}
        source = m.Placement.partition(schema_, 2)
        target = source.permute([1, 0])
        inputs = self.distribute(source, values, bits=True)
        plan = m.Exchange(source, target)
        results = self.run_ranks(lambda i: plan.run(self.groups[i], inputs[i], self.leases[i]))
        for i, result in enumerate(results):
            equal(result.shard.arrays(bits=True), target.local(i).extract(values, bits=True))

    def test_projection_and_duplication(self):
        self.start(2)
        values = tensors()
        source = m.Placement.partition(schema(values), 2)
        output = m.Field.balanced((9,), "int8", 2)
        target = m.Placement({"a": output, "b": output})
        plan = m.Exchange(source, target, {"a": m.Select("bias"), "b": m.Select("bias")})
        with self.assertRaisesRegex(ValueError, "duplicated"):
            plan.inverse()
        inputs = self.distribute(source, values)
        results = self.run_ranks(lambda i: plan.run(self.groups[i], inputs[i], self.leases[i]))
        for rank, result in enumerate(results):
            expected = source.local(rank).extract(values)["bias"]
            self.assertEqual(result.work.read, expected.nbytes)
            self.assertEqual(result.work.packed, 2 * expected.nbytes)
            with result.shard.bundle() as group, group.at("a") as a, group.at("b") as b:
                a.write(np.full_like(expected, -3))
                np.testing.assert_array_equal(b.read(), expected)
            equal(inputs[rank].arrays(), source.local(rank).extract(values))

    def test_ownership(self):
        self.start(1)
        expected = tensors()
        root = m.Placement.partition(schema(expected), 1)
        live, = self.distribute(root, expected)
        snapshot = self.own(live.freeze(versions=live.versions()))
        self.assertTrue(snapshot.frozen)
        self.assertFalse(snapshot.versions())
        with self.assertRaisesRegex(ValueError, "live"):
            snapshot.bundle()
        with self.assertRaisesRegex(ValueError, "limits"):
            snapshot.freeze(limits=d.ImageLimits(storage_bytes=1))
        with self.assertRaises(ValueError):
            snapshot.freeze(versions={"bias": 1})
        with live.bundle() as group, group.at("bias") as bias:
            bias.write(np.zeros(9, dtype="i1"))
        live.close()
        self.assertTrue(live.closed)
        with self.assertRaises(RuntimeError):
            live.freeze()
        equal(snapshot.arrays(), expected)
        move = m.Exchange(root, root)
        with copy(snapshot) as handle:
            snapshot.close()
            with move.run(self.groups[0], handle, self.leases[0], packing=t.Packing(seal=True)) as result:
                held = self.own(copy(result))
        equal(held.shard.arrays(), expected)
        with held.shard.bundle() as group, group.at("bias") as bias, self.assertRaises(d.DriverError):
            bias.write(np.zeros(9, dtype="i1"))


class Abort(Case):
    def prepare(self):
        self.start(2)
        self.data = tensors()
        self.src = m.Placement.partition(schema(self.data), 2)
        self.inputs = self.distribute(self.src, self.data)
        self.exchange = m.Exchange(self.src, self.src.root(0))

    def test_mismatched_equal_size(self):
        self.prepare()
        alternate = m.Exchange(self.src, self.src.root(1))
        plans = [self.exchange, alternate]
        self.reject(lambda i: plans[i].run(self.groups[i], self.inputs[i], self.leases[i]),
                    (ValueError,))
        for rank, source in enumerate(self.inputs):
            equal(source.arrays(), self.src.local(rank).extract(self.data))

    def test_stale_source(self):
        self.prepare()
        before = [part.versions() for part in self.inputs]
        with self.inputs[1].bundle() as piece, piece.at("bias") as bias:
            bias.write(bias.read())
        self.reject(lambda i: self.exchange.run(self.groups[i], self.inputs[i], self.leases[i],
                                                 versions=before[i]), (d.DriverError,))

    def test_budget(self):
        self.prepare()
        self.reject(lambda i: self.exchange.run(self.groups[i], self.inputs[i], self.leases[i],
                                                 budget=m.Budget(arrays=1) if i else m.Budget()),
                    (ValueError,))

    def test_upload_failure(self):
        self.prepare()
        dead = self.files[0].reserve()
        dead.close()
        self.reject(lambda i: self.exchange.run(self.groups[i], self.inputs[i], None if i else dead),
                    (d.DriverError, RuntimeError))
        for rank, source in enumerate(self.inputs):
            equal(source.arrays(), self.src.local(rank).extract(self.data))
            self.boards[rank].audit()

    def test_wrong_rank(self):
        self.prepare()
        self.reject(lambda i: self.exchange.run(self.groups[i], self.inputs[1-i], self.leases[i]),
                    (ValueError,))


class Forwarding(Case):
    def test_routed_statistics(self):
        self.start(4)
        data = tensors()
        src = m.Placement.partition(schema(data), 4)
        dest = m.Placement.partition(schema(data), 4, {"kernel": 2, "gain": 0}, root=3)
        exchange = m.Exchange(src, dest)
        inputs = self.distribute(src, data)
        results = self.run_ranks(lambda i: exchange.run(self.groups[i], inputs[i], self.leases[i]))
        transfers = [item for output in results for item in output.receipt.stages if item.totals]
        self.assertEqual(len(transfers), 4)
        traffic = sum(stage.report.traffic.sent_payload for stage in transfers)
        self.assertEqual(traffic, sum(stage.report.traffic.received_payload for stage in transfers))
        self.assertGreaterEqual(traffic, sum(exchange.schedule.work(i).outbound for i in range(4)))
        for stage in transfers:
            self.assertEqual(stage.totals.payload_bytes, traffic)
