# SPDX-License-Identifier: Apache-2.0
"""FFN dropout consistency, operator adjoints and constrained row tiling."""

from dataclasses import replace

import torch

from aigpu_torch.feedforward import ACTIVATIONS, Block, Dropout, FeedForward, Masks, Partition, fused_gated
from aigpu_torch.kernels import Budget, ResourceError, Session
from aigpu_torch.nn import GatedMLP, Normalization
from aigpu_torch.packed import Linear as PackedLinear
from aigpu_torch.decoder import Decoder, Options
from aigpu_torch.qkv import Documents

from ffn_roundtrip import operands, reference, run
from kernel_case import KernelCase
from test_decoder import architecture


class FeedForwardOperators(KernelCase):
    def test_full_derivative_matrix(self):
        for i, activation in enumerate(ACTIVATIONS):
            with self.subTest(activation=activation):
                values = operands()
                spec = FeedForward(activation=activation, normalization=("rms", "linear", "layer")[i % 3],
                                   unit_offset=True, checkpoint=i % 2 == 0,
                                   gate_limit=.6, gate_max_only=bool(i % 2), up_limit=.5, up_shift=.8,
                                   beta=.5, alpha=-.2, hidden_multiplier=1.5, output_multiplier=2.)
                self.compare(values, lambda **args: reference(spec, **args),
                             lambda **args: spec(self.session, **args))

    def test_ungated(self):
        for normalization in ("layer", "rms", "linear"):
            with self.subTest(norm=normalization):
                values = operands(leading=(2, 3, 2))
                for name in ("up", "up_bias", "hidden_keep", "gain", "offset", "residual", "channel"):
                    del values[name]
                spec = FeedForward(normalization=normalization, activation="gelu_tanh")
                self.compare(values, lambda **args: reference(spec, **args),
                             lambda **args: spec(self.session, **args))

    def test_single_row_and_broadcast_views(self):
        values = operands(leading=())
        values["enabled"].fill_(True)
        values["channel"] = torch.ones(1).expand(4).requires_grad_()
        values["input"] = torch.rand(10)[::2].requires_grad_()
        spec = FeedForward()
        self.compare(values, lambda **args: reference(spec, **args),
                     lambda **args: spec(self.session, **args))

    def test_each_derivative_alone(self):
        values = operands()
        spec = FeedForward(normalization="layer", checkpoint=True)
        for key, tensor in values.items():
            if not tensor.requires_grad:
                continue
            trial = {k: v.detach().requires_grad_(k == key) for k, v in values.items()}
            with self.subTest(key=key):
                expect = spec.estimate(self.session, **trial)
                self.compare(trial, lambda **args: reference(spec, **args),
                             lambda **args: spec(self.session, **args))
                self.assertEqual(self.session.calls()[-1].footprint, expect)

    def test_rollback_and_boundaries(self):
        for kwargs in (dict(activation="unknown"), dict(activation="relu", silu_scale=1.),
                       dict(gate_max_only=True), dict(epsilon=0.), dict(alpha=0.), dict(activation=1),
                       dict(normalization="rms", epsilon=-1.), dict(hidden_multiplier=.5)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                FeedForward(**kwargs)
        values = operands()
        spec = FeedForward()
        for key, value in (("gate", values["gate"].T), ("enabled", torch.ones(2, 3)),
                           ("channel", torch.ones(3)), ("hidden_keep", torch.ones(2, 3, dtype=torch.bool)),
                           ("up", None), ("up_bias", torch.ones(7).double())):
            with self.subTest(key=key), self.assertRaises(ValueError):
                spec(self.session, **{**values, key: value})
        with self.assertRaises(ValueError):
            spec(self.session, **{**values, "enabled": torch.full((2, 3), 2, dtype=torch.uint8)})
        self.assertTrue(torch.isfinite(spec(self.session, **values)).all())
        with self.assertRaises(ValueError):
            spec.estimate(self.session, **values, gradients=("enabled",))
        with self.assertRaises(ValueError):
            spec.estimate(self.session, **values, gradients=("input", "input"))

    def test_version_counters(self):
        data = operands()
        y = FeedForward(checkpoint=True)(self.session, **data)
        data["enabled"][0, 0].logical_not_()
        with self.assertRaises(RuntimeError):
            y.sum().backward()

    def test_host_reference(self):
        self.assertLess(run(self.session)["error"], 3.e-6)


class FeedForwardLayers(KernelCase):
    def test_preserve_training_configuration(self):
        original = Options(False, True)
        self.assertTrue(original.train_rotary)
        self.assertFalse(original.fused_mlp)
        layer = GatedMLP(self.session, 5, 8)
        layer.up_proj = PackedLinear.wrap(self.session, layer.up_proj)
        with self.assertRaisesRegex(ValueError, "plain FMA"):
            fused_gated(layer, torch.randn(3, 5))
        with self.assertRaisesRegex(ValueError, "plain FMA"):
            Block.from_gated(layer)

    def test_fused_decoder_reuses_the_checkpoint(self):
        data = torch.tensor([[3, 4, 13, 15, 5], [6, 4, 2, -1, -1]])
        docs = Documents([[2, 3], [3]])
        options = Options(fused_mlp=True, recompute_mlp=True, mlp_partition=Partition(3))
        for family in ("llama", "qwen2_moe", "deepseek_v3"):
            with self.subTest(family=family):
                model = Decoder(self.session, architecture(family))
                fused = Decoder(self.session, model.config, options=options)
                fused.load_state_dict(model.state_dict())
                expected = model.next_token(data, docs)
                actual = fused.next_token(data, docs)
                self.check_close(actual.loss, expected.loss)
                expected.loss.backward()
                actual.loss.backward()
                for name, p in model.named_parameters():
                    self.check_close(fused.get_parameter(name).grad, p.grad)
        with self.assertRaises(ValueError):
            Options(recompute_mlp=True)

    def test_replayed_dropout(self):
        layer = Block(self.session, 5, 9, output=7, bias=True, channel_scale=.5,
                      dropout=Dropout(.2, .5), spec=FeedForward(normalization="rms", checkpoint=True))
        generator = torch.Generator().manual_seed(24)
        x = torch.randn(3, 5)
        masks = layer.sample(x, generator=generator)
        generator.manual_seed(24)
        state = torch.get_rng_state()
        plan = layer.estimate(x)
        self.assertTrue(torch.equal(state, torch.get_rng_state()))
        self.assertEqual(plan.calls, 1)
        y = layer(x, masks=masks)
        self.check_close(layer(x, generator=generator), y, atol=0., rtol=0.)
        with self.assertRaises(ValueError):
            layer(x, masks=Masks())
        with self.assertRaises(ValueError):
            layer(x, masks=masks, generator=generator)
        layer.eval()
        self.check_close(layer(x), layer(x, masks=Masks()), atol=0., rtol=0.)
        with self.assertRaises(ValueError):
            layer(x, masks=masks)

    def test_gated_import(self):
        layer = GatedMLP(self.session, 5, 8, bias=True, activation="gelu")
        norm = Normalization(self.session, 5, rms=True)
        shared = Block.from_gated(layer, norm=norm, checkpoint=True, share=True)
        copied = Block.from_gated(layer, norm=norm)
        self.assertIs(shared.up_proj.weight, layer.up_proj.weight)
        self.assertIs(shared.norm.weight, norm.weight)
        self.assertIsNot(copied.down_proj.weight, layer.down_proj.weight)
        x = torch.randn(2, 7, 5)
        reference = layer(norm(x), residual=x)
        self.check_close(copied(x, residual=x), reference)
        self.check_close(shared(x, residual=x), reference)
        self.check_close(fused_gated(layer, x, norm=norm, residual=x), reference)
        shared(x).sum().backward()
        self.assertIsNotNone(layer.down_proj.weight.grad)
        self.assertIsNotNone(norm.weight.grad)
        with self.assertRaises(ValueError):
            copied.load_state_dict(shared.state_dict())

    def test_uneven_partition_dropout_and_mixed_precision(self):
        spec = FeedForward(normalization="layer", checkpoint=True)
        full = Block(self.session, 5, 9, spec=spec, bias=True, channel_scale=.1, dropout=Dropout(.3, .4))
        partitioned = Block(self.session, 5, 9, spec=spec, bias=True, channel_scale=.1,
                            dropout=full.dropout, partition=Partition(4))
        partitioned.load_state_dict(full.state_dict())
        full.to(dtype=torch.bfloat16)
        partitioned.to(device=self.device, dtype=torch.bfloat16)
        x = torch.randn(2, 5, 5).bfloat16().requires_grad_()
        data = x.detach().to(self.device).requires_grad_()
        enabled = torch.rand(2, 5) > .3
        masks = full.sample(x)
        plan = partitioned.estimate(data, residual=data, enabled=enabled.to(self.device))
        self.assertEqual(plan.calls, 3)
        self.assertEqual(plan.tail.rows, 2)
        expected = full(x, residual=x, masks=masks, enabled=enabled)
        actual = partitioned(data, residual=data, masks=masks.to(self.device), enabled=enabled.to(self.device))
        incoming = torch.randn_like(expected)
        actual.backward(incoming.to(self.device))
        expected.backward(incoming)
        self.check_close(actual, expected)
        self.check_close(data.grad, x.grad)
        for key, p in full.named_parameters():
            self.check_close(partitioned.get_parameter(key).grad, p.grad, atol=.002, rtol=.008)
        self.assertEqual(sum(call.footprint.inputs for call in self.session.calls()[1:4]),
                         plan.forward_input_bytes)

    def test_memory_selection(self):
        data = operands(leading=(7,))
        spec = FeedForward(normalization="rms")
        planner = Partition(max_tokens=5, allow_recompute=False)
        plan = planner.estimate(self.session, spec, **data)
        smaller = planner.estimate(self.session, replace(spec, checkpoint=True), **data)
        self.assertLess(smaller.peak_staging, plan.peak_staging)
        with Session(self.session.library, budget=Budget(staging_bytes=smaller.peak_staging)) as session:
            plan = Partition(max_tokens=5).estimate(session, spec, **data)
            self.assertLessEqual(plan.peak_staging, smaller.peak_staging)
            self.assertGreaterEqual(plan.calls, 2)
            actual = Partition(max_tokens=5)(session, spec, **data)
            self.check_close(actual, reference(spec, **data))
            actual.sum().backward()
            self.assertEqual(session.stats()["completed"], plan.calls * 2)
        with Session(self.session.library, budget=Budget(staging_bytes=4)) as session:
            with self.assertRaises(ResourceError):
                planner(session, spec, **data)
            self.assertEqual(session.stats()["attempted"], 0)

    def test_shared_half_gradients_cancel_before_narrowing(self):
        x = torch.tensor([[500.], [-500.]])
        gate = torch.tensor([[1.]])
        down = torch.tensor([[1.]], dtype=torch.half, requires_grad=True)
        op = FeedForward(activation="identity")
        output = Partition(max_tokens=1)(self.session, op, x, gate, down)
        output.backward(torch.full_like(x, 500.))
        self.assertEqual(down.grad.item(), 0.)

    def test_disabled_rows_and_layer_constraints(self):
        x = torch.randn(3, 5)
        layer = Block(self.session, 5, 7, gated=False, spec=FeedForward(activation="gelu"))
        value = layer(x, residual=x, enabled=torch.zeros(3, dtype=torch.bool))
        self.assertFalse(value.any())
        value.sum().backward()
        self.assertTrue(all(not p.grad.any() for p in layer.parameters()))
        with self.assertRaises(ValueError):
            Block(self.session, 5, 7, gated=False, spec=FeedForward(up_shift=1.))
        with self.assertRaises(ValueError):
            Block(self.session, 5, 7, affine=True)
        with self.assertRaises(ValueError):
            Dropout(1.)
