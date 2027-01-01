# SPDX-License-Identifier: Apache-2.0
"""Validate checkpoint dry runs against the actual serialized bytes."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_sdk.checkpoint import ExportTensor, plan_exports, save_weights
from aigpu_sdk.safetensors_io import TensorData
from aigpu_sdk.weights import CheckpointError, WeightLimits


class PlannedShards(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        self.records = [ExportTensor(name, name, "I32", (width,)) for name, width in
                        (("last", 0), ("z", 6), ("c", 4), ("β", 5), ("a", 2))]
        self.meta = {"backend": "α", "note": "line\nend"}

    def test_reads_no_tensor_storage(self):
        item = ExportTensor("huge", "remote", "BF16", (1 << 22, 32768))
        plan = plan_exports([item], max_shard_bytes=1 << 39)
        self.assertEqual(plan.payload, 1 << 38)
        self.assertEqual(plan.index, 0)
        self.assertLess(plan.headers, 4096)
        self.assertEqual(plan.total, plan.headers + (1 << 38))

    def test_identical_partition_index_and_headers(self):
        for bound in (24, 25, 32, 44, 68, 1024):
            with self.subTest(bound=bound):
                data = {t.name: TensorData(t.dtype, t.shape, bytes(t.nbytes)) for t in self.records}
                plan = plan_exports(reversed(self.records), metadata=self.meta, max_shard_bytes=bound)
                folder = self.path / str(bound)
                receipt = save_weights(folder, data, metadata=self.meta, max_shard_bytes=bound)
                self.assertEqual(receipt.shards, plan.shards)
                self.assertEqual(sum(file.stat().st_size for file in folder.iterdir()), plan.total)
                index = folder / "model.safetensors.index.json"
                self.assertEqual(index.stat().st_size if index.exists() else 0, plan.index)
                headers = sum(int.from_bytes((folder / shard.filename).read_bytes()[:8], "little") + 8
                              for shard in plan.shards)
                self.assertEqual(headers, plan.headers)

    def test_count_fragmentation_and_metadata_limits(self):
        items = [ExportTensor(key, key, "U8", (6,)) for key in "cab"]
        # Total size 18 fits 2 * 10 bytes. No two tensors can share a file.
        self.assertEqual(len(plan_exports(items, max_shard_bytes=10).shards), 3)
        for kwargs in ({"max_shards": 2}, {"max_tensors": 2}, {"max_payload": 17},
                       {"max_headers_total": 32}, {"max_header_bytes": 16}, {"max_index_bytes": 32}):
            with self.assertRaises(CheckpointError):
                plan_exports(items, max_shard_bytes=10, limits=WeightLimits(**kwargs))

    def test_record_validation(self):
        valid = self.records[1]
        for changes in ({"name": "__metadata__"}, {"shape": (-1,)}, {"shape": [2]},
                        {"dtype": "F9"}, {"shape": (True,)}, {"source": ""}):
            with self.assertRaises(CheckpointError):
                plan_exports([replace(valid, **changes)])
        for items in ([], [valid, valid], [None]):
            with self.assertRaises(CheckpointError):
                plan_exports(items)
        for kwargs in ({"metadata": {"alpha": 0}}, {"max_shard_bytes": False}, {"max_shard_bytes": 20}):
            with self.assertRaises(CheckpointError):
                plan_exports(self.records, **kwargs)
