# SPDX-License-Identifier: Apache-2.0
import itertools

import torch
import torch.nn.functional as F

from kernel_case import KernelCase
from attention_roundtrip import exercise
from aigpu_torch.kernels.attention import Attention, attention
from aigpu_torch.kernels.attention_layout import BlockMask, Rotation, ScorePlane, Sequence
from aigpu_torch.kernels.session import KernelError


class AttentionTests(KernelCase):
    def setUp(self):
        super().setUp()
        self.q = torch.randn(2, 4, 3, 5)
        self.k = torch.randn(2, 2, 6, 5)
        self.v = torch.randn(2, 2, 6, 4)

    def test_tape_and_auxiliary_gradients(self):
        for count in range(4):
            record = exercise(self.session, partitions=count)
            self.assertLess(max(record["errors"]), 5e-6)
            self.assertEqual(len(record["gradients"]), 8)

    def test_grouped_sdpa(self):
        for causal, token_major in itertools.product((False, True), repeat=2):
            def reorder(t):
                return t.transpose(1, 2) if token_major else t

            def cpu(q, k, v):
                return reorder(F.scaled_dot_product_attention(
                    reorder(q), reorder(k), reorder(v), is_causal=causal, enable_gqa=True))

            order = "token_major" if token_major else "head_major"
            self.compare({k: reorder(v).requires_grad_() for k, v in zip("qkv", (self.q, self.k, self.v))},
                         cpu,
                         lambda q, k, v: attention(self.session, q, k, v, causal=causal, order=order))

    def test_broadcast_derivatives(self):
        for order in ("head_major", "token_major"):
            for pattern in itertools.product((False, True), repeat=3):
                with self.subTest(layout=order, mask=pattern):
                    token_major = order == "token_major"
                    extents = (2, 3, 4) if token_major else (2, 4, 3)
                    dimensions = [size if full else 1 for size, full in zip(extents, pattern)]
                    bias = torch.randn(*dimensions, 6).requires_grad_()

                    def reorder(x):
                        return x.transpose(1, 2) if token_major else x

                    def oracle(bias):
                        x = F.scaled_dot_product_attention(self.q, self.k, self.v,
                                                          attn_mask=reorder(bias), enable_gqa=True)
                        return reorder(x)

                    def kernel(bias):
                        tensors = (reorder(x).to(self.device) for x in (self.q, self.k, self.v))
                        return attention(self.session, *tensors, order=order, bias=bias)

                    self.compare({"bias": bias}, oracle, kernel)

    def test_unequal_head_counts_and_empty_row(self):
        q = self.q.requires_grad_()
        k = self.k.requires_grad_()
        v = self.v.requires_grad_()
        sequences = (Sequence.suffix(2, 5), Sequence(3, 0))
        spec = Attention(right=0, logsumexp=True, entropy=True)
        result = spec(self.session, q, k, v, sequences=sequences)
        valid = torch.arange(5)[None, :] <= torch.tensor([3, 4])[:, None]
        self.check_close(result.output[0, :, :2],
                         F.scaled_dot_product_attention(q[:1, :, :2], k[:1, :, :5], v[:1, :, :5],
                                                        attn_mask=valid, enable_gqa=True)[0])
        for answer in result.output, result.logsumexp, result.entropy:
            self.check_close(answer[0, :, 2], torch.zeros_like(answer[0, :, 2]))
            self.check_close(answer[1], torch.zeros_like(answer[1]))
        # Neither the main output nor logsumexp contributes an upstream.
        result.entropy.sum().backward()
        self.check_close(v.grad, torch.zeros_like(v))
        self.check_close(q.grad[1], torch.zeros_like(q.grad[1]))
        self.assertGreater(float(q.grad[0].norm()), 0)
        self.check_close(k.grad[:, :, 5], torch.zeros_like(k.grad[:, :, 5]))

    def test_sequence_relative_block_scope(self):
        for scope in ("shared", "batch", "head", "batch_head"):
            shape = []
            if "batch" in scope:
                shape.append(2)
            if "head" in scope:
                shape.append(4)
            visibility = torch.rand(*shape, 2, 3) > .5
            visibility[..., 0] = True
            blocks = BlockMask.from_grid(2, 2, visibility, scope=scope)
            dense = visibility.repeat_interleave(2, -2).repeat_interleave(2, -1)[..., :3, :]
            if scope == "batch":
                dense = dense.unsqueeze(1)
            expected = F.scaled_dot_product_attention(self.q, self.k, self.v,
                                                      attn_mask=dense, enable_gqa=True)
            out = attention(self.session, self.q, self.k, self.v, blocks=blocks)
            self.check_close(out, expected)

    def test_empty_block_table_and_sinks(self):
        empty = BlockMask.from_rows(1, 2, ((), (), ()))
        self.check_close(attention(self.session, self.q, self.k, self.v, blocks=empty),
                         torch.zeros(2, 4, 3, 4))
        seq = Sequence.suffix(3, 6)
        for left, right in ((None, None), (1, 1), (0, 0), (1, None)):
            blocks = BlockMask.window(3, 6, 2, 2, left=left, right=right, sinks=1,
                                      query_origin=seq.query_origin)
            spec = Attention(left=left, right=right, sinks=1)
            expected = spec(self.session, self.q, self.k, self.v, sequences=(seq, seq))
            actual = spec(self.session, self.q, self.k, self.v, sequences=(seq, seq), blocks=blocks)
            self.check_close(actual.output, expected.output)

    def test_rotary_partial_interleaved(self):
        rotation = Rotation(first_feature=1)
        table = rotation.table(6, 4, stretch=2.)
        self.assertEqual(tuple(table.shape), (6, 2, 2))

        def rotate(x):
            pairs = x[..., 1:].reshape(*x.shape[:-1], 2, 2).contiguous()
            # The first feature offset can be odd. A complex view
            # requires an even storage offset and outer strides.
            a = torch.view_as_complex(pairs.clone(memory_format=torch.contiguous_format))
            z = torch.view_as_complex(table[:x.shape[-2]])
            return torch.cat((x[..., :1], torch.view_as_real(a * z).flatten(-2)), -1)

        self.compare({"q": self.q.requires_grad_(), "k": self.k.requires_grad_()},
                     lambda q, k: F.scaled_dot_product_attention(rotate(q), rotate(k), self.v, enable_gqa=True),
                     lambda q, k: attention(self.session, q, k, self.v.to(self.device),
                                            rotary=table.to(self.device), rotation=rotation))

    def test_single_parameter_gradient_and_logsumexp(self):
        q, k, v = self.q, self.k, self.v
        spec = Attention(logsumexp=True)
        for name in ("scale", "cap", "slopes", "head_scales"):
            def cpu(x):
                raw = (q @ k.repeat_interleave(2, 1).transpose(-2, -1))
                score = raw * (x if name == "scale" else 5**-.5)
                if name == "cap":
                    score = x * torch.tanh(score / x)
                elif name == "slopes":
                    delta = torch.arange(6)[None, :] - torch.arange(3)[:, None]
                    score = score + x[:, None, None] * delta
                elif name == "head_scales":
                    score = score * x[:, None, None]
                return score.logsumexp(-1)

            def kernel(x):
                args = [a.to(self.device) for a in (q, k, v)]
                return spec(self.session, *args, **{name: x}).logsumexp

            parameter = torch.rand(4) + .5 if name in ("slopes", "head_scales") else torch.tensor(1.25)
            self.compare({"x": parameter.requires_grad_()}, cpu, kernel)

    def test_noncontiguous_and_mixed_precision(self):
        for dtype in torch.float16, torch.bfloat16:
            spec = Attention(order="token_major", partitions=3, entropy=True)
            q, k, v = (x.transpose(1, 2).to(dtype) for x in (self.q, self.k, self.v))
            result = spec(self.session, q, k, v)
            self.assertIsNone(result.logsumexp)
            self.assertEqual(result.entropy.dtype, torch.float32)
            self.assertEqual(result.output.dtype, dtype)
            expected = spec(self.session, q.float(), k.float(), v.float()).output.to(dtype)
            self.check_close(result.output, expected)

    def test_reject_shape_and_metadata_errors(self):
        q, k, v = self.q, self.k, self.v
        zeros = torch.zeros(4)
        for kwargs in (
            {"causal": True, "right": 1}, {"sinks": 7}, {"partitions": 7},
            {"mask": torch.ones(3, 6)}, {"keep": torch.ones(3, 6, dtype=torch.bool), "multiplier": .9},
            {"mask": torch.full((3, 6), 2, dtype=torch.uint8)},
            {"multiplier": 1.3}, {"slopes": torch.zeros(3)}, {"bias": torch.randn(4, 2, 6)},
            {"bias": ScorePlane(torch.randn(2, 6), ("query",))}, {"scale": torch.ones(1)},
            {"cap": torch.tensor(-1.)}, {"sequences": [Sequence(1, 2)]},
            {"sequences": (Sequence(4, 1), Sequence(0, 1))}, {"scale": 1e-60},
            {"rotation": Rotation()}, {"rotary": torch.ones(5, 2, 2)},
            {"rotary": torch.ones(6, 2, 2, requires_grad=True)},
            {"rotary": torch.ones(6, 2, 2), "rotation": Rotation(first_feature=2)},
            {"blocks": BlockMask.from_rows(3, 2, ((3,),))},
            {"blocks": BlockMask.from_grid(2, 2, torch.ones(4, 2, 2, 3, dtype=torch.bool),
                                           scope="batch_head")},
        ):
            with self.assertRaises((ValueError, TypeError)):
                attention(self.session, q, k, v, **kwargs)
        with self.assertRaises(KernelError):
            attention(self.session, q, k, v, head_scales=zeros)
        for fn in (lambda: Sequence.suffix(3, 2), lambda: Sequence(2, 3, (1 << 32) - 1),
                   lambda: BlockMask(1, 1, (0, 2), (3, 3)), lambda: BlockMask(1, 1, (1, 3), (1,)),
                   lambda: Rotation().table(4, 3), lambda: ScorePlane(q, ("head", "head")),
                   lambda: attention(self.session, q[:, :3], k, v)):
            with self.assertRaises(ValueError):
                fn()
