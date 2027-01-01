# SPDX-License-Identifier: Apache-2.0
"""Segment-indexed tensors on packed variable-length batches."""

import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, autodiff as ad, reference, scan
from aigpu_cc.passes import CapacityError


class Ragged(unittest.TestCase):
    lengths = (0, 3, 2, 0, 0, 4, 1, 0)
    packed = scan.Partition(lengths)

    def test_positions(self):
        p = self.packed
        self.assertEqual(p, scan.Partition.from_offsets((0, 0, 3, 5, 5, 5, 9, 10, 10)))
        self.assertEqual(p.interval(4), (5, 5))
        self.assertEqual(p.locate(5), (5, 0))
        self.assertEqual(p.locate(8), (5, 3))
        self.assertEqual(p.locate(9), (6, 0))
        for invalid in ((), (False, 4), (0, 0), (1, -1), [1]):
            with self.assertRaises(InvalidIR):
                scan.Partition(invalid)
        for invalid in ((1, 2), (0, 2, 1), (0,)):
            with self.assertRaises(InvalidIR):
                scan.Partition.from_offsets(invalid)
        with self.assertRaises(InvalidIR):
            p.locate(10)

    def test_endpoints_and_sums(self):
        p = self.packed
        for dtype in ("fp16", "bf16", "u8"):
            b = Builder()
            x = b.input("x", (p.samples, 2), dtype)
            r = p.bind(b, x)
            first, last = r.endpoint(first=True), r.endpoint()
            forward = r.prefix()
            exclusive = r.prefix(reverse=True, exclusive=True)
            a, z = r.sum(), r.sum(reverse=True)
            self.assertEqual(r.group_shape, (p.segments, 2))
            self.assertEqual(r.sum(), a)
            self.assertEqual(r.metadata_bytes, 9*p.segments+2*p.samples)
            data = np.arange(p.samples*2).reshape(-1, 2)
            actual = reference.evaluate(b.finish(first, last, forward, exclusive, a, z),
                                        {x: Tensor.from_array(data, b.type(x))})
            np.testing.assert_array_equal(actual[a].array(), actual[z].array())
            for j, length in enumerate(p.lengths):
                group = slice(*p.interval(j))
                items = data[group]
                np.testing.assert_array_equal(actual[a].array()[j], items.sum(axis=0))
                for label, ix in ((first, 0), (last, -1)):
                    np.testing.assert_array_equal(actual[label].array()[j], items[ix] if length else [0, 0])
                np.testing.assert_array_equal(actual[forward].array()[group], items.cumsum(axis=0))
                suffix = items[::-1].cumsum(axis=0)[::-1]-items
                np.testing.assert_array_equal(actual[exclusive].array()[group], suffix)

    def test_stats(self):
        b = Builder()
        p = self.packed
        x = b.input("x", (2, p.samples, 3), "fp16", "column")
        r = p.bind(b, x, axis=-2)
        mean, center, var, norm = r.mean(), r.centered(), r.variance(), r.normalize(.125)
        metadata = r.metadata_bytes
        self.assertEqual(r.normalize(.125), norm)
        self.assertEqual(metadata, r.metadata_bytes)
        data = np.arange(2*p.samples*3).reshape(2, p.samples, 3)-23.
        result = reference.evaluate(b.finish(mean, center, var, norm), {x: Tensor.from_array(data, b.type(x))})
        for j, length in enumerate(p.lengths):
            if not length:
                self.assertFalse(result[mean].array()[:, j].any())
                self.assertFalse(result[var].array()[:, j].any())
                continue
            group = slice(*p.interval(j))
            items = data[:, group]
            mu, variance = items.mean(axis=1), items.var(axis=1)
            np.testing.assert_allclose(result[mean].array()[:, j], mu)
            np.testing.assert_allclose(result[var].array()[:, j], variance)
            centered = items-mu[:, None]
            np.testing.assert_allclose(result[center].array()[:, group], centered)
            np.testing.assert_allclose(result[norm].array()[:, group], centered/np.sqrt(variance[:, None]+.125),
                                       rtol=2.e-6)

    def test_gradient(self):
        b = Builder()
        x = b.input("x", (self.packed.samples,))
        r = self.packed.bind(b, x)
        mu, variance = r.mean(), r.variance()
        energy = b.op("add", mu, variance)
        loss = b.op("sum", energy, axes=(0,))
        tape = ad.grad(b.finish(loss), x)
        data = np.arange(self.packed.samples, dtype="f4")
        grad = tape.run({x: Tensor.from_array(data)}).gradients[x].array()
        for j, length in enumerate(self.lengths):
            group = slice(*self.packed.interval(j))
            if length:
                pieces = data[group]
                np.testing.assert_allclose(grad[group], (1.+2*(pieces-pieces.mean()))/length, atol=2.e-7)

    def test_limits(self):
        b = Builder()
        x = b.input("x", (self.packed.samples,), "i8")
        r = self.packed.bind(b, x, metadata_bytes=self.packed.samples)
        self.assertEqual(r.prefix(), r.prefix())
        with self.assertRaises(CapacityError):
            r.prefix(reverse=True)
        with self.assertRaises(InvalidIR):
            r.mean()
        with self.assertRaises(InvalidIR):
            r.expand(x)
        with self.assertRaises(InvalidIR):
            self.packed.bind(b, b.input("y", (1,)))
        with self.assertRaises(InvalidIR):
            r.endpoint(first=1)
        with self.assertRaises(InvalidIR):
            r.normalize(0.)


if __name__ == "__main__":
    unittest.main()
