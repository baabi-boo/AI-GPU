# SPDX-License-Identifier: Apache-2.0
"""Check conversion, factorized tables and row-sparse training."""

import io
import json

import torch
from torch import nn
import torch.nn.functional as F

from aigpu_torch.embedding import (
    Derivatives, Embedding, EmbeddingBag, FrozenEmbedding, Rows, RowWiseAdagrad, convert, evaluate,
)
from aigpu_torch.precision import Recipe
from kernel_case import KernelCase


class Tables(KernelCase):
    def setUp(self):
        super().setUp()
        self.data = torch.randn(13, 7)
        self.tokens = torch.tensor([1, 2, 1, 5, 6, 12, 2, 1])
        self.edges = torch.tensor([0, 3, 3, 7, 8])

    def test_tied_vocabulary(self):
        graph = nn.Module()
        graph.a = nn.Embedding.from_pretrained(self.data, freeze=False, padding_idx=1)
        graph.alias = graph.a
        graph.b = nn.EmbeddingBag(13, 7, mode="sum", include_last_offset=True)
        graph.b.weight = graph.a.weight
        graph.head = nn.Linear(7, 13, bias=False)
        graph.head.weight = graph.a.weight
        previous = graph.a.weight
        graph.b.eval()
        self.assertIs(convert(graph, self.session), graph)
        self.assertIsInstance(graph.a, Embedding)
        self.assertIsInstance(graph.b, EmbeddingBag)
        self.assertIs(graph.a, graph.alias)
        self.assertIs(graph.b.weight, graph.head.weight)
        self.assertIs(graph.a.weight, previous)
        self.assertFalse(graph.b.training)
        self.assertEqual(len(list(graph.parameters())), 1)
        self.assertIs(convert(graph.a, self.session), graph.a)
        reference = self.data.clone().requires_grad_()

        def loss(table, lookup, bag):
            return F.linear(lookup, table).square().sum() + bag.sum()

        expected = loss(reference, F.embedding(self.tokens, reference, 1),
                        F.embedding_bag(self.tokens, reference, self.edges,
                                        mode="sum", include_last_offset=True))
        actual = loss(graph.head.weight, graph.a(self.tokens), graph.b(self.tokens, self.edges))
        actual.backward()
        expected.backward()
        self.check_close(actual, expected)
        self.check_close(previous.grad, reference.grad)

    def test_conversion_rejection_preserves_tree(self):
        good = nn.Embedding(5, 4)
        bad = nn.Embedding(4, 5, dtype=torch.float64)
        tree = nn.ModuleList([good, bad])
        with self.assertRaises(ValueError):
            convert(tree, self.session)
        self.assertIs(tree[0], good)
        self.assertIs(tree[1], bad)
        hook = good.register_forward_hook(lambda *args: None)
        with self.assertRaises(ValueError):
            convert(good, self.session)
        hook.remove()
        good.register_parameter("extra", nn.Parameter(torch.ones(1)))
        with self.assertRaises(ValueError):
            convert(good, self.session)
        for kwargs in (dict(sparse=True, device=self.device), dict(padding_idx=9),
                       dict(max_norm=0.), dict(_weight=self.data, device="cpu")):
            with self.assertRaises(ValueError):
                Embedding(self.session, 5, 4, **kwargs)
        with self.assertRaises(ValueError):
            EmbeddingBag(self.session, 5, 4, mode="lookup")

    def test_pretrained(self):
        for cls in (Embedding, EmbeddingBag):
            layer = cls.from_pretrained(self.session, self.data.to(self.device), padding_idx=-1)
            self.assertFalse(layer.weight.requires_grad)
            self.assertEqual(layer.padding_idx, 12)
            self.assertEqual(list(layer.state_dict()), ["weight"])
            ids = self.tokens.view(2, 4)
            expected = F.embedding(ids, self.data, 12) if cls is Embedding else F.embedding_bag(
                ids, self.data, padding_idx=12)
            self.check_close(layer(ids.to(self.device)), expected)

    def test_frozen_bag(self):
        for mode in ("sum", "mean", "max"):
            for columns in (False, True):
                layer = nn.EmbeddingBag.from_pretrained(
                    self.data.clone(), mode=mode, padding_idx=2, include_last_offset=True)
                packed = FrozenEmbedding.from_embedding(
                    self.session, layer, Recipe("int4"), rank=0 if mode == "max" else 3,
                    column_major=columns).to(self.device)
                if packed.rank:
                    nn.init.uniform_(packed.factors, -1., 1.)
                table = packed.effective_weight().requires_grad_()
                samples = torch.randn_like(self.tokens, dtype=torch.float32, requires_grad=True)
                trial = samples.detach().to(self.device).requires_grad_() if mode == "sum" else None
                expected = F.embedding_bag(
                    self.tokens, table, self.edges, mode=mode, padding_idx=2,
                    per_sample_weights=samples if trial is not None else None, include_last_offset=True)
                actual = packed(self.tokens.to(self.device), self.edges.to(self.device), trial)
                self.check_close(actual, expected)
                self.assertIn("int4", repr(packed))
                if packed.rank:
                    upstream = torch.randn_like(expected)
                    actual.backward(upstream.to(self.device))
                    expected.backward(upstream)
                    self.check_close(packed.factors.grad,
                                     packed.adapter_scale * table.grad @ packed.basis.detach().cpu())
                    self.check_close(packed.basis.grad,
                                     packed.adapter_scale * table.grad.T @ packed.factors.detach().cpu())
                    if trial is not None:
                        self.check_close(trial.grad, samples.grad)
                else:
                    self.assertFalse(actual.requires_grad)

    def test_adapter_sparse_padding(self):
        original = nn.Embedding.from_pretrained(self.data, padding_idx=1)
        layer = FrozenEmbedding.from_embedding(
            self.session, original, Recipe("nvfp4"), rank=4, sparse=True)
        nn.init.normal_(layer.factors)
        table = layer.effective_weight().requires_grad_()
        expected = F.embedding(self.tokens, table, 1)
        actual = layer(self.tokens)
        self.check_close(actual, expected)
        expected.sum().backward()
        actual.sum().backward()
        self.assertTrue(layer.factors.grad.is_sparse)
        self.check_close(layer.factors.grad.to_dense(), .25 * table.grad @ layer.basis)
        self.check_close(layer.basis.grad, .25 * table.grad.T @ layer.factors)
        layer.zero_grad()
        layer(self.tokens[:0]).sum().backward()
        self.assertEqual(layer.factors.grad._nnz(), 0)
        self.assertEqual(layer.basis.grad.count_nonzero(), 0)

    def test_frozen_state_owns_bytes(self):
        layer = FrozenEmbedding.from_embedding(
            self.session, nn.Embedding.from_pretrained(self.data), Recipe("mxe3m2"), rank=1)
        nn.init.normal_(layer.factors)
        expected = layer(self.tokens)
        buf = io.BytesIO()
        torch.save(layer.state_dict(), buf)
        buf.seek(0)
        state = torch.load(buf, weights_only=True)
        copied = layer.weight_plane()
        self.assertEqual(layer.packed_bytes, copied.nbytes)
        clone = FrozenEmbedding(self.session, copied, rank=1)
        copied.payload.zero_()
        clone.load_state_dict(state)
        self.check_close(expected, clone(self.tokens))
        extra = state["_extra_state"]
        extra["config"]["rank"] = True
        with self.assertRaises(ValueError):
            clone.set_extra_state(extra)
        extra["config"]["rank"] = 1
        extra["weight"]["payload"].zero_()
        self.check_close(expected, clone(self.tokens))
        with self.assertRaises(ValueError):
            FrozenEmbedding(self.session, layer.weight_plane(), rank=1, mode="max")
        with self.assertRaises(ValueError):
            FrozenEmbedding(self.session, layer.weight_plane(), sparse=True)
        with self.assertRaises(ValueError):
            FrozenEmbedding.from_embedding(self.session, nn.Embedding(4, 5, max_norm=3.), Recipe())

    def test_rows(self):
        values = self.data[:4]
        rows = Rows.sorted(13, torch.tensor([8, 4, 3, 1]), values)
        self.assertEqual(rows.count, 4)
        self.assertEqual(rows.density, 4 / 13)
        self.assertEqual(rows.nbytes, 4 * (8 + 7 * 4))
        wanted = torch.zeros_like(self.data)
        wanted[[8, 4, 3, 1]] = values
        self.check_close(rows.dense(), wanted)
        self.check_close(rows.sparse().to_dense(), wanted)
        for first, end in ((0, 1), (1, 8), (2, 13), (8, 9)):
            piece = rows.partition(first, end)
            self.check_close(piece.dense(), wanted[first:end])
        more = Rows(13, torch.tensor([0, 1, 9]), self.data[:3])
        for device in ("cpu", self.device):
            x = rows.to(device)
            y = more.to(device, torch.bfloat16)
            combined = Rows.combine([x.scaled(-2.), y], mean=True)
            target = (-2. * wanted + more.dense().bfloat16().float()) / 2
            self.check_close(combined.dense(), target)
            weight = self.data.clone().to(device)
            x.replace_(weight)
            z = self.data.clone()
            z[x.indices.cpu()] = x.values.cpu()
            combined.add_(weight, alpha=-.25)
            self.check_close(weight, z - .25 * target)
        overlap = Rows(13, torch.tensor([1, 2, 3]), self.data[:3])
        before = overlap.values.clone()
        overlap.replace_(self.data)
        self.check_close(self.data[1:4], before)

    def test_rows_rejections(self):
        ids = torch.tensor([0, 1, 2])
        for bad in (ids.flip(0), ids + 12, ids - 2, ids.int(), ids * 0):
            with self.assertRaises(ValueError):
                Rows(13, bad, self.data[:3])
        update = Rows(13, ids, self.data[:3].clone())
        with self.assertRaises(ValueError):
            update.replace_(self.data[0].expand(13, 7))
        ids[0] = -1
        with self.assertRaises(ValueError):
            update.dense()
        ids[0] = 0
        update.values[1, 1] = 1e8
        dst = self.data.half()
        with self.assertRaises(FloatingPointError):
            update.add_(dst)
        self.assertTrue(torch.equal(dst, self.data.half()))
        with self.assertRaises(ValueError):
            Rows.combine([])
        with self.assertRaises(ValueError):
            Rows.from_sparse(self.data.to_sparse())

    def test_coalesced_adagrad(self):
        weight = nn.Parameter(self.data.clone())
        opt = RowWiseAdagrad(weight, lr=.25, lr_decay=.5, initial_accumulator=.25,
                             max_grad_norm=1.25, eps=.125)
        self.assertEqual(opt.state_bytes, 13 * 4)
        self.assertEqual(opt.step().rows, 0)
        oracle = self.data.clone()
        moments = torch.full((13,), .25)
        for step in range(5):
            if step == 3:
                state = opt.state_dict()
                opt = RowWiseAdagrad(weight)
                opt.load_state_dict(state)
                state["accumulator"].zero_()
                opt.lr = .5
            values = torch.randn(self.tokens.numel(), 7)
            sparse = torch.sparse_coo_tensor(self.tokens[None], values, self.data.shape)
            dense = torch.zeros_like(self.data).index_add_(0, self.tokens, values)
            scale = min(1., 1.25 / dense.norm().item())
            dense.mul_(scale)
            moments.add_(dense.square().mean(dim=1))
            lr = (.25 if step < 3 else .5) / (1. + step * .5)
            oracle.sub_(lr * dense / (moments.sqrt()[:, None] + .125))
            weight.grad = sparse
            report = opt.step()
            self.assertEqual(report.rows, len(self.tokens.unique()))
            self.assertAlmostEqual(report.learning_rate, lr)
            self.assertAlmostEqual(report.clip_factor, scale, places=6)
            self.assertEqual(json.loads(json.dumps(report.as_record()))["step"], step + 1)
            self.check_close(weight, oracle)
            self.check_close(opt.accumulator(), moments)
            opt.zero_grad(set_to_none=bool(step % 2))
            self.assertEqual(opt.step().step, step + 1)

    def test_coalesce_in_wide_precision(self):
        for parts in ([2048., 1.], [65504., 65504.]):
            values = torch.tensor(parts, dtype=torch.half).view(2, 1)
            gradient = torch.sparse_coo_tensor([[0, 0]], values, (2, 1))
            opt = RowWiseAdagrad(torch.ones(2, 1))
            report = opt.step(gradient)
            self.assertEqual(report.gradient_norm, sum(parts))
            self.check_close(opt.accumulator(), torch.tensor([sum(parts) ** 2, 0.]), atol=0, rtol=0)
            self.assertEqual(report.rows, 1)
            self.assertFalse(gradient.is_coalesced())

    def test_explicit_accumulation(self):
        weight = self.data.to(self.device)
        opt = RowWiseAdagrad(weight, eps=1e-5)
        pieces = []
        for segment in self.tokens.to(self.device).split(3):
            values = torch.ones(len(segment), 7, device=self.device)
            result = evaluate(self.session, segment, weight, padding_idx=1, upstream=values,
                              derivatives=Derivatives(table=True, sparse=True))
            pieces.append(result.table_gradient)
        report = opt.step(Rows.combine(pieces))
        self.assertEqual(report.rows, 4)
        ref = self.data.clone()
        ref[[2, 5, 6, 12]] -= opt.lr
        self.check_close(weight, ref)
        self.check_close(opt.accumulator(1, 3), torch.tensor([0., 4.]))

    def test_failed_step_is_atomic(self):
        weight = self.data.half()
        opt = RowWiseAdagrad(weight, lr=1e6, initial_accumulator=.5)
        rows = Rows(13, torch.tensor([2]), self.data[:1].clone())
        with self.assertRaises(FloatingPointError):
            opt.step(rows)
        rows.values.fill_(1e30)
        with self.assertRaises(FloatingPointError):
            opt.step(rows)
        rows.values.fill_(float("inf"))
        with self.assertRaises(FloatingPointError):
            opt.step(rows)
        with self.assertRaises(ValueError):
            opt.step(self.data)
        with self.assertRaises(ValueError):
            opt.load_state_dict(dict(opt.state_dict(), step=True))
        with self.assertRaises(ValueError):
            opt.load_state_dict(dict(opt.state_dict(), accumulator=torch.zeros(13)))
        with self.assertRaises(ValueError):
            opt.load_state_dict(dict(opt.state_dict(), accumulator=torch.ones(13)))
        self.assertEqual(opt.steps, 0)
        self.assertTrue(torch.equal(weight, self.data.half()))
        self.assertTrue(torch.equal(opt.accumulator(), torch.full((13,), .5)))
