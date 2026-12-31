# SPDX-License-Identifier: Apache-2.0
import torch
import torch.nn.functional as F

from kernel_case import KernelCase
from expert_roundtrip import exercise, parameters, reference
from aigpu_torch.kernels import CrossEntropy, ExpertMLP, Gate, KernelError, cross_entropy, experts


class Classification(KernelCase):
    def test_matches_torch_hard_labels(self):
        weights = torch.rand(4)
        for reduction in ("none", "sum", None):
            for dtype in (torch.int32, torch.int64):
                def oracle(x, y):
                    loss = F.cross_entropy(x.movedim(-1, 1), y.long(), weights, label_smoothing=.2,
                                           ignore_index=2, reduction=reduction or "mean")
                    return loss

                self.compare({"x": torch.randn(2, 3, 4, requires_grad=True),
                              "y": torch.tensor([[2, 0, 1], [3, 2, 1]], dtype=dtype)},
                             oracle,
                             lambda x, y: cross_entropy(self.session, x, y, weights.to(self.device),
                                                        smoothing=.2, ignore_index=2, reduction=reduction))

    def test_signed_labels_and_no_implicit_cast(self):
        logits = torch.randn(3, 4)
        before = torch.tensor([0, -(1 << 63), 3])
        labels = before.clone()
        ce = CrossEntropy(ignore_index=-(1 << 63))
        data = ce.classify(self.session, logits, labels, probabilities=True)
        self.assertEqual((data.summary.active, data.summary.ignored), (2, 1))
        self.assertAlmostEqual(data.summary.accuracy,
                               float((logits.argmax(-1) == before).sum()) / 2)
        self.check_close(data.probabilities[1], torch.zeros(4))
        self.assertFalse(data.probabilities.requires_grad)
        self.check_close(labels, before)
        for value in (-101, -1, 4, (1 << 32) - 1, (1 << 32) + 2, (1 << 63) - 1):
            with self.assertRaisesRegex(ValueError, "class index"):
                cross_entropy(self.session, logits, torch.tensor([0, value, 3]))
        with self.assertRaises(ValueError):
            cross_entropy(self.session, logits, torch.tensor([0, -100, 3]), ignore_index=None)

    def test_dense_normalization_controls(self):
        for reduction in ("none", "sum", "mean", "sample_mean"):
            def oracle(logits, target, class_weights, sample_weights, column_bias, score_bias, temperatures):
                x = logits * .875 * temperatures[..., None] + column_bias + score_bias
                score = 1.5 * (x / 1.5).tanh()
                mass = target / target.sum(-1, keepdim=True) * .75 + .05
                entropy = -(score.log_softmax(-1) * mass * class_weights).sum(-1)
                penalty = score.logsumexp(-1).square() * .0625
                loss = (entropy + penalty) * sample_weights
                if reduction == "none":
                    return loss
                factor = {"sample_mean": sample_weights.sum(), "mean": loss.numel(), "sum": 1}
                return loss.sum() / factor[reduction]

            criterion = CrossEntropy(reduction, scale=.875, smoothing=.25, cap=1.5, z_loss=.0625)
            self.compare({
                "logits": torch.randn(2, 3, 5, requires_grad=True),
                "target": torch.rand(2, 3, 5).add_(.01).requires_grad_(),
                "class_weights": torch.rand(5), "sample_weights": torch.rand(2, 3),
                "column_bias": torch.randn(5), "score_bias": torch.randn(2, 3, 5),
                "temperatures": torch.rand(2, 3).add_(.1),
            }, oracle, lambda **values: criterion(self.session, **values))

    def test_mass_only_and_probabilities(self):
        x = torch.randn(5)
        mass = torch.rand(5, requires_grad=True)
        ce = CrossEntropy("none")
        limits = ce.estimate(self.session, x, mass, probabilities=True)
        result = ce.classify(self.session, x, mass, probabilities=True)
        self.check_close(result.probabilities, x.softmax(-1))
        self.assertEqual(result.loss.shape, ())
        self.assertEqual(result.summary.denominator, 1.)
        result.loss.backward()
        self.assertEqual(limits, self.session.calls()[-1].footprint)
        self.assertEqual(self.session.calls()[-1].gradients, ("mass",))
        self.assertAlmostEqual(float((mass.detach() * mass.grad).sum()), 0, places=5)

    def test_empty_weight_and_disabled_targets(self):
        for dtype in (torch.float32, torch.bfloat16, torch.float16):
            logits = torch.randn(2, 4).to(dtype).requires_grad_()
            result = CrossEntropy().classify(self.session, logits, torch.full((2,), -100))
            self.assertEqual(result.loss.dtype, torch.float32)
            self.assertEqual(float(result.loss.detach()), 0)
            self.assertIsNone(result.summary.accuracy)
            result.loss.backward()
            self.check_close(logits.grad, torch.zeros_like(logits))
            values = cross_entropy(self.session, logits, torch.tensor([1, 0]), torch.zeros(4))
            self.assertEqual(float(values.detach()), 0)

    def test_invalid_controls(self):
        x = torch.ones(2, 4)
        for kwargs in ({"scale": 0.}, {"cap": -1}, {"smoothing": 1.1}, {"z_loss": float("inf")},
                       {"ignore_index": True}, {"reduction": "batchmean"}):
            with self.assertRaises((ValueError, TypeError)):
                CrossEntropy(**kwargs)
        with self.assertRaisesRegex(ValueError, "fixed"):
            cross_entropy(self.session, x, x, column_bias=torch.ones(4, requires_grad=True))
        with self.assertRaises(ValueError):
            cross_entropy(self.session, x, x, reduction="label_mean")
        with self.assertRaises(ValueError):
            cross_entropy(self.session, x, x, ignore_index=0)
        with self.assertRaises(ValueError):
            cross_entropy(self.session, x, torch.tensor([True, False]))
        with self.assertRaises(KernelError):
            cross_entropy(self.session, x, torch.zeros_like(x))
        with self.assertRaises(KernelError):
            cross_entropy(self.session, x, x, temperatures=torch.tensor([1., 0.]))


class Routed(KernelCase):
    def test_routed_classifier(self):
        result = exercise(self.session, self.device)
        self.assertEqual(len(result["gradients"]), 9)
        self.assertEqual(self.session.stats()["pullbacks"], 2)
        self.assertGreater(result["dropped"], 0)

    def test_distinct_residual(self):
        values = parameters()
        values["residual"] = torch.rand_like(values["x"], requires_grad=True)
        self.compare(values, reference,
                     lambda **v: experts(self.session, policy=Gate(3, 2), **v))

    def test_bias_only(self):
        values = {k: v if k.endswith("_bias") else v.detach() for k, v in parameters().items()}
        self.compare(values, reference,
                     lambda **v: ExpertMLP(Gate(3, 2))(self.session, **v))
        self.assertEqual(self.session.calls()[-1].gradients, ("gate_bias", "up_bias", "down_bias"))

    def test_fixed_input_residual(self):
        values = parameters()
        values["x"] = values["x"].detach()
        layer = ExpertMLP(Gate(3, 2))
        self.compare(values, lambda **v: reference(**v, residual=v["x"]),
                     lambda **v: layer(self.session, **v, residual=v["x"]))

    def test_grouped_correction_and_frozen_choices(self):
        x = torch.tensor([.1, .2], requires_grad=True)
        logits = torch.tensor([.1, .5, -.5, -.1], requires_grad=True)
        policy = Gate(4, 2, groups=2, scoring="sigmoid", grouping="corrected_pair", normalize="accepted")
        layer = ExpertMLP(policy, activation="gelu")
        gate, up, down = [torch.randn(4, 2, 2) for _ in range(3)]
        correction = torch.tensor([0., 0., .75, .75])
        result = layer.route(self.session, x, logits, gate, up, down, correction=correction)
        self.assertEqual(result.dispatch.indices.tolist(), [3, 2])
        result.output.sum().backward()
        self.check_close(logits.grad[:2], torch.zeros(2))
        self.assertGreater(float(logits.grad[2:].norm()), 0)
        with self.assertRaises(ValueError):
            layer(self.session, x, logits, gate, up, down)
        with self.assertRaisesRegex(ValueError, "fixed"):
            layer(self.session, x, logits, gate, up, down, correction=correction.requires_grad_())

    def test_validation_before_native_dispatch(self):
        values = parameters()
        layer = ExpertMLP(Gate(3, 2))
        for wrong in ({"down": torch.ones(3, 2)}, {"up": torch.zeros(2, 3, 4)},
                      {"enabled": torch.ones(4)}, {"enabled": torch.full((2, 2), 2, dtype=torch.uint8)},
                      {"gate_bias": None}, {"down_bias": None}, {"correction": torch.zeros(3)}):
            with self.assertRaises(ValueError):
                layer(self.session, **{**values, **wrong})
        self.assertEqual(self.session.stats()["completed"], 0)
