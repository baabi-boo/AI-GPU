# SPDX-License-Identifier: Apache-2.0
"""Recurrent layers, terminal-state adjoints and sequence metadata regressions."""

from __future__ import annotations

from dataclasses import replace
from unittest import mock
import warnings

import torch
from torch import nn
from torch.nn.utils.rnn import PackedSequence, pack_padded_sequence

from aigpu_torch.kernels import Budget, ResourceError, Session
from aigpu_torch.recurrent import CELLS, DIRECTIONS, Chunks, Recurrence, Recurrent, reset_boundaries

from kernel_case import KernelCase
from recurrent_roundtrip import operands, reference, run


def flatten(result):
    return torch.cat([v.flatten() for v in result if v is not None])


def training(outputs, source, params):
    losses = tuple(t for t in outputs if t is not None)
    return torch.autograd.grad(losses, params, source)


class Operators(KernelCase):
    def compare_scan(self, spec, args, chunks=None):
        def evaluate(**values):
            if chunks is None:
                return flatten(spec(self.session, **values))
            return flatten(chunks(self.session, spec, **values))
        self.compare(args, lambda **v: flatten(reference(spec, **v)), evaluate)

    def test_all_cells(self):
        for cell in CELLS:
            for direction in DIRECTIONS:
                with self.subTest(cell=cell, direction=direction):
                    spec = Recurrence(cell, direction)
                    if spec.has_cell:
                        spec = replace(spec, cell_clip=.35, forget_bias=.35, projection_clip=.4)
                    self.compare_scan(spec, operands(spec, projection=2 if spec.has_cell else 0))

    def test_paired_derivatives(self):
        run(self.session)

    def test_recurrent_without_bias(self):
        spec = Recurrence("coupled", "both", final=False, recompute=True)
        args = operands(spec)
        self.compare_scan(spec, {k: args[k] for k in ("input", "wi", "wh")})

    def test_individual_derivatives(self):
        spec = Recurrence("lstm", "both", recompute=True)
        data = operands(spec, projection=2)
        for name, value in data.items():
            if not value.requires_grad:
                continue
            with self.subTest(key=name):
                args = {key: item.detach().requires_grad_(key == name) for key, item in data.items()}
                estimate = spec.estimate(self.session, **args)
                self.compare_scan(spec, args)
                self.assertEqual(self.session.calls()[-1].footprint, estimate)

    def test_disabled_resets(self):
        spec = Recurrence("lstm", "both", recompute=True)
        args = operands(spec)
        args["enabled"].zero_()
        args["reset"].fill_(True)
        result = spec(self.session, **args)
        self.assertEqual(result.output.count_nonzero().item(), 0)
        self.check_close(result.final, args["initial"])
        result.final.sum().backward()
        self.check_close(args["initial"].grad, torch.ones_like(args["initial"]))
        self.assertEqual(args["input"].grad.count_nonzero().item(), 0)

    def test_final_without_output_upstream(self):
        spec = Recurrence("gru", "reverse")
        args = operands(spec)
        output = spec(self.session, **args)
        expected = reference(spec, **args)
        g = torch.randn_like(expected.final)
        leaf = tuple(t for t in args.values() if t.requires_grad)
        torch.testing.assert_close(torch.autograd.grad(output.final, leaf, g),
                                   torch.autograd.grad(expected.final, leaf, g), atol=2.e-6, rtol=1.e-5)

    def test_clipping_at_boundary(self):
        spec = Recurrence("lstm", projection_clip=.5)
        args = operands(spec, projection=1)
        with torch.no_grad():
            args["enabled"].fill_(True)
            args["projection"].zero_()
            args["projection_bias"].fill_(.5)
        output = spec(self.session, **args)
        output.output.sum().backward()
        self.assertEqual(args["projection_bias"].grad.item(), 0.)

    def test_invalid_spec(self):
        for args in (dict(cell="unknown"), dict(direction="left"), dict(final=1),
                     dict(cell="relu", cell_clip=1.), dict(cell_clip=-.1), dict(recompute=None)):
            with self.subTest(spec=args), self.assertRaises(ValueError):
                Recurrence(**args)

    def test_shapes_and_version(self):
        spec = Recurrence("gru")
        args = operands(spec)
        with self.assertRaises(ValueError):
            spec(self.session, **args, projection=torch.randn(1, 2, 3))
        with self.assertRaises(ValueError):
            spec(self.session, **(args | {"wh": args["wh"][:, :2]}))
        result = spec(self.session, **args)
        args["reset"].fill_(False)
        with self.assertRaisesRegex(RuntimeError, "modified"):
            result.output.sum().backward()

    def test_chunk_assembly_all_directions(self):
        for cell in CELLS:
            for direction in DIRECTIONS:
                with self.subTest(cell=cell, direction=direction):
                    spec = Recurrence(cell, direction)
                    args = operands(spec, projection=2 if spec.has_cell else 0)
                    method = Chunks(max_tokens=2)
                    plan = method.estimate(self.session, spec, **args)
                    self.assertEqual(plan.calls, 3 * spec.directions)
                    self.assertEqual(sum(w.tokens for w in plan.windows()), 5 * spec.directions)
                    self.compare_scan(spec, args, method)
                    for call in self.session.calls()[-2*plan.calls:]:
                        self.assertLessEqual(call.footprint.staging, plan.peak_staging)

    def test_chunk_carry_without_initial(self):
        spec = Recurrence("lstm", "both", final=False, recompute=True)
        data = operands(spec, projection=1)
        del data["initial"]
        self.compare_scan(spec, data, Chunks(max_tokens=1))
        data["input"] = data["input"].detach()
        self.compare_scan(spec, data, Chunks(max_tokens=2))

    def test_chunk_gradient_subset(self):
        spec = Recurrence("lstm", "both")
        args = {k: v.detach().requires_grad_(k == "initial") for k, v in operands(spec).items()}
        self.compare_scan(spec, args, Chunks(max_tokens=2))

    def test_budget(self):
        spec = Recurrence("gru", "both")
        args = operands(spec, tokens=10)
        plan = Chunks(max_tokens=2, allow_recompute=False).estimate(self.session, spec, **args)
        with Session(self.session.library, budget=Budget(staging_bytes=plan.peak_staging)) as session:
            with self.assertRaises(ResourceError):
                spec.estimate(session, **args)
            with self.assertRaises(ResourceError):
                Chunks(max_calls=1)(session, spec, **args)
            self.assertEqual(session.stats()["attempted"], 0)
            result = Chunks()(session, spec, **args)
            flatten(result).sum().backward()
            self.check_close(flatten(result), flatten(reference(spec, **args)))

    def test_enabled_reduced_precision(self):
        op = Recurrence("gru_before", "both")
        args = operands(op)
        for name, item in args.items():
            if item.requires_grad:
                args[name] = item.detach().bfloat16().requires_grad_()
        whole = op(self.session, **args)
        sliced = Chunks(max_tokens=3)(self.session, op, **args)
        self.check_close(flatten(whole), flatten(sliced))
        grad = [torch.randn_like(t) for t in whole]
        params = tuple(t for t in args.values() if t.requires_grad)
        torch.testing.assert_close(training(whole, grad, params), training(sliced, grad, params),
                                   atol=.01, rtol=.01)


class Layers(KernelCase):
    def compare_layer(self, original, *, tokens=5, chunk=None, packed=False, single=False):
        old_rng = torch.get_rng_state()
        layer = Recurrent.from_torch(self.session, original, chunks=chunk)
        self.assertTrue(torch.equal(old_rng, torch.get_rng_state()))
        self.assertEqual(set(original.state_dict()), set(layer.state_dict()))
        batch = 3
        shape = ((tokens,) if single else (batch, tokens) if original.batch_first else (tokens, batch))
        x = torch.randn(*shape, original.input_size, requires_grad=True)
        state = layer.zeros(None if single else batch)
        components = state if isinstance(state, tuple) else (state,)
        for part in components:
            part.normal_().requires_grad_()
        data = x
        if packed:
            data = pack_padded_sequence(x, torch.tensor([2, tokens, 2]), batch_first=original.batch_first,
                                        enforce_sorted=False)
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", "LSTM with projections is not supported with oneDNN", UserWarning)
            want, target = original(data, state)
        observed, terminal = layer(data, state)
        torch.testing.assert_close(terminal, target, atol=2.e-6, rtol=1.e-5)
        if packed:
            self.assertIsInstance(observed, PackedSequence)
            for item in ("batch_sizes", "sorted_indices", "unsorted_indices"):
                torch.testing.assert_close(getattr(observed, item), getattr(want, item))
            want, observed = want.data, observed.data
        self.check_close(observed, want)
        expected = (want, *target) if isinstance(target, tuple) else (want, target)
        result = (observed, *terminal) if isinstance(terminal, tuple) else (observed, terminal)
        dy = tuple(torch.randn_like(v) for v in expected)
        inputs = (x, *components)
        params = tuple(original.named_parameters())
        baseline = torch.autograd.grad(expected, (*inputs, *(v for _, v in params)), dy, retain_graph=True)
        actual = torch.autograd.grad(result, (*inputs, *(layer.get_parameter(k) for k, _ in params)), dy)
        torch.testing.assert_close(actual, baseline, atol=2.e-5, rtol=5.e-5)

    def test_multilayer_batched(self):
        for factory in (nn.RNN, nn.GRU, nn.LSTM):
            with self.subTest(cell=factory):
                self.compare_layer(factory(4, 3, num_layers=2, batch_first=True, bidirectional=True))

    def test_projected_reverse(self):
        self.compare_layer(nn.LSTM(3, 4, num_layers=2, proj_size=2, bidirectional=True),
                           chunk=Chunks(max_tokens=3))

    def test_unbatched(self):
        self.compare_layer(nn.RNN(4, 3, nonlinearity="relu", bias=False), single=True)
        self.compare_layer(nn.LSTM(3, 3, batch_first=True, bidirectional=True), single=True)

    def test_packed_unsorted(self):
        for factory in (nn.RNN, nn.GRU, nn.LSTM):
            with self.subTest(cell=factory):
                self.compare_layer(factory(4, 3, num_layers=2, bidirectional=True), packed=True,
                                   chunk=Chunks(max_tokens=2))

    def test_zero_lengths(self):
        model = Recurrent(self.session, 4, 5, num_layers=2, spec=Recurrence("lstm", "both"))
        x = torch.randn(6, 3, 4)
        state = model.zeros(3)
        for part in state:
            part.normal_()
        y, (h, c) = model(x, state, lengths=torch.tensor([3, 0, 6]))
        self.assertEqual(y[:, 1].count_nonzero().item(), 0)
        self.check_close(h[:, 1], state[0][:, 1])
        self.check_close(c[:, 1], state[1][:, 1])

    def test_chunked_coupled_dropout(self):
        layer = Recurrent(self.session, 4, 5, spec=Recurrence("coupled", "both", forget_bias=.2),
                          projection=3, projection_bias=True, peephole=True, num_layers=3,
                          batch_first=True, dropout=.3, chunks=Chunks(max_tokens=2))
        enabled, reset = reset_boundaries(torch.tensor([[1, 1, -1, 2], [0, 0, 0, -1]]), direction="both")
        x = torch.randn(2, 4, 4, requires_grad=True)
        masks = layer.sample(2, 4, locked=True)
        self.assertEqual(masks.masks[0].stride(1), 0)
        result, (h, c) = layer(x, reset=reset, enabled=enabled, masks=masks)
        y, _ = layer(x, reset=reset, enabled=enabled, masks=masks)
        self.check_close(result, y, atol=0., rtol=0.)
        (result.sum() + c.sum() + h.sum()).backward()
        for value in layer.parameters():
            self.assertIsNotNone(value.grad)
        layer.eval()
        with self.assertRaisesRegex(ValueError, "disabled"):
            layer(x, masks=masks)

    def test_document_resets(self):
        docs = torch.tensor([[1, 1, 3, -1, 3]])
        enabled, marks = reset_boundaries(docs, direction="both")
        self.assertEqual(enabled.tolist(), [[True, True, True, False, True]])
        self.assertEqual(marks[0, 0].tolist(), [True, False, True, False, True])
        self.assertEqual(marks[1, 0].tolist(), [False, True, True, False, True])
        layer = Recurrent(self.session, 2, 2, spec=Recurrence("gru", "both"), batch_first=True)
        values = torch.randn(1, 5, 2)
        whole, _ = layer(values, enabled=enabled, reset=marks)
        for piece in (slice(0, 2), slice(2, 3), slice(4, 5)):
            self.check_close(whole[:, piece], layer(values[:, piece])[0])

    def test_ties_and_sharing(self):
        source = nn.GRU(3, 3)
        source.weight_hh_l0 = source.weight_ih_l0
        with self.assertRaisesRegex(ValueError, "tied"):
            Recurrent.from_torch(self.session, source)
        shared = Recurrent.from_torch(self.session, source, share=True)
        self.assertIs(shared.weight_ih_l0, source.weight_ih_l0)
        self.assertIs(shared.weight_hh_l0, source.weight_ih_l0)
        y = torch.randn(4, 1, 3)
        self.check_close(source(y)[0], shared(y)[0])

    def test_shapes_and_budget(self):
        model = Recurrent(self.session, 3, 5, max_tokens=8)
        data = torch.rand(4, 2, 3)
        with self.assertRaisesRegex(ValueError, "length outside"):
            model(data, lengths=torch.tensor([5, 1]))
        with self.assertRaisesRegex(ValueError, "hidden shape"):
            model(data, (torch.zeros(2, 2, 5), torch.zeros(1, 2, 5)))
        with self.assertRaisesRegex(ValueError, "budget"):
            model(torch.rand(5, 2, 3))
        with self.assertRaisesRegex(ValueError, "budget"):
            model(pack_padded_sequence(torch.rand(5, 2, 3), [5, 2]))
        self.assertEqual(self.session.stats()["attempted"], 0)

    def test_frozen_and_device(self):
        layer = nn.GRU(2, 3, bidirectional=True).requires_grad_(False).eval()
        bound = Recurrent.from_torch(self.session, layer).to(self.device)
        data = torch.randn(5, 2, 2)
        y, h = bound(data.to(self.device))
        want, state = layer(data)
        self.check_close(y, want)
        self.check_close(h, state)
        self.assertFalse(y.requires_grad)
        self.assertFalse(bound.training)

    def test_malformed_packing(self):
        model = Recurrent(self.session, 3, 4)
        data = torch.rand(5, 3)
        bad = (PackedSequence(data, torch.tensor([2, 3])),
               PackedSequence(data, torch.tensor([2, 2])),
               PackedSequence(data, torch.tensor([2, 2, 1]),
                              torch.tensor([1, 0]), torch.tensor([0, 1])))
        for sequence in bad:
            with self.subTest(sequence=sequence.batch_sizes), self.assertRaises(ValueError):
                model(sequence)
        self.assertEqual(self.session.stats()["attempted"], 0)

    def test_reject_packed_expansion_before_materialization(self):
        layer = Recurrent(self.session, 3, 4, max_tokens=8)
        values = torch.zeros(1, 3)
        sizes = torch.ones(1, dtype=torch.long)
        cases = (
            (PackedSequence(values.expand(9, 3), sizes.expand(9)), "budget"),
            (PackedSequence(values, sizes.expand(9)), "time steps"),
            (PackedSequence(values[:, :1].expand(1, 19), sizes), "width"),
        )
        with mock.patch.object(torch.Tensor, "tolist", side_effect=AssertionError), \
                mock.patch.object(torch.Tensor, "new_zeros", side_effect=AssertionError):
            for packed, reason in cases:
                with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                    layer(packed)
        self.assertEqual(self.session.stats()["attempted"], 0)
