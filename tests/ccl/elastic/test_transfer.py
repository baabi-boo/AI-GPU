# SPDX-License-Identifier: Apache-2.0
"""Bitwise, bounded multi-round transfers including disjoint owner groups."""

from copy import copy

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.elastic as e
import aigpu_ccl.managed as m
import aigpu_drm as d
import aigpu_drm.tensor as t
from elastic_case import Elastic
from managed_case import equal, schema, tensors


class Transfers(Elastic):
    def exchange(self, plan, inputs):
        def run(i):
            member = plan.bridge.member(i)
            lease = None if member.leaving else self.leases[i]
            versions = None if member.joining else inputs[i].versions()
            bound = m.Budget(arrays=max(1, plan.work(i).arrays))
            return e.transfer(self.groups[i], plan, inputs[i], lease, versions=versions,
                              packing=t.Packing(seal=True), budget=bound, call=c.Call(824))
        outputs = self.run_ranks(run)
        self.check(plan, outputs, 824)
        return outputs

    def test_split_scalars_and_strided_boxes(self):
        self.start(4, limits=c.Limits(metadata_bytes=71, gathered_bytes=1024),
                   options=c.Options(algorithm="pairwise"))
        values = tensors()
        values["extra"] = np.arange(90, dtype="i2").reshape(3, 2, 5, 3)
        src = m.Placement.partition(schema(values), 2)
        dst = m.Placement.partition(schema(values), 3, {"kernel": 2, "extra": 3}, root=2)
        bridge = e.Bridge((2, 0), (3, 1, 0))
        plan = e.Ownership(src, dst, limits=e.Limits(window=13)).bind(bridge)
        self.assertGreater(len(plan.windows), 6)
        inputs = self.distribute_at(src, values, bridge.before)
        outputs = self.exchange(plan, inputs)
        for j, worker in enumerate(bridge.after):
            equal(outputs[worker].output.arrays(), dst.local(j).extract(values))
        original = self.exchange(plan.reverse(), [item.output for item in outputs])
        for i, worker in enumerate(bridge.before):
            equal(original[worker].output.arrays(), inputs[worker].arrays())
        with copy(original[0]) as held:
            original[0].close()
            equal(held.output.arrays(), src.local(1).extract(values))
            with held.output.bundle() as group, group.at("bias") as view:
                with self.assertRaises(d.DriverError):
                    view.write(view.read())

    def test_disjoint_with_empty(self):
        self.start(5)
        values = {"a": np.array(5.5 - 3j, dtype="c16")}
        src = m.Placement.partition(schema(values), 2)
        dst = m.Placement.partition(schema(values), 3, root=2)
        bridge = e.Bridge((0, 2), (1, 3, 4))
        plan = e.Ownership(src, dst, limits=e.Limits(window=1)).bind(bridge)
        inputs = self.distribute_at(src, values, bridge.before)
        self.assertTrue(inputs[2].empty)
        self.assertEqual(len(plan.windows), 16)
        results = self.exchange(plan, inputs)
        self.assertTrue(results[1].output.empty)
        self.assertTrue(results[3].output.empty)
        self.assertIsNone(results[2].output)
        equal(results[4].output.arrays(), values)

    def test_no_remote_bytes(self):
        self.start()
        values = tensors()
        src = m.Placement.partition(schema(values), 3)
        dst = src.permute([2, 0, 1])
        ownership = e.Ownership(src, dst)
        bridge = ownership.choose()
        plan = ownership.bind(bridge)
        self.assertEqual(plan.transferred, 0)
        self.assertEqual(plan.retained, src.logical_bytes)
        inputs = self.distribute(src, values)
        outputs = self.exchange(plan, inputs)
        for i, result in enumerate(outputs):
            equal(result.output.arrays(), inputs[i].arrays())
            self.assertFalse(any(item.totals for item in result.receipt.stages))

    def test_frozen_source_signed_view(self):
        self.start()
        data = np.arange(3*7*9, dtype="i2").reshape(3, 7, 9)
        values = {"features": data[::-1, :, ::-1]}
        src = m.Placement.partition(schema(values), 1)
        dst = m.Placement.partition(schema(values), 2, {"features": 2})
        bridge = e.Bridge((1,), (0, 2))
        plan = e.Ownership(src, dst, limits=e.Limits(window=17)).bind(bridge)
        lease = self.leases[1]
        with t.Tensor.from_array(lease, data) as tensor, tensor[::-1, :, ::-1] as view:
            with t.Bundle(lease, {"features": view}) as bundle, src.local(0).bind(bundle) as live:
                image = self.own(live.freeze())
        results = self.exchange(plan, [None, image, None])
        for rank, worker in enumerate(bridge.after):
            equal(results[worker].output.arrays(), dst.local(rank).extract(values))

    def test_nan_payloads(self):
        self.start(2)
        typed = t.Schema({"bf": t.Layout((7,), t.Scalar.BF16),
                          "fp8": t.Layout((5,), t.Scalar.E4M3FN)})
        values = {"bf": np.array([0x7f80, 0x7fc1, 0xffff, 0x8000, 0, 0x7f81, 1], "u2"),
                  "fp8": np.array([0xff, 0x7f, 0x00, 0x81, 0x80], "u1")}
        src = m.Placement.partition(typed, 2)
        inputs = self.distribute(src, values, bits=True)
        dst = src.permute((1, 0))
        plan = e.Ownership(src, dst, limits=e.Limits(window=3)).bind()
        results = self.exchange(plan, inputs)
        for j, result in enumerate(results):
            equal(result.output.arrays(bits=True), dst.local(j).extract(values, bits=True))


class Failures(Elastic):
    def prepare(self):
        self.start(3)
        self.values = tensors()
        self.src = m.Placement.partition(schema(self.values), 2)
        self.dst = m.Placement.partition(schema(self.values), 2, {"kernel": -1})
        self.bridge = e.Bridge((0, 1), (1, 2))
        self.plan = e.Ownership(self.src, self.dst, limits=e.Limits(window=32)).bind(self.bridge)
        self.inputs = self.distribute_at(self.src, self.values, self.bridge.before)
        self.out = [None, *self.leases[1:]]

    def test_version_race(self):
        self.prepare()
        guards = [inp.versions() if inp is not None else None for inp in self.inputs]
        with self.inputs[1].bundle() as data, data.at("bias") as view:
            view.write(view.read())
        self.reject(lambda i: e.transfer(self.groups[i], self.plan, self.inputs[i], self.out[i],
                                         versions=guards[i]), (d.DriverError,))

    def test_joiner(self):
        self.prepare()
        self.inputs[2] = self.inputs[1]
        self.reject(lambda i: e.transfer(self.groups[i], self.plan, self.inputs[i], self.out[i]),
                    (ValueError,))

    def test_leaver(self):
        self.prepare()
        self.reject(lambda i: e.transfer(self.groups[i], self.plan, self.inputs[i], self.leases[i]),
                    (ValueError,))

    def test_board_failure(self):
        self.prepare()
        self.out[2] = self.files[2].reserve()
        self.out[2].close()
        self.reject(lambda i: e.transfer(self.groups[i], self.plan, self.inputs[i], self.out[i]),
                    (d.DriverError, RuntimeError))
        for i, inp in enumerate(self.inputs[:2]):
            equal(inp.arrays(), self.src.local(i).extract(self.values))
        for board in self.boards:
            board.audit()

    def test_stage_guard(self):
        self.prepare()
        limit = m.Budget(arrays=self.plan.work(1).arrays - 1)
        self.reject(lambda i: e.transfer(self.groups[i], self.plan, self.inputs[i], self.out[i],
                                         budget=limit if i == 1 else m.Budget()), (ValueError,))

    def test_metadata_mismatch(self):
        self.prepare()
        alternate = e.Ownership(self.src, self.dst, limits=e.Limits(window=31)).bind(self.bridge)
        self.reject(lambda i: e.transfer(self.groups[i], self.plan if i else alternate,
                                         self.inputs[i], self.out[i]), (ValueError,))
