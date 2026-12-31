# SPDX-License-Identifier: Apache-2.0
"""Canonical parameter mappings, mixed precision conversion and checkpoint publication."""

from dataclasses import replace
import io
from pathlib import Path
import tempfile

import numpy as np
import torch

from aigpu_serve.config import ModelConfig
from aigpu_serve.errors import InvalidModel, ResourceLimit
from aigpu_serve.inventory import HEAD, Inventory
from aigpu_serve.parameters import ArrayWeights, SafeWeights, Storage
from aigpu_torch.decoder import Decoder, Options, checkpoint_config, segments
from aigpu_torch.kernels import ResourceError
from decoder_roundtrip import tiny
from kernel_case import KernelCase
from test_decoder import FAMILIES, architecture


def arrays(config):
    generator = np.random.default_rng(489)
    return {spec.name: generator.normal(float(spec.kind == "norm"), .12, spec.shape).astype(np.float32)
            for spec in Inventory(config) if not spec.alias}


class Imports(KernelCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_all_parameter_mappings(self):
        for family in FAMILIES:
            with self.subTest(family=family):
                cfg = architecture(family, tie_word_embeddings=family.startswith("deep"))
                data = arrays(cfg)
                storage = Storage(cache_bytes=0, chunk_bytes=128)
                options = Options(grouped=cfg.latent is None)
                with ArrayWeights(cfg, data, storage=storage) as source:
                    model = Decoder.from_weights(self.session, source, options=options, device=self.device)
                    self.assertGreater(source.stats().reads, len(data))
                result = model.arrays()
                self.assertEqual(data.keys(), result.keys())
                for key, value in data.items():
                    np.testing.assert_array_equal(result[key], value, err_msg=key)
                    self.assertFalse(np.shares_memory(result[key], value))
                self.assertEqual(cfg.tied, HEAD not in result)
                if cfg.latent is None:
                    name = "model.layers.1.self_attn.q_proj.weight"
                    self.assertEqual(len(segments(model, name)), cfg.kv_heads)
                self.assertFalse(model.arrays(gradients=True))

    def test_roundtrip_each_dtype(self):
        for dtype, family in ((torch.float32, "llama"), (torch.float16, "deepseek_v3"),
                              (torch.bfloat16, "qwen2_moe")):
            with self.subTest(dtype=dtype):
                cfg = architecture(family, tie_word_embeddings=True)
                model = Decoder.from_arrays(self.session, cfg, arrays(cfg), dtype=dtype)
                path = self.root / family
                receipt = model.save_pretrained(path, max_shard_bytes=2100, storage=Storage(chunk_bytes=160))
                self.assertGreater(len(receipt.shards), 1)
                receipt.verify()
                with SafeWeights.open(path) as weights:
                    self.assertEqual(weights.config, cfg)
                    weights.audit(scan=True)
                restored = Decoder.open(self.session, path, dtype=dtype, device=self.device)
                before = torch.tensor([[9, 1, 12, 2]])
                self.check_close(model(before), restored(before.to(self.device)), atol=0, rtol=0)
                self.assertIs(restored.lm_head.weight, restored.embed_tokens.weight)
                restored.next_token(before.to(self.device)).loss.backward()
                self.assertEqual(len(restored.arrays(gradients=True)),
                                 len(arrays(cfg)) - int(family == "deepseek_v3"))

    def test_write_fails_cleanly(self):
        model = Decoder(self.session, tiny())
        target = self.root / "target"
        with self.assertRaises(ResourceError):
            model.save_pretrained(target, storage=Storage(payload_limit=16))
        with self.assertRaises(ResourceLimit):
            model.save_pretrained(target, storage=Storage(chunk_bytes=4))
        with self.assertRaises(ValueError):
            model.save_pretrained(target, dtype=torch.int32)
        with torch.no_grad():
            model.lm_head.weight[1, 1] = 1.e7
        with self.assertRaisesRegex(ValueError, "nonfinite"):
            model.save_pretrained(target, dtype=torch.float16)
        self.assertEqual(list(self.root.iterdir()), [])
        receipt = model.save_pretrained(target)
        with self.assertRaises(FileExistsError):
            model.save_pretrained(target)
        receipt.verify()

    def test_narrowing_invalid_and_missing(self):
        cfg = architecture("llama")
        data = arrays(cfg)
        data[HEAD][-1, -1] = 100000.
        with self.assertRaisesRegex(ValueError, "overflows"):
            Decoder.from_arrays(self.session, cfg, data, dtype=torch.float16)
        data.pop(HEAD)
        with self.assertRaises(InvalidModel):
            Decoder.from_arrays(self.session, cfg, data)

    def test_config_reconstruction(self):
        cases = [
            architecture("qwen2_moe", num_hidden_layers=6, mlp_only_layers=[3], max_window_layers=3,
                         sliding_window=4, use_sliding_window=True, eos_token_id=[0, 1]),
            architecture("llama", head_dim=49, partial_rotary_factor=.58,
                         rope_parameters={"rope_type": "linear", "factor": 2.}),
            architecture("llama", rope_parameters={"rope_type": "llama3", "factor": 8.,
                         "low_freq_factor": 1., "high_freq_factor": 4.,
                         "original_max_position_embeddings": 1024}),
            architecture("deepseek_v2", q_lora_rank=None, first_k_dense_replace=0, moe_layer_freq=4),
            architecture("deepseek_v3", num_hidden_layers=8, first_k_dense_replace=2, moe_layer_freq=3),
            architecture("deepseek_v3", first_k_dense_replace=2, n_shared_experts=None),
        ]
        for config in cases:
            record = checkpoint_config(config)
            self.assertNotIn("auto_map", record)
            self.assertEqual(ModelConfig.from_dict(record), config)
        with self.assertRaises(ValueError):
            checkpoint_config(replace(cases[0], windows=(1, 2, 3, 4, 5, 6)))

    def test_learned_positions_preserved_in_state_dict(self):
        model = Decoder(self.session, tiny(), options=Options(train_rotary=True))
        with torch.no_grad():
            model.rotary.log_offset[0] += .2
        with self.assertRaisesRegex(ValueError, "rotary"):
            model.arrays()
        with self.assertRaisesRegex(ValueError, "rotary"):
            model.save_pretrained(self.root / "bad")
        archive = io.BytesIO()
        torch.save(model.state_dict(), archive)
        archive.seek(0)
        clone = Decoder(self.session, model.config, options=model.options)
        clone.load_state_dict(torch.load(archive, weights_only=True), assign=True)
        self.assertIs(clone.lm_head.weight, clone.embed_tokens.weight)
        self.check_close(clone.rotary.log_offset, model.rotary.log_offset)
        clone.to(self.device).half()
        self.assertIs(clone.lm_head.weight, clone.embed_tokens.weight)

    def test_snapshot_isolation_and_ties(self):
        model = Decoder(self.session, tiny())
        with self.assertRaises(ResourceError):
            model.arrays(byte_limit=4)
        name = "model.embed_tokens.weight"
        copy = model.arrays()
        copy[name].fill(42.)
        self.assertFalse((model.embed_tokens.weight == 42.).any())
        state = model.state_dict()
        partial = {HEAD: state[HEAD] + .125}
        model.load_state_dict(partial, strict=False, assign=True)
        self.assertIs(model.embed_tokens.weight, model.lm_head.weight)
        self.check_close(model.embed_tokens.weight, partial[HEAD])
        state[HEAD] = state[HEAD] + 1.
        with self.assertRaisesRegex(ValueError, "disagree"):
            model.load_state_dict(state)
        model.lm_head.weight = torch.nn.Parameter(model.lm_head.weight.detach().clone())
        with self.assertRaisesRegex(ValueError, "tie"):
            model.arrays()
