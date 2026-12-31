# SPDX-License-Identifier: Apache-2.0
"""Train document-packed decoder instances on the native kernel backend."""

from dataclasses import replace

import numpy as np
import torch
import torch.nn.functional as F

from aigpu_serve.config import ModelConfig
from aigpu_serve.model import Decoder as ServingDecoder
from aigpu_torch.decoder import Decoder, Options, RouterReport, States
from aigpu_torch.kernels import Dispatch, Gate, ResourceError
from aigpu_torch.lm import Pairs, Partition, Preference, continuation_labels
from aigpu_torch.qkv import Documents, Segment
from decoder_roundtrip import tiny, train
from kernel_case import KernelCase


FAMILIES = ("llama", "qwen2", "qwen2_moe", "deepseek", "deepseek_v2", "deepseek_v3")


def architecture(family, **overrides):
    data = tiny(model_type=family, num_hidden_layers=2, num_attention_heads=4, num_key_value_heads=2,
                hidden_size=16, intermediate_size=11, vocab_size=31, tie_word_embeddings=False)
    if family == "qwen2_moe":
        data.update(num_experts=4, num_experts_per_tok=2, decoder_sparse_step=2,
                    shared_expert_intermediate_size=9, moe_intermediate_size=6)
    if family.startswith("deepseek"):
        data.update(n_routed_experts=4, num_experts_per_tok=2, moe_intermediate_size=6,
                    first_k_dense_replace=1, n_group=2, topk_group=1, n_shared_experts=2)
    if family in ("deepseek_v2", "deepseek_v3"):
        data.update(num_key_value_heads=4, kv_lora_rank=4, q_lora_rank=5, v_head_dim=3,
                    qk_rope_head_dim=4, qk_nope_head_dim=2)
    data.update(overrides)
    return ModelConfig.from_dict(data)


class DecoderTraining(KernelCase):
    def setUp(self):
        super().setUp()
        self.tokens = torch.tensor([[5, 3, 7, 0, 2, 8], [2, 2, 1, 4, 2, -115]], dtype=torch.int32)
        self.docs = Documents([[3, 3], [2, 3]])

    def test_full_chain_oracle(self):
        result = train(self.session)
        self.assertEqual(result["gradients"], 18)
        self.assertLess(result["max_gradient_error"], 3.e-5)

    def test_router_extremes(self):
        counts = torch.tensor([1, 1, 0, 0], dtype=torch.uint32)
        dispatch = Dispatch(torch.tensor([[[0, 1]]], dtype=torch.uint32), torch.ones(1, 1, 2), counts)
        for device in ("cpu", self.device):
            enabled = torch.ones(1, 1, dtype=torch.bool, device=device)
            low = torch.full((1, 1, 4), -100., device=device, requires_grad=True)
            report = RouterReport.calculate(1, dispatch, low, enabled, Gate(4, 2, scoring="sigmoid"))
            oracle = low.detach().cpu().double().requires_grad_()
            p = oracle.sigmoid()
            expected = (p / p.sum() * counts.double()).sum() * 2
            expected.backward()
            report.balance.backward()
            self.check_close(report.balance, expected.float())
            self.check_close(low.grad, oracle.grad.float())
            high = torch.full_like(low, 1.e20, requires_grad=True)
            report = RouterReport.calculate(1, dispatch, high, enabled, Gate(4, 2))
            self.assertTrue(torch.isfinite(report.z_loss))
            states = States(high, (report,))
            self.assertEqual(states.auxiliary(Options(balance=.25)).item(), .25)
            states.auxiliary(Options(router_z=1.e-9)).backward()
            self.check_close(high.grad, torch.full_like(low, 5.e10))
            with self.assertRaises(FloatingPointError):
                states.auxiliary(Options(router_z=1.))
            disabled = replace(report, z_loss=high.new_tensor(float("inf")))
            self.assertEqual(States(high, (disabled,)).auxiliary(Options(balance=.25)).item(), .25)

    def test_document_pack_matches_individual_requests(self):
        for family in FAMILIES:
            cfg = architecture(family, use_sliding_window=True, max_window_layers=1, sliding_window=2,
                               attn_logit_softcapping=1.31, final_logit_softcapping=2.5)
            options = Options(grouped=cfg.latent is None, attention_splits=2)
            with self.subTest(family=family):
                model = Decoder(self.session, cfg, options=options)
                actual = model(self.tokens, documents=self.docs)
                self.assertFalse(actual[1, -1].any())
                expected = []
                with ServingDecoder.from_arrays(cfg, model.arrays()) as serving:
                    for tokens in self.docs.split(self.tokens):
                        output = serving.logits(tokens.tolist(), chunk=2)
                        expected.append(torch.from_numpy(output))
                for scores, target in zip(self.docs.split(actual), expected, strict=True):
                    self.check_close(scores, target)
                final = model.logits(self.tokens, self.docs, last=True)
                self.check_close(final, torch.stack([part[-1] for part in expected]))

    def test_recompute_gradients_and_diagnostics(self):
        for family in ("deepseek_v3", "qwen2_moe", "llama"):
            cfg = architecture(family, tie_word_embeddings=True)
            options = Options(train_rotary=True, visibility="blocks", chunk=5,
                              balance=.05 if cfg.mixture else 0., router_z=.01 if cfg.mixture else 0.)
            with self.subTest(family=family):
                reference = Decoder(self.session, cfg, options=options)
                other = Decoder(self.session, cfg, options=replace(options, visibility="dense",
                                                                  checkpoint_layers=True))
                other.load_state_dict(reference.state_dict())
                other.to(self.device)
                self.assertIs(other.embed_tokens.weight, other.lm_head.weight)
                expected = reference.next_token(self.tokens, self.docs, report=True)
                result = other.next_token(self.tokens.to(self.device), self.docs, report=True)
                self.check_close(result.loss, expected.loss)
                self.check_close(result.auxiliary, expected.auxiliary)
                self.assertEqual(len(result.routers), int(cfg.mixture is not None))
                if result.routers:
                    router = result.routers[0]
                    self.assertEqual(router.layer, 1)
                    self.assertEqual(int(router.dispatch.counts.sum()), 22)
                    self.assertGreater(router.balance.item(), 0.)
                    self.assertGreater(router.z_loss.item(), 0.)
                    self.assertGreater(result.auxiliary.item(), 0.)
                expected.loss.backward()
                result.loss.backward()
                for key, param in reference.named_parameters():
                    with self.subTest(parameter=key):
                        self.assertIsNotNone(param.grad)
                        self.check_close(other.get_parameter(key).grad, param.grad)
                self.assertTrue(reference.rotary.log_offset.grad.any())

    def test_weighted_shift_preserves_boundaries(self):
        options = Options(smoothing=.13, z_loss=.01, chunk=3, partition=Partition(max_tokens=4))
        decoder = Decoder(self.session, tiny(), options=options)
        weights = torch.arange(12, dtype=torch.float32).reshape(2, 6) / 12
        result = decoder.next_token(self.tokens, self.docs, sample_weights=weights, logits=True,
                                    prediction=True, log_partition=True)
        logits = decoder(self.tokens, documents=self.docs)
        labels = self.docs.labels(self.tokens)
        shifted = torch.tensor([[1, 2, 0, 4, 5, 0], [7, 0, 9, 10, 0, 0]], dtype=torch.float32) / 12
        rows = F.cross_entropy(logits.transpose(1, 2), labels.long(), reduction="none", label_smoothing=.13)
        z = torch.logsumexp(logits, dim=-1)
        loss = ((rows + .01 * z.square()) * shifted).sum() / shifted.sum()
        self.assertEqual(result.language.summary.loss.active, 7)
        self.check_close(result.loss, loss)
        self.check_close(result.language.logits, logits)
        self.check_close(result.language.log_partition, z)
        self.check_close(result.language.predictions.long(), logits.argmax(-1))
        self.check_close(decoder(self.tokens, labels, documents=self.docs),
                         decoder.next_token(self.tokens, self.docs).loss)

    def test_depth_intervals_with_rotary_origins(self):
        decoder = Decoder(self.session, architecture("deepseek_v2", q_lora_rank=None))
        docs = Documents([[Segment(3, 2), Segment(3, 7)], [Segment(5, 4)]])
        batch = decoder.prepare(self.tokens, docs)
        initial = decoder.embed(self.tokens, batch)
        mid, routes = decoder.run_layers(initial, batch, stop=1, report=True)
        self.assertEqual(routes, ())
        last, routes = decoder.run_layers(mid, batch, start=1, report=True)
        self.assertEqual(len(routes), 1)
        self.check_close(decoder.norm(last), decoder.encode(self.tokens, docs).normalized)
        with self.assertRaises(ValueError):
            decoder.run_layers(mid, batch, start=1, stop=0)
        with self.assertRaises(ValueError):
            decoder.run_layers(mid[:, :-1], batch)

    def test_response_scores_and_preference(self):
        cfg = architecture("qwen2")
        model = Decoder(self.session, cfg, options=Options(z_loss=.1, smoothing=.05))
        labels = continuation_labels(self.tokens, self.docs, [1, 2, 1, 1])
        scores = model.score(self.tokens, labels, self.docs, require_tokens=True)
        self.assertEqual(scores.count.tolist(), [2, 1, 1, 2])
        actual = Preference(reference_free=True)(scores, Pairs.interleaved(2))
        logits = model(self.tokens, documents=self.docs)
        rows = F.cross_entropy(logits.transpose(1, 2), labels.long(), reduction="none")
        self.check_close(scores.tokens, -rows)
        actual.backward()
        self.assertTrue(model.layers[0].self_attn.qkv.matrix.weight.grad.any())

    def test_inactive_docs_are_neutral(self):
        decoder = Decoder(self.session, architecture("deepseek_v3"), options=Options(balance=.1))
        docs = Documents([[], []], time=6)
        result = decoder.next_token(self.tokens, docs)
        self.assertEqual(result.loss.item(), 0.)
        self.assertEqual(result.language.summary.loss.active, 0)
        self.assertEqual(result.auxiliary.item(), 0.)
        with self.assertRaises(ValueError):
            decoder.logits(self.tokens, docs, last=True)

    def test_gradient_reaches_only_own_documents(self):
        decoder = Decoder(self.session, tiny(tie_word_embeddings=False))
        labels = torch.full_like(self.tokens, -100)
        labels[0, 1] = 1
        decoder(self.tokens, labels, documents=self.docs).backward()
        table = decoder.embed_tokens.weight.grad
        touched = table.ne(0).any(1).nonzero().flatten().tolist()
        self.assertEqual(touched, [3, 5])

    def test_resource_guards(self):
        with self.assertRaises(ResourceError):
            Decoder(self.session, tiny(), options=Options(parameter_bytes=127))
        decoder = Decoder(self.session, tiny(), options=Options(score_bytes=52, max_tokens=6))
        with self.assertRaises(ResourceError):
            decoder.prepare(self.tokens, self.docs)
        with self.assertRaises(ResourceError):
            decoder(self.tokens[:1])
        self.assertEqual(tuple(decoder.logits(self.tokens[:1], last=True).shape), (1, 13))
        self.assertTrue(torch.isfinite(decoder.next_token(self.tokens[:1]).loss))
        with self.assertRaises(ResourceError):
            decoder.next_token(self.tokens[:1], logits=True)

    def test_invalid_inputs(self):
        model = Decoder(self.session, tiny())
        for args in (dict(grouped=1), dict(chunk=-1), dict(visibility="raw"), dict(max_tokens=False),
                     dict(balance=np.nan), dict(attention_splits=0.5), dict(ignore_index=1), dict(router_z=.01)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                Decoder(self.session, tiny(), options=Options(**args))
        with self.assertRaises(ValueError):
            Decoder(self.session, architecture("deepseek_v2"), options=Options(grouped=True))
        with self.assertRaises(ValueError):
            model.next_token(self.tokens.float())
        with self.assertRaises(ValueError):
            model.next_token(self.tokens, self.docs, sample_weights=torch.ones(12))
        with self.assertRaises(ValueError):
            model(self.tokens, documents=self.docs, sample_weights=torch.ones_like(self.tokens))
        with self.assertRaises(ValueError):
            model.prepare(self.tokens, Documents([[6]]))
        with self.assertRaises(ValueError):
            model.classify(self.tokens, self.tokens.float(), self.docs)
