# SPDX-License-Identifier: Apache-2.0

import itertools

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.checkpoint as v
import aigpu_ccl.managed as m
import aigpu_drm.tensor as t
from managed_case import schema
from vault_case import Local, dataset


class Tensors(Local):
    def test_across_partitions(self):
        values, src, inputs, entry = self.publish(4, leader=2, label="model")
        audit = self.vault.audit()
        self.assertEqual(audit.logical, src.logical_bytes)
        self.assertEqual(audit.files, 4)
        self.assertGreater(audit.compressed, 0)
        self.assertLess(audit.compressed, audit.frames)
        self.assertLess(entry.bytes, entry.logical)
        self.assertFalse(audit.orphans)
        self.assertEqual(set(entry.files()), {p.name for p in self.vault.path.glob("*-*.ags")})
        self.assertEqual(self.vault.inspect("model").schema.storage, src)
        for item in inputs:
            item.close()
        for n in [1, 3, 4, 7]:
            self.start(n)
            dst = m.Placement.partition(schema(values), n, {"dense": 2, "zz_complex": 1,
                                                          "raw": 0, "zeros": 0}, root=n-1)
            dst = dst.permute(reversed(range(n)))
            with self.subTest(ranks=n):
                loaded = self.restore(dst, revision="model", leader=n-1,
                                      packing=t.Packing(seal=True, mapped=False))
                self.check(dst, values, loaded)

    def test_root_and_empty_ranks(self):
        self.start(4, limits=c.Limits(metadata_bytes=16, gathered_bytes=84))
        values = {"a": np.array(3.25 - 2j, dtype="c16")}
        plan = m.Placement.partition(schema(values), 4, root=1)
        inputs = self.distribute(plan, values)
        saved = self.save(plan, inputs, leader=2)
        self.assertEqual([result.part.stored == 0 for result in saved], [True, False, True, True])
        self.assertEqual(list(saved[0].entry.parts()), [1])
        self.assertEqual(self.vault.audit().files, 1)
        result = self.restore(plan.root(3))
        self.check(plan.root(3), values, result)

    def test_disjoint_cost(self):
        self.start(4)
        values = {"data": np.arange(16 * 4096, dtype="i4").reshape(16, 4096)}
        plan = m.Placement.partition(schema(values), 4, {})
        inputs = self.distribute(plan, values)
        entry = self.save(plan, inputs, encoding=v.Encoding(4096, 0))[0].entry
        self.assertGreater(entry.bytes, entry.logical)
        self.assertEqual(self.vault.audit().compressed, 0)
        first = m.Placement.partition(schema(values), 4)
        second = m.Placement.partition(schema(values), 4, {"data": 1})
        for plan in (first, second):
            result = self.restore(plan)
            self.check(plan, values, result)
            for cost in self.vault.estimate(plan):
                self.assertEqual(len(cost.files), 1)
                self.assertEqual(cost.logical, 16 * 4096)
                self.assertEqual(cost.selected, 16)
                self.assertEqual(cost.skipped, 48)
                self.assertEqual(cost.excess, 0)
                self.assertGreater(cost.bytes, cost.logical)
                self.assertLess(cost.bytes, entry.bytes // 3)
        fine = m.Placement.partition(schema(values), 8, {"data": 1})
        for cost in self.vault.estimate(fine):
            self.assertEqual(cost.excess, cost.logical)

    def test_strided_guarded_and_frozen(self):
        self.start(3)
        data = np.arange(17 * 13 * 22, dtype="f4").reshape(17, 13, 22)
        values = {"x": data[::-1, ::2, ::-1]}
        src = m.Placement.partition(schema(values), 3, {}, root=2)
        dst = m.Placement.partition(schema(values), 3, {"x": 2})
        inputs = [self.own(src.local(i).bind()) for i in range(2)]
        root = self.leases[2]
        with t.Tensor.from_array(root, data) as tensor, tensor[::-1, ::2, ::-1] as view:
            with t.Bundle(root, {"x": view}) as group:
                inputs.append(self.own(src.local(2).bind(group)))
                self.run_ranks(lambda i: self.vault.save(
                    self.groups[i], src, inputs[i], expected=0, versions=inputs[i].versions()))
                frozen = self.own(inputs[2].freeze())
                tensor.write(np.zeros_like(data))
                self.save(src, [*inputs[:2], frozen], expected=1)
        for revision in [1, 2]:
            self.check(dst, values, self.restore(dst, revision=revision))

    def test_bit_patterns(self):
        self.start()
        random = np.random.default_rng(4)
        values, fields = {}, {}
        for index, scalar in enumerate(t.Scalar):
            key = f"x_{index:02d}"
            shape = (12, 15, 7) if index else (3, 7)
            fields[key] = m.Field.balanced(shape, scalar, self.size, axis=index % len(shape))
            raw = random.bytes(int(np.prod(shape)) * scalar.width)
            values[key] = np.frombuffer(raw, scalar.bits).reshape(shape)
        src = m.Placement(fields)
        dest = m.Placement.partition(src.schema, self.size)
        inputs = self.distribute(src, values, bits=True)
        self.save(src, inputs)
        self.check(dest, values, self.restore(dest), bits=True)

    def test_high_dimensional_intersections(self):
        self.start(4)
        mesh = c.MeshLayout(("x", "y"), (2, 2))
        values = {"a": np.arange(5, dtype="u1"), "x": np.arange(3**8, dtype="i8").reshape((3,) * 8)}
        plans = []
        for axes in itertools.combinations((0, 1, 6, 7), 2):
            plans.append(m.Placement({"a": m.Field.balanced((5,), "u1", 4),
                                      "x": m.Field.tiled((3,) * 8, "i8", mesh, axes)}))
        inputs = self.distribute(plans[0], values)
        self.save(plans[0], inputs)
        for plan in plans:
            self.check(plan, values, self.restore(plan))

    def test_versions_and_aliases(self):
        self.start(2)
        values = dataset()
        placement = m.Placement.partition(schema(values), 2)
        inputs = self.distribute(placement, values)
        cold = self.save(placement, inputs, leader=0)
        loads = self.restore(placement)
        hot = self.save(placement, loads, leader=1, expected=1, generation=1)
        for a, b in zip(cold, hot):
            self.assertEqual(a.part.digest, b.part.digest)
            self.assertNotEqual(a.entry.nonce, b.entry.nonce)
        self.check(placement, values, loads)
