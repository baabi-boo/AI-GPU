# SPDX-License-Identifier: Apache-2.0
"""Noncontiguous safetensors reads under a per-buffer transfer limit."""

from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_sdk import weights as sdk
from aigpu_sdk.safetensors_io import DTYPE_SIZES, pack_bf16, write_safetensors
from aigpu_sdk.weights import CheckpointError, WeightLimits, open_weights


class Rectangles(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "model.safetensors"
        values = np.arange(-12, 12)
        samples = {
            "F32": values.astype("<f4").tobytes(),
            "F16": values.astype("<f2").tobytes(),
            "BF16": pack_bf16(values.tolist()),
            "F8_E4M3": bytes([0xff, 0xfe, 0x80, 0x81, *range(20)]),
            "I8": values.astype("i1").tobytes(),
            "U8": values.astype("u1").tobytes(),
            "BOOL": (values % 2).astype("?").tobytes(),
            "I32": values.astype("<i4").tobytes(),
        }
        self.assertEqual(samples.keys(), DTYPE_SIZES.keys())
        self.data = {name: (name, (4, 6), payload) for name, payload in samples.items()}
        self.data.update(empty=("I32", (0, 3), b""), narrow=("F16", (9, 0), b""),
                         number=("U8", (), b"\x00"), vector=("I8", (3,), b"ABC"))
        write_safetensors(self.path, self.data)

    def test_all_formats_exact_spans_and_values(self):
        with open_weights(self.path) as store:
            for name, size in DTYPE_SIZES.items():
                whole = store.array(name)
                raw = self.data[name][2]
                for start in range(5):
                    for stop in range(start, 5):
                        for lo, hi in ((0, 6), (1, 6), (0, 1), (2, 4), (3, 3), (6, 6)):
                            rows = (start, stop)
                            cols = (lo, hi)
                            rectangle = store.matrix_region(name, rows=rows, columns=cols)
                            self.assertEqual(rectangle.shape, (stop - start, hi - lo))
                            self.assertEqual(rectangle.stride, 6 * size)
                            self.assertLessEqual(rectangle.offset, store.region(name).offset + len(raw))
                            spans = list(rectangle.spans())
                            self.assertEqual(sum(n for offset, n in spans), rectangle.nbytes)
                            if rectangle.contiguous:
                                self.assertLessEqual(len(spans), 1)
                            else:
                                self.assertEqual(len(spans), stop - start)
                            payload = b"".join(raw[(i*6+lo)*size:(i*6+hi)*size] for i in range(start, stop))
                            self.assertEqual(store.matrix_raw(name, rows=rows, columns=cols), payload)
                            result = store.matrix_array(name, rows=rows, columns=cols)
                            self.assertEqual(result.nbytes, rectangle.array_bytes)
                            self.assertTrue(result.flags.c_contiguous and result.flags.writeable)
                            np.testing.assert_array_equal(result, whole[start:stop, lo:hi])
                            result[...] = 0
                np.testing.assert_array_equal(store.matrix_array(name), whole)

    def test_encoded_and_decoded_limits(self):
        with open_weights(self.path, limits=WeightLimits(max_read=12)) as store:
            with self.assertRaises(CheckpointError):
                store.raw("I32", rows=(0, 1))
            record = store.matrix_region("I32", rows=(1, 4), columns=(2, 3))
            self.assertEqual(record.nbytes, 12)
            self.assertEqual(list(record.spans()), [(record.offset + 24*i, 4) for i in range(3)])
            result = store.matrix_array("I32", rows=(1, 4), columns=(2, 3))
            self.assertEqual(result.tolist(), [[-4], [2], [8]])
            self.assertEqual(len(store.matrix_raw("BF16", columns=(1, 2))), 8)
            self.assertEqual(len(store.matrix_raw("F8_E4M3", columns=(1, 4))), 12)
            with patch.object(sdk, "_readable", side_effect=AssertionError("read before limit")):
                with self.assertRaises(CheckpointError):
                    store.matrix_array("BF16", columns=(1, 2))
                with self.assertRaises(CheckpointError):
                    store.matrix_array("F8_E4M3", columns=(1, 4))
                with self.assertRaises(CheckpointError):
                    store.matrix_raw("I32", columns=(1, 2))

    def test_ranges_and_empty_axes(self):
        with open_weights(self.path) as store:
            for name in ("empty", "narrow"):
                self.assertEqual(store.matrix_array(name).shape, self.data[name][1])
                self.assertEqual(store.matrix_raw(name), b"")
                self.assertEqual(list(store.matrix_region(name).spans()), [])
            for name in ("number", "vector"):
                with self.assertRaises(CheckpointError):
                    store.matrix_region(name)
            for invalid in ((-1, 0), (0, 7), (3, 2), (True, 1), (1, 1.), [1, 2], (2,), 2):
                with self.assertRaises(CheckpointError):
                    store.matrix_raw("I32", columns=invalid)
                with self.assertRaises(CheckpointError):
                    store.matrix_raw("I32", rows=invalid)
        with self.assertRaises(CheckpointError):
            store.matrix_array("empty")

    def test_shard_ownership_and_replacements(self):
        mapping = {}
        for i, name in enumerate(("I32", "F16")):
            shard = f"part-{i}.safetensors"
            write_safetensors(self.root / shard, {name: self.data[name]})
            mapping[name] = shard
        index = self.root / "model.safetensors.index.json"
        index.write_text(json.dumps({"weight_map": mapping}))
        with open_weights(index) as store:
            self.assertEqual(store.matrix_region("I32").shard, mapping["I32"])
            first = self.root / mapping["I32"]
            moved = self.root / "moved"
            first.rename(moved)
            first.write_bytes(moved.read_bytes())
            with self.assertRaises(CheckpointError):
                store.matrix_array("I32", columns=(1, 3))
            with self.assertRaises(CheckpointError):
                store.matrix_array("I32", columns=(1, 1))
            np.testing.assert_array_equal(store.matrix_array("F16", columns=(0, 2)), store.array("F16")[:, :2])

    def test_mutation_during_strided_read(self):
        with open_weights(self.path) as store:
            original = sdk.MatrixRegion.spans

            def changed(region):
                for i, span in enumerate(original(region)):
                    yield span
                    if i == 0:
                        with self.path.open("ab") as target:
                            target.write(b"x")

            with patch.object(sdk.MatrixRegion, "spans", changed), self.assertRaisesRegex(
                    CheckpointError, "changed during read"):
                store.matrix_raw("I32", columns=(1, 2))

    def test_short_read(self):
        with open_weights(self.path) as store:
            @contextmanager
            def short(*args):
                with self.path.open("rb") as stream:
                    with patch.object(stream, "readinto", return_value=1):
                        yield stream, None

            with patch.object(sdk, "_readable", short), self.assertRaisesRegex(CheckpointError, "short matrix"):
                store.matrix_raw("I32", columns=(1, 2))

    def test_checks_only_selected_bool_payload(self):
        with open_weights(self.path) as store:
            offset = store.region("BOOL").offset
        with self.path.open("r+b") as target:
            target.seek(offset + 5)
            target.write(b"\x02")
        with open_weights(self.path) as store:
            self.assertEqual(store.matrix_array("BOOL", columns=(1, 3)).shape, (4, 2))
            with self.assertRaisesRegex(CheckpointError, "BOOL"):
                store.matrix_array("BOOL", columns=(4, 6))


if __name__ == "__main__":
    unittest.main()
