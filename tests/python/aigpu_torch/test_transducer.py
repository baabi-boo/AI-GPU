# SPDX-License-Identifier: Apache-2.0
"""Direct lattices and fused joint training vs exhaustive monotone paths."""

import unittest

import torch
from torch.nn import functional as F

from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.speech import Transcript
from aigpu_torch.speech.transducer import Edges, Joiner, Transducer, replay_stride
from kernel_case import KernelCase, LIBRARY
from transducer_roundtrip import operands, reference, run


class Replay(unittest.TestCase):
    def test_stride(self):
        for t in range(1, 1300):
            def cost(k):
                return (t + k - 1) // k + max(2, k)
            self.assertEqual(replay_stride(t), min(range(1, t + 1), key=cost))

    def test_invalid_scalars(self):
        for options in (dict(delay=-.01), dict(stride=0), dict(zero_infinity=1),
                        dict(scale=2., kind="log_probs"), dict(blank=True), dict(reduction="total")):
            with self.assertRaises((ValueError, TypeError)):
                Transducer(**options)

    def test_central_windows(self):
        prob = torch.tensor([[[.125, 0., 0.], [.75, .5, 0.], [.125, .5, 0.]]])
        edges = Edges(torch.tensor(0.), torch.zeros_like(prob), prob)
        self.assertEqual(edges.emission_times().tolist(), [[1., 1.5]])
        self.assertEqual([x.tolist() for x in edges.emission_windows(1.)], [[[0, 1]], [[3, 3]]])
        self.assertEqual([x.tolist() for x in edges.emission_windows(.75)], [[[1, 1]], [[2, 3]]])
        self.assertEqual([x.tolist() for x in edges.emission_windows(1e-30)], [[[1, 1]], [[2, 3]]])
        for coverage in (-1., 0., 1.1, float("inf")):
            with self.assertRaises(ValueError):
                edges.emission_windows(coverage)

    def test_tail_roundoff(self):
        p = torch.tensor([.5, 2.**-52, .5, *([9. * 2.**-56] * 3)])
        prob = torch.stack((p, torch.zeros_like(p)), dim=1)[None]
        edges = Edges(torch.tensor(0.), torch.zeros_like(prob), prob)
        low, high = edges.emission_windows(1e-30)
        self.assertLess(low.item(), high.item())
        self.assertEqual([x.item() for x in edges.emission_windows(1.)], [0, 6])


class Lattice(KernelCase):
    def setUp(self):
        super().setUp()
        self.labels = Transcript.rows([[1, 1], [3]])
        self.lengths = torch.tensor([4, 2])

    def test_live(self):
        run(self.session)

    def test_all_activations(self):
        for mode in ("linear", "relu", "silu", "tanh"):
            spec = Transducer(delay=.4, scale=1.2, cap=1.3)
            self.compare(operands(),
                         lambda **kw: reference(spec, self.labels, self.lengths, activation=mode, **kw).loss,
                         lambda **kw: spec.joint(self.session, targets=self.labels, input_lengths=self.lengths,
                                                 activation=mode, **kw))

    def test_all_reductions(self):
        for reduction in ("none", "sum", "batch_mean", "mean"):
            args = dict(scores=torch.randn(2, 4, 3, 4, requires_grad=True),
                        weights=torch.tensor([0., .7], requires_grad=True), bias=torch.randn(4, requires_grad=True))
            spec = Transducer(blank=2, scale=.3, cap=.7, reduction=reduction)
            self.compare(args, lambda **kw: reference(spec, self.labels, self.lengths, **kw).loss,
                         lambda **kw: spec(self.session, targets=self.labels, input_lengths=self.lengths, **kw))

    def test_same_frame_labels(self):
        ids = Transcript.rows([[1, 1, 1]])
        x = torch.randn(1, 1, 4, 2, requires_grad=True)
        spec = Transducer(reduction="none")
        loss, blank, label = spec(self.session, x, ids, posterior=True)
        self.check_close(blank, torch.tensor([[[0., 0., 0., 1.]]]))
        self.check_close(label, torch.tensor([[[1., 1., 1., 0.]]]))
        self.check_close(loss[0], F.cross_entropy(x[0, 0], torch.tensor([1, 1, 1, 0]), reduction="sum"))

    def test_marginal_conservation(self):
        spec = Transducer(delay=.2)
        args = operands()
        result = spec.joint(self.session, targets=self.labels, input_lengths=self.lengths, posterior=True, **args)
        expected = reference(spec, self.labels, self.lengths, **args)
        self.check_close(result.blank, expected.blank)
        self.check_close(result.label, expected.label)
        self.assertFalse(result.visits.requires_grad)
        self.check_close(result.blank.sum((1, 2)), self.lengths.float())
        self.check_close(result.label.sum((1, 2)), self.labels.lengths.float())
        self.check_close(result.visits[:, 0, 0], torch.ones(2))
        self.assertTrue((result.visits <= 1.00001).all())
        self.assertEqual(result.emission_times()[1, 1].item(), -1.)
        t0, t1 = result.emission_windows()
        self.assertEqual(t0[1, 1].item(), 0)
        self.assertEqual(t1[1, 1].item(), 0)

    def test_penalty_derivative(self):
        x = torch.randn(2, 4, 3, 4, device=self.device)

        def evaluate(delay):
            return Transducer(reduction="none", delay=delay)(self.session, x, self.labels, self.lengths,
                                                            posterior=True)
        diff = (evaluate(.31).loss - evaluate(.29).loss) / .02
        result = evaluate(.30)
        self.check_close(diff, result.expected_delays(self.lengths), atol=6.e-5)
        self.assertEqual(result.emission_windows()[0].device, x.device)

    def test_projection_precision(self):
        x = torch.zeros(1, 1, 1, requires_grad=True)
        y = torch.zeros_like(x, requires_grad=True)
        table = torch.full((3, 1), float(2**80))
        loss = Transducer().joint(self.session, x, y, table, Transcript.rows([[]]), activation="linear")
        loss.backward()
        self.assertEqual(x.grad.item(), 0.)
        self.assertEqual(y.grad.item(), 0.)

    def test_log_prob_derivative(self):
        x = torch.randn(2, 4, 3, 4).log_softmax(-1).requires_grad_()
        plain = Transducer(kind="log_probs", reduction="sum")
        projected = Transducer(kind="projected", reduction="sum")
        edges = plain(self.session, x, self.labels, self.lengths, posterior=True)
        loss = projected(self.session, x, self.labels, self.lengths)
        grad = torch.autograd.grad(edges.loss, x)[0]
        proj = torch.autograd.grad(loss, x)[0]
        self.check_close(grad.sum(-1), -edges.visits)
        self.check_close(proj, grad + x.exp() * edges.visits.unsqueeze(-1))
        self.check_close(proj.sum(-1), torch.zeros_like(edges.blank))

    def test_frozen_projection(self):
        args = operands()
        for name in ("bias", "joint_bias", "projection", "predictor"):
            args[name].requires_grad_(False)
        spec = Transducer()
        self.compare(args, lambda **kw: reference(spec, self.labels, self.lengths, **kw).loss,
                     lambda **kw: spec.joint(self.session, targets=self.labels, input_lengths=self.lengths, **kw))
        self.assertEqual(set(self.session.calls()[-1].gradients), {"weights", "encoder"})

    def test_only_weight_gradient(self):
        x = torch.randn(2, 4, 3, 4)
        w = torch.zeros(2, requires_grad=True)
        spec = Transducer(reduction="sum")
        v = spec(self.session, x, self.labels, weights=w)
        v.backward()
        self.check_close(w.grad, Transducer(reduction="none")(self.session, x, self.labels))

    def test_time_bounds(self):
        ids = Transcript.padded(torch.tensor([[1, 1], [1, 2]]), first=torch.tensor([[2, 1], [1, 1]]),
                                stop=torch.tensor([[3, 2], [2, 2]]))
        x = torch.randn(2, 3, 3, 3, requires_grad=True)
        with self.assertRaises(KernelError):
            Transducer()(self.session, x, ids)
        spec = Transducer(zero_infinity=True, reduction="none")
        result = spec(self.session, x, ids, posterior=True)
        result.loss.sum().backward()
        self.assertEqual(result.loss[0].item(), 0.)
        self.assertEqual(x.grad[0].count_nonzero().item(), 0)
        self.assertEqual(result.visits[0].count_nonzero().item(), 0)
        self.assertEqual(result.emission_times().tolist(), [[-1., -1.], [1., 1.]])

    def test_overnarrow_inputs(self):
        x = torch.randn(2, 4, 3, 4)
        for fn in (
                lambda: Transducer()(self.session, x[:, :, :2], self.labels),
                lambda: Transducer()(self.session, x, self.labels, torch.tensor([2**32 + 1, 4])),
                lambda: Transducer(blank=4)(self.session, x, self.labels),
                lambda: Transducer(kind="log_probs")(self.session, x, self.labels, bias=torch.zeros(4)),
                lambda: Transducer().joint(self.session, targets=self.labels, **operands(s=1)),
                lambda: Transducer().joint(self.session, targets=self.labels, activation="unknown", **operands()),
                lambda: Transducer(kind="projected").joint(self.session, targets=self.labels, **operands())):
            with self.assertRaises(ValueError):
                fn()

    def test_zero_target_width(self):
        x = torch.randn(2, 3, 1, 4, requires_grad=True)
        t = Transcript.rows([[], []])
        result = Transducer(reduction="none")(self.session, x, t, torch.tensor([0, 3]), posterior=True)
        self.assertEqual(result.loss[0].item(), 0.)
        self.assertEqual(result.emission_times().shape, (2, 0))
        self.assertEqual(result.emission_windows()[0].shape, (2, 0))
        self.check_close(result.loss[1], -x[1, :, 0].log_softmax(-1)[:, 0].sum())

    def test_checkpoint_replay(self):
        args = operands()
        seen = []
        for k in range(1, 5):
            spec = Transducer(stride=k)
            value = spec.joint(self.session, targets=self.labels, **args)
            gradients = torch.autograd.grad(value, tuple(args.values()))
            if seen:
                for got, want in zip(gradients, seen, strict=True):
                    self.check_close(got, want, atol=0., rtol=0.)
            seen = gradients

    def test_joiner(self):
        mod = Joiner(self.session, 3, 4, activation="silu", joint_bias=True, device=self.device)
        self.assertIn("activation=silu", repr(mod))
        x = torch.randn(2, 4, 3, device=self.device, requires_grad=True)
        y = torch.randn(2, 3, 3, device=self.device, requires_grad=True)
        estimated = mod.estimate(x, y, self.labels)
        mod(x, y, self.labels).backward()
        self.assertEqual(self.session.calls()[-1].footprint, estimated)
        self.assertEqual(set(mod.state_dict()), {"projection", "bias", "joint_bias"})
        self.assertTrue(all(torch.isfinite(p.grad.cpu()).all() for p in mod.parameters()))
        with torch.no_grad():
            f = mod.estimate(x, y, self.labels, posterior=True)
            with Session(LIBRARY, budget=Budget(staging_bytes=f.staging - 1)) as session:
                with self.assertRaises(ResourceError):
                    mod.spec.joint(session, x, y, mod.projection, self.labels, bias=mod.bias,
                                   joint_bias=mod.joint_bias, posterior=True)
                self.assertFalse(session.calls())
