# SPDX-License-Identifier: Apache-2.0
"""Check B2 vocabulary calls against independent CPU PyTorch expressions."""

from dataclasses import replace
import json

import torch
import torch.nn.functional as F

from kernel_case import KernelCase, LIBRARY
from aigpu_torch.embedding import (
    Derivatives, Renorm, Rows, embedding, embedding_bag, estimate, evaluate, renorm_,
)
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.precision import FORMATS, Recipe, encode


def segments(ids, weight, edges, mode, pad=None, samples=None):
    outputs = []
    sources = []
    for begin, end in zip(edges[:-1], edges[1:], strict=True):
        positions = torch.tensor([j for j in range(begin, end) if ids[j].item() != pad], dtype=torch.long)
        if not positions.numel():
            outputs.append(weight.new_zeros(weight.size(1)))
            sources.append(torch.full((weight.size(1),), -1, dtype=torch.long))
            continue
        selected = weight[ids[positions]]
        if samples is not None:
            selected = selected * samples[positions, None]
        if mode == "max":
            value, where = selected.max(dim=0)
            sources.append(positions[where])
        elif mode == "mean":
            value = selected.mean(dim=0)
        else:
            value = selected.sum(dim=0)
        outputs.append(value)
    return torch.stack(outputs), torch.stack(sources) if mode == "max" else None


class Vocabulary(KernelCase):
    def setUp(self):
        super().setUp()
        self.words = torch.tensor([0, 6, 3, 3, 3, 7, 4, 2, 6, 1, 2, 2])
        self.ends = [0, 0, 2, 5, 7, 11, 12]
        self.weight = torch.randn(9, 35)
        self.weight[6, 1::2] = self.weight[0, 1::2]

    def test_lookup_backward(self):
        for ids in (self.words, self.words.view(2, 2, 3).transpose(0, 2),
                    self.words[2], self.words[:0].view(2, 0)):
            for freq in (True, False):
                options = dict(padding_idx=-6, scale_grad_by_freq=freq)
                table = self.weight.T.contiguous().T.detach().requires_grad_()
                self.compare(dict(t=table, i=ids),
                             lambda t, i: F.embedding(i, t, **options),
                             lambda t, i: embedding(self.session, i, t, **options))

    def test_bag_and_winners(self):
        x = self.weight
        for mode in ("sum", "mean", "max"):
            for dtype in (torch.int32, torch.int64):
                ids = self.words.to(dtype)
                t = x.clone().requires_grad_()
                ref, winners = segments(ids, t, self.ends, mode, 3)
                incoming = torch.randn_like(ref)
                ref.backward(incoming)
                for end in (True, False):
                    offsets = torch.tensor(self.ends if end else self.ends[:-1], dtype=dtype)
                    operands = ids.to(self.device), x.to(self.device), offsets.to(self.device)
                    options = dict(padding_idx=3, include_last_offset=end, mode=mode)
                    result = evaluate(self.session, *operands, **options, winners=mode == "max",
                                      upstream=incoming.to(self.device),
                                      derivatives=Derivatives(table=True, sparse=True))
                    self.assertEqual(result.report.empty_bags, 2)
                    self.assertEqual(result.report.active, 9)
                    self.assertEqual(result.report.touched, 7)
                    self.assertEqual(result.report.unique, 6)
                    self.check_close(result.output, ref)
                    self.check_close(result.table_gradient.dense(), t.grad)
                    if mode == "max":
                        self.same_data(result.winners, winners, index=1)
                    else:
                        self.assertIsNone(result.winners)
                    self.assertIsNone(result.updates)
                    self.assertEqual(result.report.footprint,
                                     estimate(self.session, *operands, **options, winners=mode == "max",
                                              derivatives=Derivatives(table=True, sparse=True)))
                    json.dumps(result.report.as_record())

    def test_fixed_width_bags(self):
        ids = self.words.view(3, 4)
        samples = torch.randn_like(ids, dtype=torch.float32, requires_grad=True)
        for mode in ("sum", "mean", "max"):
            args = dict(t=self.weight.clone().requires_grad_(), i=ids)
            if mode == "sum":
                args["s"] = samples
            self.compare(
                args,
                lambda t, i, s=None: F.embedding_bag(i, t, mode=mode, padding_idx=3, per_sample_weights=s),
                lambda t, i, s=None: embedding_bag(self.session, i, t, mode=mode, padding_idx=3,
                                                     per_sample_weights=s))
        empty = torch.empty(4, 0, dtype=torch.long)
        self.check_close(embedding_bag(self.session, empty, self.weight), torch.zeros(4, 35))

    def test_weighted_sample_and_frequency(self):
        ids = self.words
        t = self.weight.clone().requires_grad_()
        samples = torch.linspace(-1., 2., 12).requires_grad_()
        expected, _ = segments(ids, t, self.ends, "sum", 3, samples)
        upstream = torch.randn_like(expected)
        expected.backward(upstream)
        expected_table = t.grad / ids.bincount(minlength=9).clamp_min(1)[:, None]
        table = self.weight.to(self.device).requires_grad_()
        local = samples.detach().to(self.device).requires_grad_()
        out = embedding_bag(self.session, ids.to(self.device), table,
                            torch.tensor(self.ends[:-1], device=self.device),
                            mode="sum", padding_idx=3, scale_grad_by_freq=True, per_sample_weights=local)
        out.backward(upstream.to(self.device))
        self.check_close(out, expected)
        self.check_close(table.grad, expected_table)
        self.check_close(local.grad, samples.grad)
        self.assertEqual(self.session.calls()[-1].gradients, ("table", "samples"))

    def test_packed(self):
        for device in ("cpu", self.device):
            for fmt in FORMATS:
                data = encode(self.session, self.weight, Recipe(fmt), columns=True, restore=False)
                for plane in (data.rows, data.columns):
                    with self.subTest(device=device, format=fmt, columns=plane.column_major):
                        x = plane.dequantize()
                        source = self.words.to(device)
                        self.check_close(embedding(self.session, source, plane), x[self.words])
                        samples = torch.randn(self.words.shape, requires_grad=True)
                        expected, _ = segments(self.words, x, self.ends, "sum", 3, samples)
                        local = samples.detach().to(device, copy=True).requires_grad_()
                        y = embedding_bag(self.session, source, plane, torch.tensor(self.ends, device=device),
                                          per_sample_weights=local, include_last_offset=True, mode="sum",
                                          padding_idx=3)
                        self.check_close(y, expected)
                        y.sum().backward()
                        expected.sum().backward()
                        self.check_close(local.grad, samples.grad)
                        self.assertEqual(self.session.calls()[-1].gradients, ("samples",))

    def test_clipping(self):
        for order in (1., 2., 3.5, float("inf")):
            for max_norm in (2., 2000.):
                ids = self.words
                table = self.weight.clone()
                expected = F.embedding(ids, table, padding_idx=2, max_norm=max_norm, norm_type=order)
                raw = evaluate(self.session, ids, self.weight, padding_idx=2, renorm=Renorm(max_norm, order))
                self.assertEqual(raw.updates.count, raw.report.touched)
                self.check_close(raw.output, expected)
                restored = self.weight.clone()
                raw.updates.replace_(restored)
                self.check_close(restored, table)
                local = self.weight.to(self.device)
                report = renorm_(self.session, ids.to(self.device), local, max_norm, order)
                self.check_close(local, table)
                self.assertEqual(report.clipped, raw.report.clipped)
                self.assertEqual(report.peak_norm, raw.report.peak_norm)
                self.assertEqual(self.session.calls()[-1].gradients, ())

    def test_two_clipped_forwards_before_backward(self):
        local = self.weight.to(self.device).requires_grad_()
        ids = self.words.to(self.device)
        options = dict(mode="sum", padding_idx=3, max_norm=.8)
        samples = torch.randn_like(ids, dtype=torch.float32, requires_grad=True)
        actual = embedding_bag(self.session, ids.view(3, 4), local, **options,
                               per_sample_weights=samples.view(3, 4))
        first = local.detach().cpu().clone()
        embedding(self.session, ids, local, max_norm=.1)
        actual.sum().backward()
        self.check_close(samples.grad, first[self.words].sum(1).masked_fill(self.words == 3, 0.))
        self.assertTrue(bool((local.detach().cpu()[self.words].norm(dim=1) < .101).all()))

    def test_low_precision_and_empty(self):
        for dtype in (torch.float16, torch.bfloat16):
            t = self.weight.to(self.device, dtype).requires_grad_()
            ids = self.words.to(self.device)
            y = embedding(self.session, ids, t)
            self.assertEqual(y.dtype, dtype)
            self.same_data(y, self.weight.to(dtype)[self.words], index=1)
            y.sum().backward()
            ref = self.words.bincount(minlength=9).to(dtype)[:, None].expand(9, 35)
            self.same_data(t.grad, ref, index=1)
        z = self.words[:0]
        for sparse in (True, False):
            job = evaluate(self.session, z, self.weight, upstream=torch.empty(0, 35),
                           derivatives=Derivatives(table=True, sparse=sparse), renorm=Renorm(2.))
            self.assertEqual(job.report.touched, 0)
            self.assertEqual(job.updates.count, 0)
            grad = job.table_gradient.dense() if sparse else job.table_gradient
            self.assertFalse(grad.any())

    def test_sparse_autograd(self):
        for ids in (self.words, self.words[:0], self.words[2:5]):
            t = self.weight.clone().requires_grad_()
            embedding(self.session, ids, t, padding_idx=3, sparse=True).sum().backward()
            self.assertEqual(t.grad.layout, torch.sparse_coo)
            rows = Rows.from_sparse(t.grad)
            ref = ids[ids != 3].bincount(minlength=9).float()[:, None].expand(9, 35)
            self.check_close(rows.dense(), ref)
            self.check_close(rows.sparse().to_dense(), ref)

    def test_mutation(self):
        w = self.weight.clone().requires_grad_()
        y = embedding(self.session, self.words, w)
        with torch.no_grad():
            w[1].fill_(0.)
        with self.assertRaisesRegex(RuntimeError, "modified"):
            y.sum().backward()
        plane = encode(self.session, self.weight, Recipe("nvfp4")).rows
        samples = torch.ones(3, 4, requires_grad=True)
        out = embedding_bag(self.session, self.words.view(3, 4), plane, per_sample_weights=samples, mode="sum")
        plane.payload.zero_()
        with self.assertRaisesRegex(RuntimeError, "modified"):
            out.sum().backward()

    def test_invalid_inputs(self):
        i, w = self.words, self.weight
        for indices in (torch.tensor([-1]), torch.tensor([9]), torch.tensor([2 ** 32])):
            with self.assertRaises(IndexError):
                embedding(self.session, indices, w)
        for edges in ([1, 3], [0, 8, 5], [0, 13], [0, 1 << 32], []):
            with self.assertRaises(ValueError):
                embedding_bag(self.session, i, w, torch.tensor(edges, dtype=torch.long))
        for kwargs in (dict(mode="none"), dict(padding_idx=9), dict(include_last_offset=True),
                       dict(max_norm=-1.), dict(scale_grad_by_freq=1),
                       dict(per_sample_weights=torch.ones_like(i))):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                embedding_bag(self.session, i, w, torch.tensor([0]), **kwargs)
        with self.assertRaises(ValueError):
            embedding(self.session, i.int().float(), w)
        with self.assertRaises(ValueError):
            embedding(self.session, i.to(self.device), w)
        with self.assertRaises(ValueError):
            evaluate(self.session, i, w, winners=True)
        with self.assertRaises(ValueError):
            evaluate(self.session, i, w, derivatives=Derivatives(table=True))
        with self.assertRaises(ValueError):
            Derivatives(by_frequency=True)
        with self.assertRaises(ValueError):
            Renorm(1., .9)
        self.assertFalse(self.weight.isnan().any())

    def test_budget_and_faults(self):
        i, w = self.words, self.weight
        info = estimate(self.session, i, w)
        before = self.session.stats()["attempted"]
        result = evaluate(self.session, i, w)
        self.assertEqual(self.session.stats()["attempted"], before + 1)
        self.assertEqual(info, result.report.footprint)
        with Session(LIBRARY, budget=Budget(staging_bytes=info.staging - 1)) as tiny:
            with self.assertRaises(ResourceError):
                embedding(tiny, i, w)
            self.assertEqual(tiny.stats()["attempted"], 0)
        table = w.clone()
        table[3, 0] = torch.inf
        with self.assertRaises(KernelError):
            embedding(self.session, i, table)
        self.assertFalse(self.session.calls()[-1].success)
        plane = encode(self.session, w, Recipe("mxe4m3fn")).rows
        plane.scales[0, 0] = 255
        with self.assertRaises(KernelError):
            embedding(self.session, i, plane)
        q = replace(plane, payload=plane.payload.clone())
        q.payload.resize_(2)
        with self.assertRaises(ValueError):
            embedding(self.session, i, q)
