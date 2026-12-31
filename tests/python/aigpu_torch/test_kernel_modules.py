# SPDX-License-Identifier: Apache-2.0
import io
import math

import torch
import torch.nn.functional as F

from aigpu_torch import nn
from aigpu_torch.kernels import Gate, Rotation, Session
from kernel_case import KernelCase, LIBRARY
from module_train import train


class ProjectionTests(KernelCase):
    def test_adapter_export_under_autocast(self):
        for device in ("cpu", self.device):
            layer = nn.Linear(self.session, 1, 1, bias=False, rank=1, device=device)
            with torch.no_grad():
                layer.weight.fill_(-1.)
                layer.up.fill_(1.)
                layer.down.fill_(1.001)
            expected = layer.export_linear().weight
            self.assertGreater(expected.item(), .0009)
            backend = layer.weight.device.type
            with torch.autocast(backend, dtype=torch.bfloat16):
                effective = layer.effective_weight()
                exported = layer.export_linear()
                self.assertTrue(torch.is_autocast_enabled(backend))
            self.check_close(effective, expected, atol=0, rtol=0)
            self.check_close(exported.weight, expected, atol=0, rtol=0)

    def test_adapter_convergence(self):
        result = train(self.session, self.device, steps=10)
        self.assertLess(result["losses"][-1], .18)
        self.assertEqual(result["run"]["pullbacks"], 20)

    def test_conversion_and_export(self):
        x = torch.randn(3, 5, requires_grad=True)
        base = torch.nn.Linear(5, 6).eval()
        layer = nn.Linear.from_linear(self.session, base, rank=2, freeze_base=True)
        self.assertFalse(layer.training)
        self.assertFalse(layer.weight.requires_grad)
        self.assertFalse(layer.bias.requires_grad)
        self.check_close(layer(x), base(x))
        torch.nn.init.uniform_(layer.up)
        merged = layer.export_linear()
        self.assertFalse(merged.training)
        self.assertTrue(merged.weight.requires_grad)
        self.assertIsNot(merged.weight, layer.weight)
        self.check_close(layer(x), merged(x))
        layer.set_base_trainable()
        layer(x).sum().backward()
        self.assertIsNotNone(layer.weight.grad)
        self.assertIsNotNone(layer.down.grad)
        self.assertIsNone(base.weight.grad)
        layer.reset_adapter()
        self.check_close(layer(x), base(x))
        self.assertIn("rank=2", repr(layer))
        shared = nn.Linear.from_linear(self.session, base, share=True)
        self.assertIs(shared.bias, base.bias)
        self.assertIs(shared.weight, base.weight)
        with self.assertRaises(ValueError):
            nn.Linear.from_linear(self.session, base, share=True, freeze_base=True)
        with self.assertRaises(ValueError):
            nn.Linear(self.session, 4, 4, activation="silu").export_linear()

    def test_rebind_and_state(self):
        layer = torch.nn.Sequential(nn.Linear(self.session, 3, 6), nn.Pointwise(self.session, "tanh"),
                                    nn.Normalization(self.session, 6), nn.Softmax(self.session))
        self.assertEqual(nn.sessions(layer), (self.session,))
        x = torch.randn(2, 3)
        expected = layer(x)
        old_calls = self.session.stats()["completed"]
        with Session(LIBRARY) as fresh:
            self.assertIs(nn.bind(layer, fresh), layer)
            self.check_close(layer(x), expected)
            self.assertEqual(nn.sessions(layer), (fresh,))
            self.assertEqual(fresh.stats()["completed"], 4)
            # The earlier graph still refers to its original session.
            expected[:, 0].sum().backward()
            self.assertGreater(self.session.stats()["completed"], old_calls)
            file = io.BytesIO()
            torch.save(layer.state_dict(), file)
            file.seek(0)
            state = torch.load(file, weights_only=True)
            self.assertEqual(set(state), {"0.bias", "0.weight", "2.bias", "2.weight"})
        with self.assertRaises(RuntimeError):
            layer(x)
        nn.bind(layer, self.session)
        layer.load_state_dict(state)
        self.check_close(layer(x), expected)

    def test_normalization_and_gating(self):
        x = torch.randn(2, 7)
        layer = nn.Normalization(self.session, 7, rms=True, unit_offset=True)
        self.check_close(layer(x), F.rms_norm(x, (7,), eps=layer.epsilon))
        self.assertEqual(layer.weight.detach().norm().item(), 0.)
        bare = nn.Normalization(self.session, 7, affine=False)
        self.check_close(bare(x), F.layer_norm(x, (7,)))
        ffn = nn.GatedMLP(self.session, 7, 12, bias=True, activation="gelu")
        gate, up, down = ffn.gate_proj, ffn.up_proj, ffn.down_proj

        def host(x):
            a = F.gelu(F.linear(x, gate.weight, gate.bias))
            b = F.linear(x, up.weight, up.bias)
            return F.linear(a * b, down.weight, down.bias) + x

        self.check_close(ffn(x, residual=x), host(x))
        self.assertIn("epsilon=", repr(layer))

    def test_class_last_weight_shift(self):
        weights = torch.rand(5)
        x = torch.randn(2, 4, 5, requires_grad=True)
        target = torch.tensor([[1, 2, 0, -100], [2, 4, 3, 3]])
        shift = nn.CrossEntropyLoss(self.session, weights, shift=True)
        self.check_close(shift(x, target),
                         F.cross_entropy(x[:, :-1].reshape(-1, 5), target[:, 1:].flatten(), weights))
        dense = torch.rand_like(x).softmax(-1)
        sample = torch.rand(2, 4)
        answer = shift(x, dense, sample_weights=sample)
        expected = -((x[:, :-1].log_softmax(-1) * dense[:, 1:] * weights).sum(-1) * sample[:, 1:]).mean()
        self.check_close(answer, expected)
        self.assertIn("shift=True", repr(shift))
        with self.assertRaises(ValueError):
            shift(x[:, :1], target[:, :1])

    def test_invalid_construction(self):
        s = self.session
        for create in (lambda: nn.Linear(None, 2, 4), lambda: nn.Linear(s, 3, 4, rank=0, adapter_scale=1.),
                       lambda: nn.Normalization(s, 4, affine=False, unit_offset=True),
                       lambda: nn.Linear(s, 4, 3, dtype=torch.float64),
                       lambda: nn.Normalization(s, 3, groups=4),
                       lambda: nn.CrossEntropyLoss(s, torch.ones(4, requires_grad=True)),
                       lambda: nn.Linear(s, 4, 3)(torch.ones(5))):
            with self.assertRaises((ValueError, TypeError)):
                create()


class TransformerTests(KernelCase):
    def test_cross_attention_projection(self):
        layer = nn.GroupedAttention(self.session, 8, 4, kv_heads=2, context_dim=6, value_dim=3, bias=True)
        x = torch.randn(2, 3, 8)
        c = torch.randn(2, 4, 6)
        z = layer.with_statistics(x, c, residual=x)
        q, k, v = layer.q_proj, layer.k_proj, layer.v_proj
        query = F.linear(x, q.weight, q.bias).reshape(2, 3, 4, 2).transpose(1, 2)
        key = F.linear(c, k.weight, k.bias).reshape(2, 4, 2, 2).transpose(1, 2)
        value = F.linear(c, v.weight, v.bias).reshape(2, 4, 2, 3).transpose(1, 2)
        result = F.scaled_dot_product_attention(query, key, value, enable_gqa=True)
        expected = F.linear(result.transpose(1, 2).reshape(2, 3, -1),
                            layer.o_proj.weight, layer.o_proj.bias)
        score = (query @ key.repeat_interleave(2, 1).transpose(-1, -2)) / math.sqrt(2)
        self.check_close(z.output, expected + x)
        self.check_close(z.logsumexp, score.logsumexp(-1))
        self.check_close(z.entropy, -(score.softmax(-1) * score.log_softmax(-1)).sum(-1))
        self.assertIn("kv_heads=2", repr(layer))

    def test_dropout_replay(self):
        layer = nn.GroupedAttention(self.session, 8, 4, causal=True, window=2, dropout=.25,
                                    rotation=Rotation(), rotary_positions=8).to(self.device)
        x = torch.randn(2, 3, 8, device=self.device, requires_grad=True)
        rng = torch.Generator(device=self.device).manual_seed(932)
        before = rng.get_state()
        keep = layer.sample_keep(2, 3, 3, generator=rng)
        rng.set_state(before)
        a = layer(x, keep=keep)
        b = layer(x, generator=rng)
        self.check_close(a, b)
        a.sum().backward()
        self.assertIsNotNone(x.grad)
        layer.eval()
        self.assertIsNone(layer.sample_keep(2, 3, 3))
        with self.assertRaises(ValueError):
            layer(x, keep=keep)
        self.assertNotIn("rotary", layer.state_dict())

    def test_correction_and_external_logits(self):
        policy = Gate(4, 2, groups=2, selected_groups=1, grouping="corrected_pair", scoring="sigmoid")
        layer = nn.Mixture(self.session, 5, 4, policy, bias=True).to(self.device)
        x = torch.randn(3, 5, device=self.device, requires_grad=True)
        logits = torch.tensor([3., 4., 0., 1.], device=self.device).expand(3, 4)
        result = layer.route(x, logits=logits, residual=x)
        self.assertEqual(result.dispatch.counts.tolist(), [3, 3, 0, 0])
        result.output.sum().backward()
        self.assertIsNone(layer.router.weight.grad)
        layer.update_correction(result.dispatch, .1)
        self.check_close(layer.correction, torch.tensor([-.1, -.1, .1, .1]))
        self.assertIn("experts=4", repr(layer))
        keep = torch.zeros(3, device=self.device, dtype=torch.bool)
        idle = layer.route(x, enabled=keep, residual=x)
        self.check_close(idle.output, x)
        self.assertEqual(idle.dispatch.accepted, 0)
        layer.update_correction(idle.dispatch, 1.)
        self.check_close(layer.correction, torch.tensor([-.1, -.1, .1, .1]))

    def test_decoder_update(self):
        for policy in (None, Gate(3, 2)):
            layer = nn.TransformerBlock(self.session, 8, 4, 6, kv_heads=2, causal=True, policy=policy,
                                        rotary_positions=8, device=self.device)
            scores = nn.CrossEntropyLoss(self.session, shift=True)
            x = torch.randn(2, 3, 8, device=self.device)
            target = torch.tensor([[0, 2, 3], [1, 2, 0]], device=self.device)
            optimizer = torch.optim.AdamW(layer.parameters(), lr=.01)
            result = []
            for _ in range(3):
                optimizer.zero_grad(set_to_none=True)
                loss = scores(layer(x), target)
                result.append(loss.item())
                loss.backward()
                for p in layer.parameters():
                    self.assertTrue(p.grad is not None and p.grad.isfinite().all().item())
                optimizer.step()
            self.assertLess(result[-1], result[0])
