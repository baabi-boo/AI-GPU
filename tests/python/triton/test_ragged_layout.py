# SPDX-License-Identifier: Apache-2.0
"""Cross-check the exact padding/launch frontier and address inversion."""

from dataclasses import replace
import random
import unittest

from aigpu_cc import InvalidIR
import aigpu_triton as gpu
from aigpu_triton import ragged as r


def brute(shape, limits, minimum, storage):
    rows = sorted(shape.lengths)
    result = {}
    for mask in range(1 << (len(rows)-1)):
        starts = [0]+[i for i in range(1, len(rows)) if mask & (1 << (i-1))]
        count = len(starts)
        if count > limits.launches:
            continue
        cost = 0
        for head, end in zip(starts, [*starts[1:], len(rows)]):
            n = end-head
            width = next((w for w in limits.widths if w >= max(minimum, rows[end-1])), None)
            if not width or n > limits.programs or n*width > limits.tile_elements:
                break
            if n*storage.bytes_per_program(width) > limits.staging_bytes:
                break
            cost += n*width
        else:
            if cost <= limits.padded_elements:
                result[count] = min(cost, result.get(count, cost))
    return result


class Layout(unittest.TestCase):
    def test_exhaustive_partitions(self):
        rng = random.Random(403)
        storage = r.Staging(13, 3)
        for trial in range(220):
            n = rng.randint(1, 9)
            shape = r.Shape((rng.randint(1, 9), *(rng.randint(0, 10) for _ in range(n-1))))
            policy = r.Limits(
                widths=(1, 3, 6, 8, 10), programs=rng.randint(1, 7), launches=rng.randint(1, 8),
                tile_elements=rng.randint(8, 61), padded_elements=rng.randint(19, 74),
                staging_bytes=rng.randint(98, 519),
            )
            penalty = rng.randrange(20)
            minimum = rng.randint(1, 6)
            expected = brute(shape, policy, minimum, storage)
            with self.subTest(trial=trial):
                if not expected:
                    with self.assertRaises(gpu.ResourceError):
                        r.Layout(shape, limits=policy, minimum=minimum, penalty=penalty, staging=storage)
                    continue
                layout = r.Layout(shape, limits=policy, minimum=minimum, penalty=penalty, staging=storage)
                self.assertEqual({c.launches: c.cells for c in layout.candidates}, expected)
                count = min(expected, key=lambda k: (expected[k]+k*penalty, k))
                self.assertEqual(layout.selected.launches, count)
                self.assertEqual(sum(t.padding for t in layout.tiles), layout.padding)
                self.assertEqual([row for t in layout.tiles for row in t.rows],
                                 sorted(range(n), key=shape.lengths.__getitem__))

    def test_offset_conversion(self):
        s = r.Shape.from_offsets([0, 0, 5, 5, 6, 8, 8, 8, 9, 10])
        self.assertEqual(s.lengths, (0, 5, 0, 1, 2, 0, 0, 1, 1))
        layout = r.Layout(s, limits=r.Limits(widths=[2, 3, 5], programs=3))
        seen = set()
        holes = 0
        for tile in layout.tiles:
            for i, row in enumerate(tile.rows):
                for k in range(tile.width):
                    p = layout.position(tile.ordinal, i, k)
                    self.assertEqual((p.row, p.column, p.local), (row, k, i*tile.width+k))
                    if k >= s.lengths[row]:
                        self.assertIsNone(p.offset)
                        holes += 1
                    else:
                        self.assertNotIn(p.offset, seen)
                        seen.add(p.offset)
                        self.assertEqual(layout.route(p.offset), p)
                        self.assertEqual(s.locate(p.offset), (row, k))
        self.assertEqual(holes, layout.padding)
        self.assertEqual(seen, set(range(s.elements)))
        for bad in (-1, 10, 1000, False):
            with self.assertRaises(InvalidIR):
                layout.route(bad)
        for address in ((0, 4, 0), (-1, 0, 0), (0, 0, 5), (3, 0, 0)):
            with self.assertRaises(InvalidIR):
                layout.position(*address)

    def test_mutation_and_ties(self):
        rows = [1, 1, 1, 1, 9]
        widths = [1, 9]
        layout = r.Layout(r.Shape(rows), limits=r.Limits(widths), penalty=32)
        digest = layout.digest()
        self.assertEqual(layout.selected, r.Choice(1, 45))
        rows[3] = widths[0] = 77
        self.assertEqual(layout.digest(), digest)
        small = r.Layout(layout.shape, limits=layout.limits, penalty=31)
        self.assertEqual(small.selected, r.Choice(2, 13))
        self.assertEqual(small.signatures, ((4, 1), (1, 9)))
        self.assertNotEqual(small.digest(), digest)

    def test_limits(self):
        for values in ((), (0,), (2, -1), (True, 3), [65537], [1]*65537, [65536]*32768):
            with self.assertRaises(InvalidIR):
                r.Shape(values)
        for offsets in ([1, 2], [0], [0, True], [0, 1, 0], [0, 65537]):
            with self.assertRaises(InvalidIR):
                r.Shape.from_offsets(offsets)
        for widths in ([8, 7], [2, 2], [1.], (), [0], tuple(range(1, 66))):
            with self.assertRaises(InvalidIR):
                r.Limits(widths)
        shape = r.Shape((0, 1, 5))
        layout = r.Layout(shape)
        for key, limit in (
                ("widths", (1, 4)), ("tile_elements", 7), ("padded_elements", 23),
                ("transitions", layout.visits-1), ("staging_bytes", 35)):
            with self.assertRaises(gpu.ResourceError):
                r.Layout(shape, limits=replace(layout.limits, **{key: limit}))
        self.assertEqual(layout.visits, 6)
        self.assertEqual(r.Layout(shape, limits=r.Limits(transitions=6)).visits, 6)

    def test_launch_limits_do_not_force_large_temporary_arrays(self):
        s = r.Shape((1,)*65536)
        with self.assertRaisesRegex(gpu.ResourceError, "predecessor visits"):
            r.Layout(s, limits=r.Limits(programs=1, launches=256, transitions=4096))

    def test_staging_boundary(self):
        s = r.Shape([2, 3, 7])
        high = r.Layout(s, limits=r.Limits(widths=[8], staging_bytes=108))
        low = r.Layout(s, limits=r.Limits(widths=[8], staging_bytes=107))
        self.assertEqual(len(high.tiles), 1)
        self.assertEqual(len(low.tiles), 2)
        self.assertEqual(low.tiles[0].programs, 1)
        with self.assertRaises(gpu.ResourceError):
            r.Layout(s, limits=r.Limits(widths=[8], staging_bytes=107, launches=1))
