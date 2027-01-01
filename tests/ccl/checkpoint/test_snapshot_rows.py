# SPDX-License-Identifier: Apache-2.0
"""Read variable-width probes spanning owner, field, scalar and compression boundaries."""

from collections import Counter
from unittest.mock import patch

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.checkpoint as v
from aigpu_ccl.checkpoint import frames
import aigpu_ccl.managed as m
from aigpu_drm.tensor import Scalar
from managed_case import schema
from vault_case import Local


class Rows(Local):
    def test_permuted_mesh(self):
        self.start(6)
        rng = np.random.default_rng(787)
        shape = (21, 6, 83)
        data = {
            "a": np.arange(23, dtype="u1"),
            "f": rng.normal(size=shape).astype("f4"),
            "q": np.array(1j, "c16") + rng.normal(size=shape).astype("c16"),
            "z": np.array(7.125, "f8"),
        }
        mesh = c.MeshLayout(("hosts", "subgroups"), (2, 3))
        fields = {
            "a": m.Field.balanced((23,), "u1", 6),
            "f": m.Field.tiled(shape, "f4", mesh, (1, 2)),
            "q": m.Field.tiled(shape, "c16", mesh, (0, 2)),
            "z": m.Field.owner((), "f8", 6),
        }
        plan = m.Placement(fields).permute((2, 4, 0, 5, 1, 3))
        self.save(plan, self.distribute(plan, data), label="indices")
        point = self.vault.snapshot("indices")
        requests = {
            "a": [0, 11, 0, 12, 22],
            "f": [1, 1, 10, 11, 12, 17, 20, 11, 3],
            "q": [20, 20, 19, 0, 1, 4, 13],
            "z": [0, 0, 0],
        }
        with patch.object(frames.Reader, "read", side_effect=AssertionError("estimate read a frame")):
            estimate = point.estimate_rows(requests)
        real = frames.Reader.read
        reads = Counter()

        def count(reader, frame):
            reads[reader.part.digest, frame.offset] += 1
            return real(reader, frame)

        with patch.object(frames.Reader, "read", count):
            result = point.rows(requests)
        self.assertEqual(result.cost, estimate)
        self.assertEqual(set(reads.values()), {1})
        self.assertEqual(estimate.selected, len(reads))
        self.assertEqual(estimate.rows, sum(map(len, requests.values())))
        self.assertEqual(estimate.unique, sum(len(set(xs)) for xs in requests.values()))
        self.assertLess(estimate.runs, estimate.intersections)
        self.assertEqual(estimate.logical, sum(a.nbytes for a in result.arrays.values()))
        self.assertEqual(len(estimate.files), 6)
        self.assertLess(estimate.copied, estimate.logical)
        self.assertLessEqual(estimate.copied, estimate.decoded)
        self.assertGreater(estimate.duplicates, 0)
        self.assertEqual(estimate.bytes, sum(a.bytes for a in estimate.files))
        for key, rows in requests.items():
            self.assertEqual(result.indices[key], tuple(rows))
            expected = data[key] if data[key].ndim else data[key].reshape(1)
            np.testing.assert_array_equal(result[key], expected[rows])
            self.assertTrue(result[key].flags.c_contiguous)
            self.assertEqual(result[key].dtype, data[key].dtype)
        requests["a"].clear()
        self.assertEqual(result.indices["a"], (0, 11, 0, 12, 22))
        result["a"][0] = 255
        self.assertEqual(point.rows({"a": [0]})["a"][0], 0)
        with self.assertRaises(TypeError):
            result.arrays["x"] = data["f"]

    def test_full_and_partial(self):
        self.start(3)
        data = {"x": np.arange(33 * 256, dtype="u4").reshape(33, 256)}
        plan = m.Placement.partition(schema(data), 3, {}, root=1)
        self.save(plan, self.distribute(plan, data), encoding=v.Encoding(4096, 0))
        point = self.vault.snapshot()
        all_rows = point.rows({"x": range(33)})
        self.assertEqual(all_rows.cost.runs, 1)
        self.assertEqual(all_rows.cost.selected, 9)
        self.assertEqual(all_rows.cost.duplicates, 0)
        self.assertEqual(all_rows.cost.files[0].owner, 1)
        np.testing.assert_array_equal(all_rows["x"], data["x"])
        few = {"x": (31, 1, 0, 31, 3, 0)}
        probe = point.rows(few)
        self.assertEqual(probe.cost.selected, 2)
        self.assertEqual(probe.cost.decoded, 8192)
        self.assertEqual(probe.cost.duplicates, 2048)
        self.assertLess(probe.cost.bytes, all_rows.cost.bytes // 3)
        file = self.vault.path / list(point.entry.files())[1]
        data = bytearray(file.read_bytes())
        data[-1] ^= 1
        file.write_bytes(data)
        np.testing.assert_array_equal(point.rows(few)["x"], probe["x"])
        self.assertRaises(v.Corrupt, point.rows, {"x": [32]})
        self.assertRaises(v.Corrupt, point.verify)

    def test_raw(self):
        self.start(2)
        rng = np.random.default_rng(77)
        values, fields = {}, {}
        for i, scalar in enumerate(Scalar):
            key = f"value_{i:02}"
            fields[key] = m.Field.balanced((17, 73), scalar, 2, axis=i % 2)
            raw = rng.bytes(17 * 73 * scalar.width)
            values[key] = np.frombuffer(raw, scalar.bits).reshape(17, 73)
        plan = m.Placement(fields)
        self.save(plan, self.distribute(plan, values, bits=True))
        pick = [4, 6, 0, 4, 1, 3]
        result = self.vault.snapshot().rows({name: pick for name in values}, bits=True)
        for name, data in values.items():
            self.assertEqual(result[name].dtype, data.dtype)
            self.assertEqual(result[name].tobytes(), data[pick].tobytes())

    def test_admission(self):
        self.publish()
        point = self.vault.snapshot()
        for invalid in ({}, {"wrong": [0]}, {"step": [1]}, {"z": []}, {"bias": (-1,)},
                        {"gain": [True]}, {"kernel": {1, 2}}, {"a_small": [11]}):
            self.assertRaises((TypeError, ValueError), point.rows, invalid)
        self.assertRaises(TypeError, point.rows, {"bias": [0]}, bits=1)
        request = {"raw": [10, 500, 900], "dense": [1, 7]}
        valid = point.estimate_rows(request)
        with patch.object(frames.Reader, "read", side_effect=AssertionError("read before admission")):
            self.assertRaises(ValueError, point.rows, request, budget=m.Budget(arrays=valid.arrays-1))
            self.assertRaises(ValueError, point.rows, request, limits=v.RowLimits(requests=4))
            self.assertRaises(ValueError, point.rows, request,
                              limits=v.RowLimits(intersections=valid.intersections-1))
        self.assertEqual(point.rows(request, budget=m.Budget(arrays=valid.arrays)).cost, valid)

        def mutating():
            self.vault.resize(v.Retention(entries=7), generation=1)
            yield 0

        self.assertRaises(v.Conflict, point.rows, {"step": mutating()})
