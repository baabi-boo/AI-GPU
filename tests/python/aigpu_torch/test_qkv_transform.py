# SPDX-License-Identifier: Apache-2.0
"""Independent head transform, layout and first-derivative comparisons."""

from dataclasses import replace

import torch
import torch.nn.functional as F

from aigpu_serve.rotary import Rotary, RotaryConfig
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Rotation, Session
from aigpu_torch.qkv import (
    HeadTransform, Layout, Projection, RotaryTable, Transform, transform,
)
from kernel_case import KernelCase, LIBRARY
from qkv_roundtrip import inputs, reference, trial


class Transforms(KernelCase):
    def test_fused_pullbacks(self):
        for grouped in (False, True):
            for norm in ("rms", "layer", "linear"):
                for order in ("token_major", "head_major"):
                    pairing = "interleaved" if grouped else "split_half"
                    spec = Transform(Layout(6, 2, 7, 5, grouped), order, norm, per_head=grouped,
                                     unit_offset=norm != "layer", rotation=Rotation(7, 2, pairing))
                    with self.subTest(grouped=grouped, normalization=norm, order=order):
                        result = trial(self.session, spec, inputs(spec, 2, 5))
                        self.assertEqual(len(result["errors"]), 11)
                        self.assertEqual(result["estimate"]["device"], 0)
                        self.assertGreater(result["estimate"]["scratch"], 0)

    def test_noncontiguous_explicit_and_single_upstream(self):
        layout = Layout(3, 1, 6)
        spec = Transform(layout, normalization="rms")
        data = torch.randn(2, layout.channels, 3).transpose(1, 2)
        angles = Rotation().table(8, 4).requires_grad_()
        gain = torch.randn(6, requires_grad=True)
        self.compare(dict(x=data, a=angles, g=gain),
                     lambda x, a, g: reference(spec, x, rotary=a, q_gain=g).query,
                     lambda x, a, g: transform(
                         self.session, x, layout, normalization="rms", rotary=a, q_gain=g).query)
        x = data.detach().requires_grad_()
        result = spec(self.session, x)
        result.value.sum().backward()
        self.assertTrue(torch.equal(x.grad[..., :-6], torch.zeros_like(x.grad[..., :-6])))
        self.assertTrue(torch.equal(x.grad[..., -6:], torch.ones_like(x.grad[..., -6:])))

    def test_masked_suffix_and_rollover(self):
        spec = Transform(Layout(1, 1, 2, 1), rotation=Rotation((1 << 32) - 1))
        x = torch.arange(10.).reshape(1, 2, 5)
        rotary = torch.tensor([[[1., 0.]]], requires_grad=True)
        mask = torch.tensor([[1, 0]], dtype=torch.uint8)
        out = spec(self.session, x, enabled=mask, rotary=rotary)
        self.check_close(out.key[0, 0], torch.tensor([[2., 3.], [0., 0.]]))
        out.query.sum().backward()
        self.check_close(rotary.grad, torch.tensor([[[1., -1.]]]))
        with self.assertRaises(KernelError):
            spec(self.session, x, enabled=mask + mask.eq(0), rotary=rotary)
        with self.assertRaises(ValueError):
            spec(self.session, x, rotary=rotary)
        self.check_close(spec(self.session, x, enabled=mask, rotary=rotary).value, out.value)

    def test_half_and_saved_version(self):
        spec = Transform(Layout(2, 1, 4), normalization="layer")
        for dtype in (torch.float16, torch.bfloat16):
            source = torch.randn(2, 4, spec.layout.channels, dtype=dtype, requires_grad=True)
            expected = reference(spec, source.float())
            result = spec(self.session, source)
            for value, ref in zip(result, expected, strict=True):
                self.check_close(value, ref.to(dtype), atol=.002, rtol=.01)
            result.key.square().sum().backward()
            self.assertEqual(source.grad.dtype, dtype)
        x = torch.ones(2, 1, spec.layout.channels, requires_grad=True)
        edits = torch.ones(4)
        out = spec(self.session, x, k_gain=edits)
        edits.zero_()
        with self.assertRaisesRegex(RuntimeError, "inplace"):
            out.key.sum().backward()

    def test_budget_and_rejections(self):
        spec = Transform(Layout(4, 2, 5, 3))
        x = torch.randn(1, 3, spec.layout.channels)
        size = spec.estimate(self.session, x, gradients=())
        with Session(LIBRARY, budget=Budget(staging_bytes=size.staging - 1)) as session:
            with self.assertRaises(ResourceError):
                spec(session, x)
        table = torch.randn(3, 2, 2)
        ids = torch.arange(3)[None, :]
        for bad in (
                dict(enabled=ids.to(torch.uint8)), dict(q_gain=torch.zeros(4, 5)),
                dict(position_ids=ids), dict(beta=.2), dict(rotary=table[1:]),
                dict(residual=x.double()), dict(bias=x[0]), dict(bias=x[0, 0].to(self.device)),
                dict(rotary=table, position_ids=ids + (1 << 32)),
                dict(rotary=table, position_ids=ids - 1),
                dict(rotary=table, position_ids=ids.float())):
            with self.subTest(keys=list(bad)), self.assertRaises(ValueError):
                spec(self.session, x, **bad)
        with self.assertRaises(KernelError):
            spec(self.session, x, rotary=table, position_ids=ids + 1)
        with self.assertRaises(ValueError):
            spec.estimate(self.session, x, enabled=ids.bool(), gradients=["enabled"])
        with self.assertRaises(ValueError):
            replace(spec, epsilon=1e-5)
        with self.assertRaises(ValueError):
            replace(spec, per_head=True)(self.session, x)
        with self.assertRaises(ValueError):
            replace(spec, unit_offset=True)(self.session, x)
        self.check_close(spec(self.session, x).key, reference(spec, x).key)

    def test_reorder_and_projection_axes(self):
        layout = Layout(6, 3, 2, 5)
        for axis, dims in ((0, (layout.channels, 5)), (-1, (6, layout.channels)),
                           (1, (2, layout.channels, 7))):
            x = torch.randn(dims, requires_grad=True)
            grouped = replace(layout, grouped=True)
            ordered = layout.reorder(x, grouped=True, axis=axis)
            self.assertFalse(torch.equal(ordered, x))
            result = grouped.reorder(ordered, grouped=False, axis=axis)
            self.check_close(result, x)
            result.sum().backward()
            self.check_close(x.grad, torch.ones_like(x))
        with self.assertRaises(ValueError):
            layout.unpack(torch.zeros(layout.channels + 1))
        with self.assertRaises(ValueError):
            Layout(8, 3, 7)

    def test_replicated_kv_join_and_gradients(self):
        g = Layout(8, 2, 3, 4, True)
        for world in (1, 2, 4, 8):
            x = torch.randn(g.channels, 5, requires_grad=True)
            pieces = [g.shard(rank, world, grouped=False).split(x, axis=0) for rank in range(world)]
            self.check_close(g.join(pieces, axis=0, grouped=False), x)
            gradients = [torch.randn_like(piece) for piece in pieces]
            torch.autograd.backward(pieces, gradients)
            merged = g.join(gradients, axis=0, grouped=False, reduce="sum")
            self.check_close(merged, x.grad)
            projections = torch.randn(11, g.attention_width)
            columns = [g.shard(rank, world).projection(projections) for rank in range(world)]
            self.check_close(torch.cat(columns, -1), projections)
            if world > 2:
                self.assertIn(0, g.shard(1, world).peers)
                pieces[-1] = pieces[-1] + 1
                with self.assertRaisesRegex(ValueError, "inconsistent"):
                    g.join(pieces, axis=0, grouped=False)
        for count in (0, 3, 5, 9):
            with self.assertRaises(ValueError):
                g.shard(0, count)

    def test_projection_import_export(self):
        layout = Layout(4, 2, 5, 3, True)
        spec = Transform(layout, normalization="layer", per_head=True)
        layer = Projection(self.session, 7, spec, bias=True, rank=2)
        w = tuple(torch.randn(n, 7) for n in layout.lengths)
        b = tuple(torch.randn(n) for n in layout.lengths)
        layer.import_separate_(w, b)
        for axis, expected in zip(layer.export_separate(), (w, b), strict=True):
            for actual, target in zip(axis, expected, strict=True):
                self.check_close(actual, target)
        source = torch.randn(2, 3, 7)
        expected = [F.linear(source, a, offset) for a, offset in zip(w, b, strict=True)]
        original = layer(source)
        self.check_close(original.query, F.layer_norm(
            expected[0].reshape(2, 3, 4, 5), (5,), eps=spec.epsilon).transpose(1, 2))
        self.check_close(original.value, expected[2].reshape(2, 3, 2, 3).transpose(1, 2))
        nn_init = torch.nn.init
        nn_init.normal_(layer.matrix.up)
        nn_init.normal_(layer.transform.k_gain)
        nn_init.normal_(layer.transform.q_bias)
        plain = Projection(self.session, 7, spec, bias=True)
        plain.import_packed_(*layer.export_packed(grouped=False), grouped=False)
        plain.transform.load_state_dict(layer.transform.state_dict())
        target = layer(source)
        for actual, full in zip(plain(source), target, strict=True):
            self.check_close(actual, full, atol=1e-4)
        for rank in range(4):
            local = layer.head_shard(rank, 4, grouped=False)
            active = local(source)
            self.check_close(active.query[:, 0], target.query[:, rank], atol=1e-4)
            self.check_close(active.key[:, 0], target.key[:, rank // 2], atol=1e-4)
            self.check_close(active.value[:, 0], target.value[:, rank // 2], atol=1e-4)

    def test_projection_validation_and_state(self):
        spec = Transform(Layout(2, 2, 4), normalization="rms")
        op = Projection(self.session, 4, spec, bias=True)
        old_weight, bias = op.export_packed()
        bias[3] = float("nan")
        with self.assertRaises(FloatingPointError):
            op.import_packed_(torch.zeros_like(old_weight), bias)
        self.check_close(op.matrix.weight, old_weight)
        other = HeadTransform(self.session, replace(spec, layout=replace(spec.layout, grouped=True)))
        with self.assertRaises(ValueError):
            other.load_state_dict(op.transform.state_dict())
        x = torch.randn(1, 3, spec.layout.channels)
        layer = op.transform
        self.assertGreater(layer.estimate(x).outputs, x.nbytes)
        with self.assertRaises(ValueError):
            layer(x, q_gain=torch.ones(4))

    def test_serving_angles_and_learning(self):
        ids = torch.tensor([[1, 9, 3, 4], [7, 7, 1, 8]])
        for kind in ("default", "linear", "llama3", "yarn", "dynamic"):
            config = RotaryConfig(10, original=4, factor=1. if kind == "default" else 2., kind=kind)
            expected = Rotary(config, 16)
            module = RotaryTable.from_config(config, 16, trainable=True)
            actual = module(ids)
            cos, sin = expected.angles(ids.flatten().numpy())
            reference_table = torch.stack([torch.from_numpy(cos), torch.from_numpy(sin)], -1)
            self.check_close(actual.rotary[actual.position_ids], reference_table.reshape(2, 4, 5, 2))
            actual.rotary[..., 0].sum().backward()
            self.assertTrue(module.log_offset.grad.abs().sum().item() > 0)
            module.half()
            self.check_close(module.window(4).rotary, module(torch.arange(4)[None]).rotary)
            clone = RotaryTable.from_config(config, 16, trainable=True)
            clone.load_state_dict(module.state_dict())
            self.assertEqual(clone.get_extra_state(), module.get_extra_state())

    def test_position_compaction_and_disabled(self):
        module = RotaryTable.geometric(6, 1 << 19, trainable=True, device=self.device)
        ids = torch.tensor([[3, -1, 3, 1 << 18]], device=self.device)
        with self.assertRaises(ValueError):
            module(ids)
        positions = module(ids, enabled=ids >= 0)
        self.assertEqual(positions.rotary.shape, (2, 3, 2))
        self.assertEqual(positions.position_ids.cpu().tolist(), [[0, 0, 0, 1]])
        self.assertEqual(module(ids, enabled=ids < -1).rotary.size(0), 1)
        with torch.no_grad():
            module.log_offset.fill_(1e4)
        with self.assertRaises(FloatingPointError):
            module.window(2)
