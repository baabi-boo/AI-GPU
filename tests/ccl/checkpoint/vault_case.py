# SPDX-License-Identifier: Apache-2.0
"""Software-board shards and local collective groups for sharded persistence tests."""

from copy import copy

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.checkpoint as v
import aigpu_ccl.managed as m
from managed_case import Case, equal, schema, tensors


def dataset():
    source = tensors()
    random = np.random.default_rng(77)
    source.update(
        a_small=np.arange(11, dtype=np.uint8),
        dense=random.normal(size=(29, 17, 13)).astype(np.float32),
        raw=random.integers(-128, 128, size=(1024, 63), dtype=np.int8),
        zz_complex=random.random((31, 77)).astype(np.complex128) + 3j,
        zeros=np.zeros((113, 21), dtype=np.uint64),
    )
    return source


class Local(Case):
    def setUp(self):
        super().setUp()
        self.vault = v.Vault.create(self.path / "data")

    def reconnect(self):
        self.start(self.size)

    def save(self, plan, inputs, *, expected=0, label="", leader=0,
             encoding=v.Encoding(4096, 1), vault=None, **options):
        vault = self.vault if vault is None else vault

        def save(rank):
            return vault.save(self.groups[rank], plan, inputs[rank], leader=leader, encoding=encoding,
                              expected=expected, label=label, call=c.Call(115), **options)
        result = self.run_ranks(save)
        entry = vault.catalog().lookup()
        record = vault.inspect()
        self.assertEqual(entry.number, expected + 1)
        self.assertEqual(entry.label, label)
        self.assertEqual(entry.logical, record.logical)
        self.assertEqual(entry.bytes, record.stored + entry.manifest_bytes)
        for rank, step in enumerate(result):
            self.receipt(step.receipt, rank, 115)
            self.assertEqual(step.receipt.tensor_totals.payload_bytes, 0)
            self.assertEqual(step.receipt.stages[-1].kind, "committed")
            self.assertEqual(step.entry, entry)
            self.assertEqual(step.part, record.parts[rank])
        return result

    def restore(self, plan, *, leader=0, revision=0, vault=None, **options):
        vault = self.vault if vault is None else vault
        storage = plan if isinstance(plan, m.Placement) else plan.layout.storage
        estimated = vault.estimate(storage, revision=revision)

        def get(rank):
            return vault.restore(self.groups[rank], plan, self.leases[rank], revision=revision,
                                 leader=leader, call=c.Call(116), **options)
        result = self.run_ranks(get)
        entry = vault.catalog().lookup(revision)
        outputs = []
        for rank, step in enumerate(result):
            self.receipt(step.receipt, rank, 116)
            self.assertEqual(step.entry, entry)
            self.assertEqual(step.receipt.stages[-1].kind, "restored")
            self.assertEqual(step.receipt.tensor_totals.payload_bytes, 0)
            self.assertEqual(step.cost, estimated[rank])
            self.assertEqual(step.cost.logical, storage.local(rank).logical_bytes)
            with copy(step) as held:
                step.close()
                self.assertTrue(step.output.closed)
                self.assertFalse(held.output.closed)
                outputs.append(self.own(held.output.retain()))
            self.boards[rank].audit()
        return outputs

    def check(self, plan, values, results, *, bits=False):
        for rank, shard in enumerate(results):
            local = plan.local(rank)
            self.assertEqual(shard.local, local)
            equal(shard.arrays(bits=bits), local.extract(values, bits=bits))

    def publish(self, count=3, **kwargs):
        self.start(count)
        values = dataset()
        plan = m.Placement.partition(schema(values), count)
        inputs = self.distribute(plan, values)
        result = self.save(plan, inputs, **kwargs)
        return values, plan, inputs, result[0].entry
