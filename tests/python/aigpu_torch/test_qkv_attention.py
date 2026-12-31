# SPDX-License-Identifier: Apache-2.0
"""Document isolation, correctness and gradients of projected self-attention."""

from dataclasses import replace
import itertools

import torch
import torch.nn.functional as F

from aigpu_torch.kernels import ResourceError, Rotation
from aigpu_torch.qkv import (
    AttentionBatch, Documents, Layout, RotaryTable, Segment, SelfAttention, Transform,
)
from kernel_case import KernelCase
from qkv_roundtrip import reference


def visibility(plan):
    """Expand independent native controls on the CPU for inspection."""
    times = max((s.queries for s in plan.sequences))
    result = torch.zeros(len(plan.sequences), times, times, dtype=torch.bool)
    for batch, seq in enumerate(plan.sequences):
        for q in range(seq.queries):
            for k in range(seq.keys):
                keep = True
                if plan.blocks is not None:
                    blocks = plan.blocks
                    row = batch * blocks.grid_shape[1] + q // blocks.query_block
                    a, b = blocks.offsets[row:row + 2]
                    keep = k // blocks.key_block in blocks.columns[a:b]
                if plan.mask is not None:
                    keep = bool(plan.mask.tensor[batch, q, k].item())
                result[batch, q, k] = keep
    return result


def reference_attention(layer, input, batch, residual, weights):
    def project(x, name):
        return F.linear(x, weights[name + ".weight"], weights.get(name + ".bias"))

    op = layer.spec
    packed = project(input, "qkv.matrix")
    controls = {} if batch.positions is None else batch.positions.arguments()
    params = {name: weights.get("qkv.transform." + name) for name in op.parameter_shapes()}
    streams = reference(op, packed, bias=weights.get("qkv.bias"),
                        enabled=batch.enabled, **controls, **params)
    h, ratio = op.layout.heads, op.layout.ratio
    if op.order == "token_major":
        streams = tuple(v.transpose(1, 2) for v in streams)
    q, k, v = streams
    k = k.repeat_interleave(ratio, dim=1)
    v = v.repeat_interleave(ratio, dim=1)
    parts = []
    for b, start, stop, doc in batch.documents.spans():
        sel = (b, slice(None), slice(start, stop))
        attn = F.scaled_dot_product_attention(q[sel], k[sel], v[sel], is_causal=layer.causal)
        parts.append(attn.transpose(0, 1).reshape(doc.length, h * op.layout.values))
    outputs = batch.documents.assemble([project(part, "o_proj") for part in parts])
    return outputs if residual is None else outputs + residual


class PackedDocuments(KernelCase):
    def test_plan_and_labels(self):
        docs = Documents.pack_lengths([Segment(3, 7), 3, 1, 5, 2], 7)
        self.assertEqual(docs.lengths, (7, 7))
        self.assertEqual((docs.count, docs.active, docs.predictions), (5, 14, 9))
        self.assertEqual(docs.utilization, 1.)
        data = [torch.arange(n) for n in (3, 3, 1, 5, 2)]
        packed = docs.assemble(data)
        for expected, actual in zip(data, docs.split(packed), strict=True):
            self.check_close(actual, expected)
        self.assertEqual(docs.position_ids()[0].tolist(), [7, 8, 9, 0, 1, 2, 0])
        self.assertEqual(docs.labels(packed).tolist(), [
            [1, 2, -100, 1, 2, -100, -100], [1, 2, 3, 4, -100, 1, -100]])
        aligned = Documents.pack_lengths([3, 4, 3, 4], 8, align=2)
        self.assertEqual(aligned.lengths, (3, 7, 4))
        self.assertEqual(aligned.shape, (3, 8))
        unused = Documents([[], [1], []], time=4)
        x = unused.assemble([torch.tensor([8], device=self.device)], pad=5)
        self.assertEqual(x.cpu().tolist(), [[5] * 4, [8, 5, 5, 5], [5] * 4])
        self.assertEqual(unused.labels(x).ne(-100).sum().item(), 0)
        self.assertFalse(unused.grouped)
        self.assertEqual(unused.visibility().nbytes, 48)

    def test_all_boundaries_and_sparse_visibility(self):
        rows = [[], [8], [2, 6], [2, 2, 2, 2], [4, 1], [8, 1, 1]]
        for left, right in itertools.product(rows, repeat=2):
            docs = Documents([left, right], time=11)
            want = torch.zeros(2, 11, 11, dtype=torch.bool)
            for b, start, stop, _ in docs.spans():
                want[b, start:stop, start:stop] = True
            for storage in ("dense", "blocks", "auto"):
                observed = visibility(docs.visibility(storage=storage))
                m = max(docs.lengths)
                self.assertTrue(torch.equal(observed, want[:, :m, :m]), (storage, left, right))
        big = Documents([[1024, 1024, 512], [2048, 256]])
        compact = big.visibility()
        self.assertLess(compact.nbytes, 256)
        with self.assertRaises(ResourceError):
            big.visibility(storage="dense", max_bytes=256)
        difficult = Documents([[50001, 49999, 50000]])
        with self.assertRaises(ResourceError):
            difficult.visibility(max_bytes=256)
        with self.assertRaises(ResourceError):
            big.visibility(max_bytes=8)

    def test_bad_controls(self):
        for lengths, width in (([], 3), ([[0]], 3), ([[1.]], 1), ([[1, 2]], 2), ([[]], None)):
            with self.assertRaises(ValueError):
                Documents(lengths, width)
        with self.assertRaises(ValueError):
            Segment(3, (1 << 32) - 1)
        with self.assertRaises(ValueError):
            Documents.pack_lengths([11, 21], 12)
        docs = Documents([[1, 3]])
        with self.assertRaises(ValueError):
            docs.assemble([torch.ones(2), torch.ones(2)])
        with self.assertRaises(ValueError):
            docs.assemble([torch.ones(1), torch.ones(3).int()])
        with self.assertRaises(ValueError):
            docs.labels(torch.ones(1, 4))
        with self.assertRaises(ValueError):
            docs.split(torch.ones(4, 1))

    def test_pack_gradients(self):
        docs = Documents([[2, 1], [], [3, 2]])
        pieces = [torch.randn(n, 6, requires_grad=True) for n in (2, 1, 3, 2)]
        x = docs.assemble(pieces, pad=-1.)
        grad = torch.randn_like(x)
        x.backward(grad)
        for value, expected in zip(pieces, docs.split(grad), strict=True):
            self.check_close(value.grad, expected)

    def test_projection_and_reference_backward(self):
        docs = Documents([[Segment(2, 5), 2], [], [5]], time=6)
        for order, storage, causal in (("head_major", "blocks", True),
                                       ("token_major", "dense", False)):
            rotary = RotaryTable.geometric(4, 12, first_feature=1)
            spec = Transform(Layout(4, 2, 6, 3, grouped=causal), order=order,
                             normalization="rms", per_head=True, rotation=rotary.rotation)
            layer = SelfAttention(self.session, 7, spec, bias=True, output_bias=True, causal=causal,
                                  partitions=2, device=self.device)
            with torch.no_grad():
                layer.o_proj.bias.fill_(.5)
            weights = {key: p.detach().cpu().requires_grad_() for key, p in layer.named_parameters()}
            x = torch.randn(3, 6, 7, requires_grad=True)
            residual = torch.randn_like(x, requires_grad=True)
            cpu = AttentionBatch.prepare(docs, rotary=rotary, storage=storage)
            expected = reference_attention(layer, x, cpu, residual, weights)
            dev = AttentionBatch.prepare(docs, rotary=rotary.to(self.device), storage=storage)
            self.assertGreater(dev.nbytes, cpu.visibility.nbytes)
            source = x.detach().to(self.device).requires_grad_()
            skip = residual.detach().to(self.device).requires_grad_()
            actual = layer(source, dev, residual=skip)
            self.check_close(actual, expected)
            upstream = torch.randn_like(x)
            expected.backward(upstream)
            actual.backward(upstream.to(self.device))
            self.check_close(source.grad, x.grad, atol=1e-4)
            self.check_close(skip.grad, upstream)
            for key, p in layer.named_parameters():
                self.check_close(p.grad, weights[key].grad, atol=1.5e-4)
            self.assertTrue(torch.equal(actual[1].detach().cpu(), residual[1].detach()))

    def test_document_isolation_and_position_reset(self):
        rotary = RotaryTable.geometric(6, 1024)
        spec = Transform(Layout(2, 1, 6), normalization="layer", rotation=rotary.rotation)
        model = SelfAttention(self.session, 5, spec, bias=True, output_bias=True, window=2)
        docs = Documents([[3, 3], [3, 2]], time=7)
        source = torch.randn(2, 7, 5)
        source[0, 3:6] = source[0, :3]
        for kind in ("blocks", "dense"):
            batch = AttentionBatch.prepare(docs, rotary=rotary, storage=kind)
            x = source.detach().requires_grad_()
            y = model(x, batch)
            self.check_close(y[0, :3], y[0, 3:6])
            y[0, 3:6].sum().backward()
            self.assertEqual(x.grad[0, :3].count_nonzero().item(), 0)
            self.assertEqual(x.grad[1].count_nonzero().item(), 0)
            self.assertTrue(y[:, 6].eq(0).all().item())
            isolated = model(x[0:1, :3], positions=rotary.window(3))
            self.check_close(isolated[0], y[0, :3])

    def test_replay_dropout_and_statistics(self):
        spec = Transform(Layout(2, 1, 4), order="token_major")
        model = SelfAttention(self.session, 7, spec, dropout=.25, partitions=2)
        batch = AttentionBatch.prepare(Documents([[3, 1], [2, 2]]))
        mask = model.sample_keep(2, 4)
        self.assertEqual(mask.shape, (2, 4, 2, 4))
        x = torch.randn(2, 4, 7, requires_grad=True)
        result = model.with_statistics(x, batch, keep=mask)
        repeated = model(x, batch, keep=mask)
        self.check_close(result.output, repeated)
        loss = result.output.sum() + result.logsumexp.mean() + result.entropy.sum()
        loss.backward()
        self.assertTrue(x.grad.isfinite().all())
        model.eval()
        self.assertIsNone(model.sample_keep(2, 4))
        with self.assertRaises(ValueError):
            model(x, batch, keep=mask)
        with self.assertRaises(ValueError):
            model(x, batch, mask=mask)

    def test_learned_offsets_shared(self):
        rotary = RotaryTable.geometric(4, 64, trainable=True)
        spec = Transform(Layout(2, 1, 4), rotation=rotary.rotation)
        model = SelfAttention(self.session, 5, spec)
        x = torch.randn(2, 4, 5)
        docs = Documents([[1, 3], [4]])
        batch = AttentionBatch.prepare(docs, rotary=rotary)
        result = model(x, batch)
        value = result.square().sum() + model(x * .5, batch).sum()
        value.backward()
        analytical = rotary.log_offset.grad[0].item()
        with torch.no_grad():
            estimates = []
            for step in (-.001, .001):
                rotary.log_offset[0] = step
                shifted = AttentionBatch.prepare(docs, rotary=rotary)
                estimates.append((model(x, shifted).square().sum() + model(x * .5, shifted).sum()).item())
            numerical = (estimates[1] - estimates[0]) / .002
            self.assertAlmostEqual(analytical, numerical, delta=.002)

    def test_attention_batch_checks(self):
        spec = Transform(Layout(3, 1, 6))
        layer = SelfAttention(self.session, 8, spec, sinks=1)
        x = torch.randn(1, 4, 8)
        multi = AttentionBatch.prepare(Documents([[2, 2]]))
        with self.assertRaises(TypeError):
            AttentionBatch(multi.documents, multi.enabled, Documents([[4]]).visibility(), None)
        with self.assertRaises(ValueError):
            layer(x, multi)
        with self.assertRaises(ValueError):
            layer(x, AttentionBatch.prepare(Documents([[1]])))
        with self.assertRaises(ValueError):
            layer(x, positions=RotaryTable.geometric(6, 64).window(4))
        rotary = replace(spec, rotation=Rotation())
        with self.assertRaises(ValueError):
            SelfAttention(self.session, 8, rotary)(x, multi)
        with self.assertRaises(ValueError):
            layer(x, residual=x[:, :2])
