# SPDX-License-Identifier: Apache-2.0
"""Storage and ABI preflight with no native library or device dependency."""

import itertools
import json
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_serve import (ArrayWeights, Closed, InvalidModel, InvalidRequest, ModelConfig, ModelOptions,
                         ResourceLimit, StateError, Storage)
from aigpu_serve.deployment import Deployment, LocalCheckpoint, NativeDevice, TextOptions
from aigpu_serve.moe import ExpertOptions, ExpertStore, Gate, Network, Operation
from aigpu_serve.moe.abi import Packet, Shape, Sizes
from aigpu_serve.moe.backend import _verify
from aigpu_serve.moe.shape import MAX_INDEX, scalar
from aigpu_serve.parallel import ParallelOptions
from model_fixture import arrays, base, export


class Shapes(unittest.TestCase):
    def test_required_options(self):
        for key in ("alignment", "cache_bytes"):
            with self.subTest(key=key), self.assertRaises(InvalidRequest):
                ExpertOptions(**{key: None})

    def test_rejections(self):
        invalid = ({"top": 0}, {"groups": 0}, {"groups": True}, {"alignment": 0},
                   {"selected_groups": 2}, {"capacity": -1}, {"scale": 0.}, {"scale": 1.e-90},
                   {"scale": np.inf}, {"scoring": "soft"}, {"priority": "uniform"},
                   {"normalize": "gate"}, {"grouping": "corrected_pair"},
                   {"groups": 4, "selected_groups": 4, "grouping": "corrected_pair", "scoring": "sigmoid"},
                   {"groups": 3}, {"groups": 2, "top": 3}, {"experts": MAX_INDEX + 1})
        for entry in invalid:
            with self.subTest(**entry), self.assertRaises(InvalidRequest):
                Gate(**{"top": 2, "experts": 4, **entry})
        for kw in (dict(clip=-1), dict(activation="erf"), dict(biases=1)):
            with self.assertRaises(InvalidRequest):
                Network(Gate(2, 1), 1, 1, 1, **kw)
        with self.assertRaises(ResourceLimit):
            Network(Gate(4, 1), 2, 1 << 30, 2)
        for gate, tokens in ((Gate(2, 2), 1 << 31), (Gate(3, 2, alignment=MAX_INDEX), 1)):
            with self.assertRaises(ResourceLimit):
                Operation(Network(gate, 2, 3, 2), tokens)
        with self.assertRaises(ResourceLimit):
            Operation(Network(Gate(1, 1), MAX_INDEX, MAX_INDEX, 1), 1)
        with self.assertRaises(InvalidModel):
            Network.for_model(ModelConfig.from_dict(base()), 0)

    def test_rows(self):
        # Exhaust the distributions of small dispatches. Alignment is
        # charged separately to each expert after local capacity drops.
        for t, k, cap, unit in itertools.product(range(1, 5), range(1, 4), range(4), (1, 2, 3, 5)):
            g = Gate(3, k, capacity=cap, alignment=unit)
            possible = list(itertools.combinations(range(3), k))
            rows = 0
            for options in itertools.product(possible, repeat=t):
                counts = [min(g.allowed(t), sum(e in picks for picks in options)) for e in range(3)]
                rows = max(rows, sum((c + unit - 1) // unit for c in counts) * unit)
            self.assertGreaterEqual(g.rows(t), rows)
            self.assertEqual(g.uniform_capacity(t, 2, 3), min(t, (t*k*2 + 8)//9))
        g = Gate(4, 2)
        self.assertEqual(g.uniform_capacity(6, 1, 2, minimum=3), 3)

    def test_shapes_and_pointers(self):
        for bias, skip, mask in itertools.product((True, False), repeat=3):
            g = Gate(6, 3, 3, 2, "sigmoid", "corrected_pair", "selected", "probability", 0, 2, 1.25)
            net = Network(g, 7, 10, 4, "gelu_tanh", .5, bias)
            op = Operation(net, 3, skip, mask)
            raw = Shape.build(op)
            self.assertEqual(raw.flags, int(bias) + 2*skip + 4*mask)
            self.assertEqual((raw.scoring, raw.grouping, raw.priority, raw.activation), (1, 1, 1, 2))
            self.assertEqual((raw.scale, raw.clip, raw.tokens, raw.hidden_width), (1.25, .5, 3, 10))
            values = {k: np.zeros(shape, dtype=scalar(k))[::-1] for k, shape in op.inputs().items()}
            packet = Packet(op, values)
            total = 0
            for k, ptr in packet.arrays._fields_:
                cell = getattr(packet.arrays, k)
                self.assertIs(type(cell), ptr)
                data = packet.sources.get(k, packet.results.get(k))
                if data is None:
                    self.assertFalse(cell)
                else:
                    self.assertTrue(data.flags.c_contiguous and data.flags.aligned and cell)
                    total += data.nbytes
            self.assertEqual(total, op.host_bytes)
            self.assertEqual(net.weight_bytes, sum(values[k].nbytes for k in net.parameter_shapes()))
            json.dumps(op.as_record())

    def test_buffer_validation_precedes_copy(self):
        op = Operation(Network(Gate(6, 3), 7, 5, 9), 4)
        data = {k: np.ones(v, "f")[::-1] for k, v in op.inputs().items()}
        data["logits"] = data["logits"].astype("d")
        with patch.object(np, "require", side_effect=AssertionError("premature conversion")):
            with self.assertRaises(InvalidRequest):
                Packet(op, data)
        size = Sizes()
        for key, shape in op.inputs().items():
            setattr(size, key + "_elements", prod(shape))
        size.assignments = op.assignments
        size.packed_rows = op.rows
        size.output_elements = prod(op.outputs()["y"])
        size.workspace_bytes = size.routing_bytes = size.arena_bytes = 16
        size.device_bytes = 48
        size.validate(op)
        for key, _ in size._fields_:
            old = getattr(size, key)
            setattr(size, key, old+1)
            with self.assertRaises(StateError):
                size.validate(op)
            setattr(size, key, old)

    def test_bad_receipts(self):
        op = Operation(Network(Gate(4, 2), 2, 9, 2), 3, mask=True)
        enabled = np.array([1, 0, 1], "B")
        outputs = dict(indices=np.array([[0, 1], [MAX_INDEX]*2, [0, 2]], "I"),
                       weights=np.array([[.25, .75], [0, 0], [0, 1]], "f"),
                       counts=np.array([2, 1, 1, 0], "I"), y=np.ones((3, 2), "f"))
        load = _verify(op, outputs, enabled)
        self.assertEqual((load.requests, load.drop_fraction), (4, 0.))
        for name, pos, value in (("indices", (1, 0), 1), ("indices", (0, 1), 0),
                                 ("indices", (2, 1), 4), ("counts", 3, 1),
                                 ("weights", (1, 1), 1), ("weights", (0, 1), np.nan)):
            trial = {k: a.copy() for k, a in outputs.items()}
            trial[name][pos] = value
            with self.assertRaises(StateError):
                _verify(op, trial, enabled)


class Pack(unittest.TestCase):
    def setUp(self):
        self.cfg = ModelConfig.from_dict(base("deepseek_v3", num_hidden_layers=4, mlp_bias=True))
        self.values = arrays(self.cfg)
        self.storage = Storage(chunk_bytes=128, cache_bytes=128)
        self.source = ArrayWeights(self.cfg, self.values, storage=self.storage)
        self.addCleanup(self.source.close)
        self.size = Network.for_model(self.cfg, 1).weight_bytes

    def test_weight_eviction(self):
        opts = ExpertOptions(cache_bytes=2*self.size)
        stack = ExpertStore(self.source, opts, staging_limit=self.size)
        one = stack.get(1)
        self.assertEqual(stack.audit().expanded_bytes, self.size)
        self.assertGreater(stack.stats().reads, 25)
        for name in ("gate", "up", "down"):
            key = f"model.layers.1.mlp.experts.2.{name}_proj"
            np.testing.assert_array_equal(one[name][2], self.values[key + ".weight"])
            np.testing.assert_array_equal(one[name + "_bias"][2], self.values[key + ".bias"])
        self.assertFalse(one["gate"].flags.writeable)
        stack.get(2)
        self.assertIs(stack.get(1), one)
        stack.get(3)
        self.assertEqual(stack.stats().retained_layers, (1, 3))
        self.assertEqual(stack.stats().evictions, 1)
        self.assertEqual(stack.get(1)["up"].shape, (4, 8, 12))
        stack.clear()
        self.assertEqual(stack.audit().resident_bytes, 0)
        self.assertIsNot(stack.get(1), one)
        self.source.close()
        with self.assertRaises(Closed):
            stack.get(1)

    def test_budgets_and_errors(self):
        opts = ExpertOptions(cache_bytes=0, alignment=3)
        stack = ExpertStore(self.source, opts, staging_limit=self.size-1)
        with self.assertRaises(ResourceLimit):
            stack.get(1)
        self.assertEqual(self.source.stats().reads, 0)
        stack = ExpertStore(self.source, opts, staging_limit=self.size)
        with self.assertRaises(InvalidModel):
            stack.get(0)
        with patch.object(self.source, "tiles", return_value=iter(())):
            with self.assertRaises(StateError):
                stack.get(1)
        self.assertEqual(stack.audit().builds, 0)
        self.assertIsNot(stack.get(1), stack.get(1))
        self.assertEqual(stack.audit().retained_layers, ())
        with self.assertRaises(ResourceLimit):
            opts.chunk(self.cfg, ModelOptions(score_limit=3), self.storage)

    def test_service_planning_is_offline(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "test"
            export(path, base("qwen2_moe", vocab_size=260), max_shard_bytes=12800)
            file = path / "config.json"
            opts = ExpertOptions(cache_bytes=0)
            with self.assertRaises(InvalidRequest):
                LocalCheckpoint(path, experts=opts)
            device = NativeDevice(file, file)
            source = LocalCheckpoint(path, device=device, experts=opts)
            with self.assertRaises(InvalidRequest):
                Deployment(source, parallel=ParallelOptions())
            with self.assertRaises(InvalidRequest):
                LocalCheckpoint(path, device=device, experts=ExpertOptions(library=file))
            with self.assertRaises(InvalidRequest):
                ExpertOptions(workers=3)
            with self.assertRaises(InvalidModel):
                ExpertOptions(library=object())
            service = Deployment(source, text=TextOptions(byte_offset=3))
            with patch.object(NativeDevice, "open", side_effect=AssertionError("must stay offline")):
                plan = service.describe()
            self.assertEqual(plan["backend"], "native-attention+native-experts")
            self.assertEqual(plan["experts"]["resident_layers"], 0)
            self.assertFalse(plan["experts"]["workspace_validated"])
            json.dumps(plan)


if __name__ == "__main__":
    unittest.main()
