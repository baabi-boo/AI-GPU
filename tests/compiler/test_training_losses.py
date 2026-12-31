# SPDX-License-Identifier: Apache-2.0
"""Independent objective values and derivative checks."""

import math
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, autodiff as ad, training as tr
from aigpu_cc.reference import evaluate


def loss_program(loss, x, y, *, weight=None, positive_weight=None, dtype="fp32", labels=False,
                 wrt=None, **options):
    b = Builder("loss_test")
    inputs = {}

    def port(name, value, kind):
        b.input(name, np.shape(value), kind)
        inputs[name] = Tensor.from_array(value, b.type(name))
        return name

    logits = port("x", x, dtype)
    target = port("y", y, "i32" if labels else "fp32")
    for name, value in (("weight", weight), ("positive_weight", positive_weight)):
        if value is not None:
            options[name] = port(name, value, "fp32")
    total = loss(b, logits, target, name="loss", **options)
    graph = b.finish(total)
    if b.type(total).rank:
        return evaluate(graph, inputs)[total].array()
    return ad.grad(graph, wrt or logits, total), inputs


def oracle(*args, check=True, **options):
    pb, inputs = loss_program(*args, **options)
    if check:
        ad.finite_difference(pb, inputs, ad.directions(pb.gradient_types, seed=21), step=1./1024,
                             atol=3.e-4, rtol=2.e-3).require()
    value = pb.run(inputs)
    return value.forward["loss"].array().item(), value.gradients["x"].array()


def probabilities(a, axis):
    shifted = a-np.max(a, axis=axis, keepdims=True)
    ex = np.exp(shifted)
    return ex/np.sum(ex, axis=axis, keepdims=True)


class Classification(unittest.TestCase):
    def test_dominant_class_tail(self):
        exact = math.exp(-60.)
        loss, grad = oracle(tr.cross_entropy, [0., -60.], 0, labels=True, check=False)
        self.assertAlmostEqual(loss/exact, 1., places=6)
        np.testing.assert_allclose(grad/exact, [-1., 1.], atol=1.e-6)

    def test_hard_labels_weighted_mean(self):
        values = np.array([[[.5, 2., -1.], [3., 1., .5], [2., 1.5, -1.5]],
                           [[-1., 1., .5], [1.5, .5, 0.], [2., -1., 2.]]])
        labels = np.array([[0, 1, -100], [2, 0, 2]])
        weights = np.asarray([.5, 1., 2.])
        result, derivative = oracle(tr.cross_entropy, values, labels, weight=weights, labels=True,
                                    smoothing=.3, axis=1, ignore=-100, wrt=("x", "weight"))
        probs = probabilities(values, 1)
        mass = np.eye(3)[np.maximum(labels, 0)].transpose(0, 2, 1)
        target = (mass*.7+.1)*weights[None, :, None]*(labels[:, None, :] >= 0)
        denom = weights[labels[labels >= 0]].sum()
        expected = -(target*np.log(probs)).sum()/denom
        self.assertAlmostEqual(result, expected, places=5)
        gradient = (probs*target.sum(axis=1, keepdims=True)-target)/denom
        np.testing.assert_allclose(derivative, gradient, atol=1.e-7)

    def test_soft_targets_and_smoothing(self):
        x = np.array([[3., 0., 1.], [.5, -.5, 1.]])
        y = np.array([[0., .5, .5], [.25, .75, 0.]])
        loss, derivative = oracle(tr.cross_entropy, x, y, smoothing=.125, wrt=("x", "y"))
        target = y*.875+.125/3
        prob = probabilities(x, 1)
        self.assertAlmostEqual(loss, -np.sum(target*np.log(prob))/2, places=6)
        np.testing.assert_allclose(derivative, (prob-target)/2, atol=1.e-7)
        values = loss_program(tr.cross_entropy, x, y, reduction="none", dtype="bf16")
        np.testing.assert_allclose(values, -(y*np.log(prob)).sum(axis=1), atol=2.e-7)

    def test_zero_denominator(self):
        args = (tr.cross_entropy, [[.1, .2], [.3, .4]], [-1, -1])
        pb, inputs = loss_program(*args, labels=True, ignore=-1)
        self.assertTrue(math.isnan(pb.run(inputs).forward["loss"].array().item()))
        value, gradient = oracle(*args, labels=True, ignore=-1, empty="zero")
        self.assertEqual(value, 0.)
        np.testing.assert_array_equal(gradient, np.zeros((2, 2)))

    def test_binary_zero_and_extreme_logits(self):
        x = [0., 0., 50., -50.]
        y = [1., 0., 1., 0.]
        loss, gradient = oracle(tr.binary_cross_entropy, x, y, reduction="sum")
        self.assertAlmostEqual(loss, math.log(4.))
        tiny = math.exp(-50.)
        np.testing.assert_allclose(gradient, [-.5, .5, -tiny, tiny], rtol=1.e-6)

    def test_weighted_focal_loss(self):
        x = np.array([[-1., .25, 1.], [2., -.5, -2.]])
        y = np.array([[.5, 0., 1.], [1., .25, .75]])
        weights = np.array([[1.], [2.]])
        positive = np.array([.5, 1., .25])
        p = 1./(1.+np.exp(-x))
        for gamma in (0, 1, 2, 5):
            with self.subTest(gamma=gamma):
                loss, _ = oracle(tr.binary_cross_entropy, x, y, weight=weights, positive_weight=positive,
                                 focal=gamma, wrt=("x", "y", "weight", "positive_weight"))
                a = -y*np.log(p)*(1.-p)**gamma*positive
                c = -(1.-y)*np.log(1.-p)*p**gamma
                self.assertAlmostEqual(loss, ((a+c)*weights).mean(), places=6)

    def test_invalid_label_controls(self):
        for args in (dict(ignore=0), dict(empty="zero"), dict(axis=2), dict(smoothing=1.5),
                     dict(reduction="average"), dict(weight=np.ones(3))):
            with self.subTest(args=args), self.assertRaises(InvalidIR):
                loss_program(tr.cross_entropy, [[1., 0.]], [[1., 0.]], **args)
        with self.assertRaises(InvalidIR):
            loss_program(tr.cross_entropy, [[0.]], [[1]], labels=True)
        with self.assertRaises(InvalidIR):
            loss_program(tr.binary_cross_entropy, [0.], [1.], focal=1.5)


class PairLosses(unittest.TestCase):
    def test_regression(self):
        x = np.array([[2., .5], [-.5, -2.]])
        y = np.array([[.25, .25], [0., .25]])
        d = x-y
        weights = np.array([1., .5])
        for kind in ("mse", "l1", "huber", "smooth_l1"):
            with self.subTest(kind=kind):
                width = .75
                options = dict(delta=width) if kind in ("huber", "smooth_l1") else {}
                loss, gradient = oracle(tr.regression, x, y, weight=weights, kind=kind,
                                        wrt=("x", "y", "weight"), **options)
                if kind == "mse":
                    expect, grad = d*d, 2.*d
                elif kind == "l1":
                    expect, grad = np.abs(d), np.sign(d)
                else:
                    expect = np.where(np.abs(d) < width, .5*d*d, width*(np.abs(d)-width*.5))
                    grad = np.clip(d, -width, width)
                    if kind == "smooth_l1":
                        expect /= width
                        grad /= width
                self.assertAlmostEqual(loss, (weights*expect).mean(), places=6)
                np.testing.assert_allclose(gradient, grad*weights/d.size, atol=1.e-7)

    def test_inactive_smooth_l1_branch(self):
        loss, derivative = oracle(tr.regression, [1.e30], [0.], kind="smooth_l1", delta=1.e-30,
                                  check=False)
        self.assertAlmostEqual(loss/1.e30, 1.)
        np.testing.assert_array_equal(derivative, [1.])

    def test_cosine_stability(self):
        x = np.array([[3., 4.], [0., 1.]])
        y = np.array([[0., 3.], [1., 1.]])
        loss, _ = oracle(tr.cosine_distance, x, y, wrt=("x", "y"))
        self.assertAlmostEqual(loss, 1.-.5*(.8+math.sqrt(.5)), places=6)
        large, derivative = oracle(tr.cosine_distance, 1.e30*x, y, check=False)
        self.assertAlmostEqual(large, loss)
        self.assertTrue(np.isfinite(derivative).all())
        zero, derivative = oracle(tr.cosine_distance, [0., 0.], [1., 0.], check=False)
        self.assertEqual(zero, 1.)
        np.testing.assert_allclose(derivative, [-1.e8, 0.])

    def test_contrastive(self):
        x = np.array([[1., 1., 3.], [2., 0., 1.], [0., -.5, -1.]])
        y = np.array([[2., 1., 1.], [1., 1., 2.], [0., .5, -1.]])
        logits = (x/np.linalg.norm(x, axis=1, keepdims=True)) @ (y/np.linalg.norm(y, axis=1, keepdims=True)).T
        scores = logits/.25
        forward = -np.log(np.diag(probabilities(scores, 1)))
        reverse = -np.log(np.diag(probabilities(scores, 0)))
        for symmetric in (False, True):
            value, _ = oracle(tr.contrastive, x, y, temperature=.25, symmetric=symmetric, wrt=("x", "y"))
            expected = .5*(forward+reverse) if symmetric else forward
            self.assertAlmostEqual(value, expected.mean(), places=6)

    def test_bad_objectives(self):
        for fn, kwargs in ((tr.regression, {"delta": 1.}), (tr.regression, {"kind": "mae"}),
                           (tr.regression, {"weight": np.ones((2, 2))}),
                           (tr.contrastive, {}), (tr.cosine_distance, {"epsilon": 0.})):
            with self.subTest(fn=fn, kwargs=kwargs), self.assertRaises(InvalidIR):
                loss_program(fn, [1.], [1.], **kwargs)
