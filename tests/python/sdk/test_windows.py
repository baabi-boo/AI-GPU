# SPDX-License-Identifier: Apache-2.0
"""Byte-exact tensor windows, including noncontiguous inner cuts."""

from io import BytesIO
from itertools import product
from math import prod
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

from aigpu_sdk.checkpoint import save_weights
from aigpu_sdk.safetensors_io import TensorData
from aigpu_sdk.weights import CheckpointError, WeightLimits, open_weights
from aigpu_sdk.windows import Window, read_window


def _flat(shape, point):
    result = 0
    for i, n in zip(point, shape):
        result = result*n+i
    return result


def _positions(box):
    for point in product(*(range(a, b) for a, b in zip(box.start, box.stop))):
        yield _flat(box.shape, point)


class Windows(unittest.TestCase):
    def test_rectangles(self):
        rng = random.Random(81)
        for shape in [(), (0,), (3,), (5, 3), (2, 0, 1), (3, 5, 4), (1, 4, 5, 2, 4)]:
            source = rng.randbytes(prod(shape)*2)
            for count in range(80):
                intervals = [sorted((rng.randrange(n+1), rng.randrange(n+1))) for n in shape]
                begin, end = zip(*intervals) if shape else ((), ())
                cut = Window(shape, tuple(begin), tuple(end))
                pos = tuple(_positions(cut))
                self.assertEqual(cut.elements, len(pos))
                expected_runs = sum(i == 0 or pos[i] != pos[i-1]+1 for i in range(len(pos)))
                self.assertEqual(cut.runs, expected_runs)
                self.assertEqual(cut.runs, len(list(cut.spans(2))))
                expected = b"".join(source[2*i:2*i+2] for i in pos)
                wrapped = BytesIO(b"start"+source+b"end")
                self.assertEqual(cut.gather(wrapped, 2, offset=5), expected)
                target = bytearray(source)
                replacement = rng.randbytes(cut.elements*2)
                for i, j in enumerate(pos):
                    target[2*j:2*j+2] = replacement[2*i:2*i+2]
                cut.scatter(wrapped, replacement, 2, offset=5)
                self.assertEqual(wrapped.getvalue(), b"start"+target+b"end")
                self.assertEqual(Window.full(shape).gather(wrapped, 2, offset=5), bytes(target))

    def test_long_axes(self):
        shape = (10**12, 2)
        cut = Window(shape, [0, 1], [10**12, 2])
        self.assertEqual(cut.runs, shape[0])
        with self.assertRaisesRegex(CheckpointError, "max_runs"):
            cut.gather(BytesIO(), 1)
        spans = cut.spans(4, max_runs=cut.runs)
        self.assertEqual([next(spans) for _ in range(3)], [(4, 4), (12, 4), (20, 4)])
        self.assertEqual(list(Window.full(shape).spans(1)), [(0, prod(shape))])

    def test_safetensors(self):
        with TemporaryDirectory() as tmp:
            arrays = {
                "bits": TensorData("BF16", (2, 3, 4), b"\xff\xff"+bytes(range(46))),
                "bytes": TensorData("U8", (48,), bytes(range(48))),
            }
            root = Path(tmp)/"checkpoint"
            save_weights(root, arrays, max_shard_bytes=48)
            with open_weights(root, limits=WeightLimits(max_read=16)) as store:
                self.assertEqual(len(store.shards), 2)
                cut = Window((2, 3, 4), (0, 0, 0), (2, 2, 2))
                expected = b"\xff\xff"+bytes([0, 1, 6, 7, 8, 9, 22, 23, 24, 25, 30, 31, 32, 33])
                self.assertEqual(read_window(store, "bits", cut, max_runs=4), expected)
                with self.assertRaises(CheckpointError):
                    read_window(store, "bits", cut, max_runs=3)
                with self.assertRaises(CheckpointError):
                    read_window(store, "bytes", cut)
                with self.assertRaises(CheckpointError):
                    read_window(store, "bits", Window.full(cut.shape))
                path = root/store.region("bits").shard
                path.rename(root/"old")
                path.write_bytes((root/"old").read_bytes())
                with self.assertRaisesRegex(CheckpointError, "changed"):
                    read_window(store, "bits", cut)
            with self.assertRaisesRegex(CheckpointError, "closed"):
                read_window(store, "bits", cut)

    def test_admission(self):
        for shape, begin, end in [([1], [], []), ([1], [1], [0]), ([1], [-1], [1]),
                                  ([1], [0], [2]), ([True], [0], [1]), ((1,)*65,)*3]:
            with self.assertRaises(CheckpointError):
                Window(shape, begin, end)
        cut = Window((2, 2), (0, 0), (2, 1))
        data = BytesIO(b"abc")
        for kwargs in ({"offset": 2**63-1}, {"offset": False}, {"max_runs": 1}):
            with self.assertRaises(CheckpointError):
                cut.scatter(data, b"dd", 1, **kwargs)
        with self.assertRaises(CheckpointError):
            cut.scatter(data, b"xx", 2)
        with self.assertRaises(CheckpointError):
            cut.gather(data, 2, max_bytes=3)
        with self.assertRaisesRegex(CheckpointError, "short tensor window read"):
            cut.gather(data, 2)
        self.assertEqual(data.getvalue(), b"abc")

    def test_short_write(self):
        class Interrupted(BytesIO):
            def write(self, payload):
                return len(payload)-1

        with self.assertRaisesRegex(CheckpointError, "short tensor window write"):
            Window.full((12,)).scatter(Interrupted(), b"!"*12, 1)


if __name__ == "__main__":
    unittest.main()
