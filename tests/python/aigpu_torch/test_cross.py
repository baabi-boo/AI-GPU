# SPDX-License-Identifier: Apache-2.0
"""Native encoder-decoder attention, partitioning and parameter import."""

from __future__ import annotations

from dataclasses import replace

import torch
from torch import nn

from aigpu_torch.cross import Attention, CrossAttention, Partition, Visibility
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.nn import bind

from cross_roundtrip import operands, reference, run
from kernel_case import KernelCase


class Native(KernelCase):
    def test_training_pair(self):
        self.assertEqual(len(run(self.session)["gradients"]), 16)

    def test_all_ports(self):
        for shared in (True, False):
            for recompute in (False, True):
                with self.subTest(shared=shared, recompute=recompute):
                    data = operands(shared=shared)
                    spec = Attention(shared=shared, normalize_input=True, normalize_memory=True,
                                     recompute=recompute, left=2, right=1, offset=-1,
                                     multiplier=1.5, cap=.5)
                    self.compare(data, lambda **x: reference(spec, **x),
                                 lambda **x: spec(self.session, **x))

    def test_minimal_and_selective(self):
        spec = Attention(shared=True)
        data = operands()
        for key in list(data)[6:]:
            del data[key]
        self.compare(data, lambda **x: reference(spec, **x), lambda **x: spec(self.session, **x))

    def test_each_gradient_in_isolation(self):
        spec = Attention(shared=True, normalize_input=True, normalize_memory=True, multiplier=2.)
        data = operands()
        for key, value in data.items():
            if not value.requires_grad:
                continue
            with self.subTest(port=key):
                trial = {name: tensor.detach().requires_grad_(name == key) for name, tensor in data.items()}
                footprint = spec.estimate(self.session, **trial)
                self.compare(trial, lambda **x: reference(spec, **x),
                             lambda **x: spec(self.session, **x))
                self.assertEqual(self.session.calls()[-1].footprint, footprint)

    def test_empty_rows(self):
        data = operands()
        data["keys"].zero_()
        data["queries"].fill_(True)
        data["queries"][0, 0] = False
        spec = Attention(shared=True, normalize_input=True, normalize_memory=True)
        result = spec(self.session, **data)
        empty = data["bo"] * data["layer_scale"] + data["residual"]
        self.check_close(result, empty * data["queries"].unsqueeze(-1))
        result.sum().backward()
        self.assertEqual(data["memory"].grad.abs().max().item(), 0.)
        self.assertEqual(data["input"].grad.abs().max().item(), 0.)
        self.assertEqual(data["residual"].grad[0, 0].abs().sum().item(), 0.)

    def test_recompute_saves_workspace(self):
        spec = Attention(shared=True, normalize_input=True, normalize_memory=True)
        data = operands()
        cached = spec.estimate(self.session, **data)
        fresh = replace(spec, recompute=True)
        small = fresh.estimate(self.session, **data)
        self.assertLess(small.staging, cached.staging)
        self.check_close(fresh(self.session, **data), spec(self.session, **data), atol=0, rtol=0)

    def test_mask_and_scale_validation(self):
        spec = Attention(shared=True, normalize_input=True, normalize_memory=True)
        data = operands()
        with self.assertRaisesRegex(ValueError, "uint8"):
            spec(self.session, **(data | {"queries": data["queries"].float()}))
        with self.assertRaisesRegex(ValueError, "zero or one"):
            spec(self.session, **(data | {"queries": data["queries"].byte().fill_(2)}))
        with self.assertRaises(KernelError):
            spec(self.session, **(data | {"head_scale": -data["head_scale"]}))
        self.assertTrue(spec(self.session, **data).isfinite().all())

    def test_invalid_configuration(self):
        for bad in (dict(scale=0), dict(epsilon=1.e-5), dict(offset=1 << 31), dict(right=-1),
                    dict(left=(1 << 32) - 1), dict(normalize_memory=1), dict(multiplier=.5),
                    dict(cap=float("nan")), dict(cap=-.1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Attention(**bad)
        data = operands()
        with self.assertRaisesRegex(ValueError, "memory batch"):
            Attention()(self.session, **data)
        with self.assertRaisesRegex(ValueError, "requires input normalization"):
            Attention(shared=True)(self.session, **data)
        with self.assertRaisesRegex(ValueError, "key projection"):
            Attention(shared=True)(self.session, **(data | {"wk": data["wk"][:, :-1]}))

    def test_mutation_detected_before_pullback(self):
        spec = Attention(shared=True, normalize_input=True, normalize_memory=True)
        data = operands()
        output = spec(self.session, **data)
        data["visible"].fill_(True)
        with self.assertRaisesRegex(RuntimeError, "modified"):
            output.sum().backward()
        self.assertEqual(self.session.stats()["attempted"], 1)


class Partitioning(KernelCase):
    def test_windowed_batches(self):
        for shared in (False, True):
            for offset in (-8, -1, 1, 9):
                with self.subTest(shared=shared, offset=offset):
                    data = operands(shared=shared, batch=3, length=5, extent=7)
                    spec = Attention(shared=shared, normalize_input=True, normalize_memory=True,
                                     left=1, right=0, offset=offset, cap=1.5, multiplier=1.2)
                    planner = Partition(max_batch=2, max_queries=2)
                    plan = planner.estimate(self.session, spec, **data)
                    self.assertEqual((plan.calls, plan.key_limit), (6, 3))
                    for region in plan.regions():
                        self.assertEqual(region.offset + region.memory[0], offset + region.query[0])
                        self.assertLessEqual(region.memory[1] - region.memory[0], 3)
                    self.compare(data, lambda **x: reference(spec, **x),
                                 lambda **x: planner(self.session, spec, **x))
                    for call in self.session.calls()[-plan.calls * 2:]:
                        self.assertLessEqual(call.footprint.staging, plan.peak_staging)

    def test_unbounded_and_one_sided(self):
        data = operands()
        planner = Partition(max_queries=1)
        for left, right in ((None, 0), (1, None), (None, None)):
            op = Attention(shared=True, normalize_memory=True, normalize_input=True, left=left, right=right)
            op = op.aligned(4, 5)
            with self.subTest(left=left, right=right):
                self.compare(data, lambda **x: reference(op, **x),
                             lambda **x: planner(self.session, op, **x))

    def test_search_under_budget(self):
        data = operands(batch=3, length=7)
        op = Attention(shared=True, normalize_input=True, normalize_memory=True)
        small = Partition(max_batch=1, max_queries=2, allow_recompute=False).estimate(
            self.session, op, **data)
        with Session(self.session.library, budget=Budget(staging_bytes=small.peak_staging)) as session:
            with self.assertRaises(ResourceError):
                op.estimate(session, **data)
            plan = Partition().estimate(session, op, **data)
            self.assertGreater(plan.calls, 1)
            self.assertLessEqual(plan.peak_staging, small.peak_staging)
            self.compare(data, lambda **x: reference(op, **x), lambda **x: Partition()(session, op, **x))
            self.assertEqual(session.stats()["completed"], plan.calls * 2)

    def test_call_limit_and_offset_rebase(self):
        data = operands()
        spec = Attention(shared=True, normalize_input=True, normalize_memory=True)
        with self.assertRaises(ResourceError):
            Partition(max_batch=1, max_calls=1)(self.session, spec, **data)
        with self.assertRaisesRegex(ValueError, "offset"):
            overflow = replace(spec, offset=(1 << 31) - 1)
            Partition(max_queries=1)(self.session, overflow, **data)
        self.assertEqual(self.session.stats()["attempted"], 0)

    def test_select_recompute(self):
        data = operands()
        op = Attention(shared=True, normalize_input=True, normalize_memory=True)
        recomputed = Partition().estimate(self.session, replace(op, recompute=True), **data)
        with Session(self.session.library, budget=Budget(staging_bytes=recomputed.peak_staging)) as other:
            chosen = Partition().estimate(other, op, **data)
            self.assertTrue(chosen.spec.recompute)
            self.assertEqual(chosen.calls, 1)

    def test_reduced_precision_shared_gradient(self):
        data = operands()
        for name, value in data.items():
            if value.requires_grad:
                data[name] = value.detach().half().requires_grad_()
        spec = Attention(shared=True, normalize_input=True, normalize_memory=True)
        dy = torch.randn_like(data["residual"])
        params = tuple(value for value in data.values() if value.requires_grad)
        a = spec(self.session, **data)
        ga = torch.autograd.grad(a, params, dy)
        b = Partition(max_queries=2)(self.session, spec, **data)
        gb = torch.autograd.grad(b, params, dy)
        torch.testing.assert_close((a, ga), (b, gb), atol=.0005, rtol=.001)


class Masks(KernelCase):
    def test_lengths_and_padding(self):
        v = Visibility.lengths(torch.tensor([0, 3]), torch.tensor([2, 1]), query_capacity=4,
                               key_capacity=3, query_left=True)
        self.assertEqual(v.queries.tolist(), [[False] * 4, [False, True, True, True]])
        self.assertEqual(v.keys.tolist(), [[True, True, False], [True, False, False]])

    def test_segment_intersection(self):
        q = torch.tensor([[2, 3, -1]])
        k = torch.tensor([[2, 2, -1, 3]])
        v = Visibility.segments(q, k)
        restriction = Visibility.blocked(batch=1, query_count=3, key_count=4,
                                         attn_mask=torch.eye(3, 4).bool())
        both = v.intersect(restriction)
        self.assertEqual(both.visible.tolist(), [[[False, True, False, False],
                                                  [False, False, False, True], [False] * 4]])
        self.assertEqual(both.keys.tolist(), [[True, True, False, True]])
        device = both.to(self.device)
        self.assertEqual(str(device.queries.device), self.device)
        self.check_close(device.visible, both.visible)
        with self.assertRaisesRegex(ValueError, "exceeds"):
            Visibility.segments(q, k, max_pairs=11)

    def test_bad_mask_metadata(self):
        with self.assertRaises(ValueError):
            Visibility.lengths(torch.tensor([2]), torch.tensor([5]), query_capacity=3, key_capacity=4)
        with self.assertRaises(ValueError):
            Visibility.blocked(batch=1, query_count=3, key_count=4, attn_mask=torch.zeros(3, 4))
        with self.assertRaises(ValueError):
            Visibility(queries=torch.ones(1, 3, dtype=torch.bool), visible=torch.ones(1, 2, 5, dtype=torch.bool))


class Layers(KernelCase):
    def test_mha_projection_copy(self):
        for width, bias in ((8, True), (5, True), (8, False)):
            with self.subTest(width=width, bias=bias):
                original = nn.MultiheadAttention(8, 2, bias=bias, batch_first=True, kdim=width, vdim=width)
                rng = torch.get_rng_state()
                layer = CrossAttention.from_multihead(self.session, original)
                self.assertTrue(torch.equal(rng, torch.get_rng_state()))
                self.assertTrue(all(p.requires_grad for p in layer.parameters()))
                x = torch.randn(2, 3, 8, requires_grad=True)
                m = torch.randn(2, 4, width, requires_grad=True)
                ignored = torch.tensor([[False, False, False, True], [False] * 4])
                excluded = torch.ones(3, 4, dtype=torch.bool).triu(2)
                visible = Visibility.blocked(batch=2, query_count=3, key_count=4,
                                              key_padding_mask=ignored, attn_mask=excluded)
                expect = original(x, m, m, key_padding_mask=ignored, attn_mask=excluded, need_weights=False)[0]
                actual = layer(x, m, visibility=visible)
                grad = torch.randn_like(expect)
                self.check_close(actual, expect)
                self.check_close(torch.autograd.grad(actual, x, grad, retain_graph=True)[0],
                                 torch.autograd.grad(expect, x, grad, retain_graph=True)[0])
                actual.backward(grad)
                expect.backward(grad)
                self.check_close(layer.out_proj.weight.grad, original.out_proj.weight.grad)
                if width == 8:
                    self.check_close(torch.cat([p.weight.grad for p in (layer.q_proj, layer.k_proj, layer.v_proj)]),
                                     original.in_proj_weight.grad)
                else:
                    self.check_close(layer.k_proj.weight.grad, original.k_proj_weight.grad)

    def test_trainable_gains_and_replay(self):
        layer = CrossAttention(self.session, 4, 2, memory_width=3, groups=1, values=3,
                               spec=Attention(shared=True, normalize_input=True, normalize_memory=True),
                               dropout=.25, slopes=True, learn_temperature=True, layer_scale=.2,
                               partition=Partition(max_queries=2))
        x = torch.randn(2, 5, 4, requires_grad=True)
        m = torch.randn(1, 4, 3, requires_grad=True)
        mask = layer.sample_keep(x, m, generator=torch.Generator().manual_seed(19))
        state = torch.get_rng_state()
        plan = layer.estimate(x, m, residual=x)
        self.assertEqual(plan.calls, 3)
        self.assertTrue(torch.equal(state, torch.get_rng_state()))
        y = layer(x, m, residual=x, keep=mask)
        self.check_close(y, layer(x, m, residual=x, keep=mask), atol=0, rtol=0)
        y.square().sum().backward()
        for name, p in layer.named_parameters():
            with self.subTest(name=name):
                self.assertIsNotNone(p.grad)
                self.assertTrue(p.grad.isfinite().all())
        layer.eval()
        with self.assertRaisesRegex(ValueError, "unexpected"):
            layer(x, m, keep=mask)

    def test_self_attention_and_session(self):
        layer = CrossAttention(self.session, 6, 2, slopes=True, dropout=.1).eval()
        x = torch.randn(2, 5, 6)
        with torch.no_grad():
            f = layer.estimate(x)
            self.check_close(layer(x), layer(x, x))
            self.assertEqual(self.session.calls()[-1].footprint, f)
        with Session(self.session.library) as replacement:
            bind(layer, replacement)
            layer(x).sum().backward()
            self.assertEqual(replacement.stats()["completed"], 2)

    def test_conversion_guards(self):
        for kwargs in (dict(batch_first=False), dict(add_zero_attn=True), dict(add_bias_kv=True),
                       dict(kdim=4, vdim=5)):
            original = nn.MultiheadAttention(4, 2, **({"batch_first": True} | kwargs))
            with self.assertRaises(ValueError):
                CrossAttention.from_multihead(self.session, original)

    def test_checkpoint_policy(self):
        layer = CrossAttention(self.session, 4, 2)
        other = CrossAttention(self.session, 4, 1)
        with self.assertRaises(ValueError):
            other.load_state_dict(layer.state_dict())

    def test_import_trainability_and_identity(self):
        mha = nn.MultiheadAttention(4, 2, batch_first=True).eval()
        mha.in_proj_weight.requires_grad_(False)
        mha.out_proj.bias.requires_grad_(False)
        converted = CrossAttention.from_multihead(self.session, mha)
        self.assertFalse(converted.training)
        self.assertFalse(converted.q_proj.weight.requires_grad)
        self.assertFalse(converted.out_proj.bias.requires_grad)
        self.assertTrue(converted.q_proj.bias.requires_grad)
        with torch.no_grad():
            converted.out_proj.weight.fill_(1.)
        self.assertFalse(torch.equal(converted.out_proj.weight, mha.out_proj.weight))
        hook = mha.register_forward_hook(lambda *args: None)
        with self.assertRaisesRegex(ValueError, "hooks"):
            CrossAttention.from_multihead(self.session, mha)
        hook.remove()
        other = nn.MultiheadAttention(4, 2, kdim=3, vdim=3, batch_first=True)
        other.v_proj_weight = other.k_proj_weight
        with self.assertRaisesRegex(ValueError, "tied"):
            CrossAttention.from_multihead(self.session, other)

    def test_alias_and_gradient_hook_rejection(self):
        original = nn.MultiheadAttention(4, 2, kdim=3, vdim=3, batch_first=True)
        original.v_proj_weight = nn.Parameter(original.k_proj_weight.detach())
        self.assertIsNot(original.k_proj_weight, original.v_proj_weight)
        with self.assertRaisesRegex(ValueError, "tied"):
            CrossAttention.from_multihead(self.session, original)
        original.v_proj_weight = nn.Parameter(original.k_proj_weight.detach().clone())
        weight = original.out_proj.weight
        for hook in (weight.register_hook, weight.register_post_accumulate_grad_hook):
            handle = hook(lambda g: None)
            try:
                with self.assertRaisesRegex(ValueError, "parameter hooks"):
                    CrossAttention.from_multihead(self.session, original)
            finally:
                handle.remove()
        CrossAttention.from_multihead(self.session, original)
