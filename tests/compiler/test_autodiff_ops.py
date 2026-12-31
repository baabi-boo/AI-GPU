# SPDX-License-Identifier: Apache-2.0
"""Directional derivative and duality checks of TensorIR primitives."""

import itertools
import unittest

import numpy as np

from aigpu_cc import Builder, DType, InvalidIR, Tensor, autodiff as ad, dumps, loads
from aigpu_cc.ir.infer import FLOAT_UNARY, NUMERIC_UNARY
from test_autodiff_simx import classifier, decoder, sample


def operand(b, values, name, data, dtype="fp32", layout="row"):
    key = b.input(name, np.shape(data), dtype, layout)
    values[key] = Tensor.from_array(data, b.type(key))
    return key


class Rules(unittest.TestCase):
    def check(self, b, values, *outputs, wrt=None, directions=2, pairing=True, step=1./512,
              atol=.0006, rtol=.003):
        source = loads(dumps(b.finish(*outputs)))
        if wrt is None:
            wrt = [k for k, v in values.items() if v.type.dtype.floating]
        pb = ad.vjp(source, wrt)
        self.assertEqual(pb.graph, loads(dumps(pb.graph)))
        for j in range(directions):
            seeds = ad.directions(pb.seed_types, seed=j+41)
            dx = ad.directions(pb.gradient_types, seed=j+75)
            probe = ad.finite_difference(pb, values, dx, seeds, step=step, atol=atol, rtol=rtol)
            self.assertTrue(probe.passed, probe)
            if pairing and j == 0:
                probe = ad.pairing(pb, values, dx, seeds, atol=8.e-6)
                self.assertTrue(probe.passed, probe)
        return pb

    def test_unary(self):
        for op in sorted(FLOAT_UNARY | NUMERIC_UNARY):
            with self.subTest(op=op):
                b, data = Builder(), {}
                positive = op in ("rsqrt", "sqrt", "reciprocal", "log")
                x = operand(b, data, "x", [.61 if positive else -.61, .79, 1.33])
                args = dict(minimum=-.42, maximum=1.1) if op == "clamp" else {}
                self.check(b, data, b.op(op, x, **args))

    def test_binary(self):
        for op in ("add", "sub", "mul", "div", "minimum", "maximum"):
            with self.subTest(op=op):
                b, data = Builder(), {}
                x = operand(b, data, "a", [[.34], [-.24]])
                y = operand(b, data, "b", [-.75, -.55, .59])
                self.check(b, data, b.op(op, x, y))
        b, data = Builder(), {}
        x = operand(b, data, "x", [[.67, -.22]])
        y = operand(b, data, "y", [[.11, -.31]])
        mask = operand(b, data, "predicate", [[True], [False]], "bool")
        self.check(b, data, b.op("where", mask, x, y), b.op("swiglu", x, y),
                   b.op("geglu", y, x), b.op("mul", x, x))

    def test_discrete_scale(self):
        b, args = Builder(), {}
        x = operand(b, args, "codes", [[3, 4], [-1, 8]], "i8")
        z = operand(b, args, "zero", [1, 3], "i8")
        scale = operand(b, args, "scale", [[.33], [.42]])
        self.check(b, args, b.op("dequantize", x, scale, z), b.op("dequantize", x, scale))

    def test_reductions(self):
        for operation in ("sum", "mean", "logsumexp", "min", "max", "variance"):
            with self.subTest(op=operation):
                b, data = Builder(), {}
                x = operand(b, data, "x", np.arange(-6, 6).reshape(2, 2, 3)*.111,
                            layout="column")
                kw = dict(correction=2) if operation == "variance" else {}
                self.check(b, data, b.op(operation, x, axes=(0, 2), **kw),
                           b.op(operation, x, keepdims=True, **kw))
        b, data = Builder(), {}
        x = operand(b, data, "x", [[.2, .7], [.14, -.5]])
        self.check(b, data, *(b.op("cumsum", x, axis=0, exclusive=a, reverse=r)
                              for a, r in itertools.product((True, False), repeat=2)))

    def test_zero_and_tie_policies(self):
        b, data = Builder(), {}
        x = operand(b, data, "x", [-.625, 0., .625])
        y = operand(b, data, "y", [-.625, .5, .625])
        t = b.op("clamp", x, minimum=-.625, maximum=.625)
        values = [b.op("abs", x), b.op("relu", x), t, b.op("maximum", x, y)]
        expected = [[-1., 0., 1.], [0., 0., 1.], [1., 1., 1.], [.5, 0., .5]]
        for key, wanted in zip(values, expected, strict=True):
            pb = ad.differentiate(b.finish(key), ad.Request((x,), seed="ones"))
            np.testing.assert_array_equal(pb.run(data).gradients[x].array(), wanted)
        loss = b.op("max", x)
        data[x] = Tensor.from_array([1., 1., .5], b.type(x))
        grad = ad.grad(b.finish(loss), x).run(data)
        np.testing.assert_array_equal(grad.gradients[x].array(), [.5, .5, 0.])

    def test_saturated_probabilities(self):
        for kind in ("softmax", "log_softmax"):
            b, data = Builder(), {}
            x = operand(b, data, "x", [0., -60.])
            value = b.op(kind, x)
            pb = ad.vjp(b.finish(value), x)
            seed = Tensor.from_array([1., 0.], b.type(x))
            dx = pb.run(data, {value: seed}).gradients[x].array()
            np.testing.assert_allclose(dx, np.array([1., -1.])*np.exp(-60.), rtol=1.e-6)
        b, data = Builder(), {}
        x = operand(b, data, "x", np.array([[-.2, .6, .11], [.43, -.32, -.571]]))
        self.check(b, data, b.op("softmax", x), b.op("log_softmax", x, axis=0))

    def test_reindex(self):
        b, data = Builder(), {}
        x = operand(b, data, "x", np.arange(6).reshape(2, 3)*.2, layout="column")
        u = b.op("unsqueeze", b.op("copy", x), axis=0)
        v = b.op("squeeze", b.op("relayout", u, layout="column"))
        q = b.op("transpose", v, axes=(1, 0))
        z = b.op("reverse", q, axes=(0, 1))
        merged = b.op("concat", q, z, q, axis=1)
        table = b.op("stack", merged, merged, axis=1)
        view = b.op("reshape", table, shape=(2, 3, 6))
        tiled = b.op("broadcast", view, shape=(3, 2, 3, 6))
        out = b.op("repeat", tiled, axis=1, count=3)
        self.check(b, data, out, q, v)
        b, data = Builder(), {}
        x = operand(b, data, "x", np.ones((1, 1, 1, 2, 1, 1, 1, 1)))
        self.check(b, data, b.op("repeat", x, axis=3, count=3))

    def test_slice_and_pad(self):
        b, values = Builder(), {}
        x = operand(b, values, "x", np.arange(60).reshape(5, 2, 6)*.05)
        a = b.op("slice", x, starts=(0, 0, 1), ends=(5, 1, 6), steps=(2, 1, 3))
        extra = b.op("pad", a, before=(2, 1, 0), after=(0, 1, 2), value=.7)
        q = b.op("slice", x, starts=(1, 1, -4), ends=(4, 2, 6))
        edge = b.op("slice", x, starts=(2, 0, 5), ends=(5, 2, 6), steps=(1 << 24, 1, 2))
        self.check(b, values, extra, q, edge)

    def test_index_operators(self):
        b, data = Builder(), {}
        x = operand(b, data, "x", np.arange(6).reshape(2, 3)*.3)
        j = operand(b, data, "j", [[1, 1], [2, 0]], "i32")
        i = operand(b, data, "i", 1, "i32")
        u = operand(b, data, "u", [[.1, -.1], [.7, -.4]])
        self.check(b, data, b.op("gather", x, j, axis=1), b.op("gather", x, i),
                   b.op("scatter_add", x, j, u, axis=1), b.op("take_along_axis", x, j, axis=1))

    def test_physical_blocks(self):
        b, data = Builder(), {}
        x = operand(b, data, "x", np.arange(11)*.125)
        coords = operand(b, data, "xy", [[0, 0], [2, 1], [(1 << 31)-1, 2]], "i32")
        def load(order):
            return b.op("block_load", x, coords, sizes=(4, 3), tile=(3, 2), steps=(3,),
                        base_offset=4, order=order)
        self.check(b, data, load((0, 1)), load((1, 0)))

    def test_contractions(self):
        for ta, tb, mode in itertools.product((False, True), (False, True), ("none", "silu", "gelu")):
            with self.subTest(ta=ta, tb=tb, mode=mode):
                b, data = Builder(), {}
                a = np.arange(-6, 6).reshape(2, 2, 3)*.1
                c = np.arange(-5, 7).reshape(1, 3, 4)*.06
                x = operand(b, data, "a", a.swapaxes(-1, -2) if ta else a)
                w = operand(b, data, "b", c.swapaxes(-1, -2) if tb else c, layout="column")
                bias = operand(b, data, "bias", np.arange(4)*.03)
                self.check(b, data, b.op("matmul", x, w, bias, transpose_a=ta, transpose_b=tb,
                                         activation=mode))

    def test_convolution_and_transposes(self):
        b, values = Builder(), {}
        x = operand(b, values, "x", np.arange(-16, 16).reshape(1, 2, 4, 4)*.02)
        w = operand(b, values, "w", np.arange(8).reshape(2, 1, 2, 2)*.1)
        bias = operand(b, values, "bias", [.6, -.11])
        kw = dict(groups=2, padding=(1, 0, 0, 1), stride=(2, 1), dilation=(1, 2))
        y = b.op("conv2d", x, w, bias, activation="gelu", **kw)
        dy = operand(b, values, "dy", np.ones(b.type(y).shape)*.25)
        dx = b.op("conv2d_dx", dy, w, input_shape=b.type(x).shape, **kw)
        dw = b.op("conv2d_dw", x, dy, filter_shape=b.type(w).shape, **kw)
        self.check(b, values, y, dx, dw)

    def test_low_precision_convolution_adjoints(self):
        for dtype, lowp in itertools.product(("fp16", "bf16"), (False, True)):
            b, values = Builder(), {}
            shape = (1, 1, 1, 1)
            x = operand(b, values, "x", np.full(shape, 2.), dtype)
            w = operand(b, values, "w", np.full(shape, 3.), dtype)
            dy = operand(b, values, "dy", np.full(shape, 4.), dtype)
            dx = b.op("conv2d_dx", dy, w, input_shape=shape)
            dw = b.op("conv2d_dw", x, dy, filter_shape=shape)
            pb = ad.vjp(b.finish(dx, dw), (x, w, dy),
                        policy=ad.Policy(low_precision_products=lowp))
            seeds = {key: Tensor.splat(spec, 1.) for key, spec in pb.seed_types.items()}
            result = pb.run(values, seeds)
            self.assertEqual(result.gradients[x].array().item(), 4.)
            self.assertEqual(result.gradients[w].array().item(), 4.)
            self.assertEqual(result.gradients[dy].array().item(), 5.)
            check = ad.pairing(pb, values, ad.directions(pb.gradient_types), seeds)
            self.assertTrue(check.passed, check)

    def test_pooling(self):
        b, values = Builder(), {}
        x = operand(b, values, "x", np.arange(-24, 24).reshape(2, 2, 3, 4)*.05)
        kw = dict(stride=(2, 1), padding=(1, 2, 1, 1), kernel=(2, 3))
        high = b.op("max_pool2d", x, **kw)
        self.check(b, values, high, b.op("avg_pool2d", x, **kw),
                   b.op("avg_pool2d", x, include_pad=True, **kw))
        with self.assertRaisesRegex(InvalidIR, "tap limit"):
            ad.vjp(b.finish(high), x, policy=ad.Policy(max_pool_taps=5))
        b, values = Builder(), {}
        x = operand(b, values, "x", np.zeros((1, 1, 2, 2)))
        y = b.op("max_pool2d", x, kernel=(2, 2), padding=(1, 1, 1, 1))
        pb = ad.differentiate(b.finish(y), ad.Request(x, seed="ones"))
        np.testing.assert_array_equal(pb.run(values).gradients[x].array(), np.full((1, 1, 2, 2), 2.25))


    def test_normalization(self):
        b, data = Builder(), {}
        x = operand(b, data, "x", np.array([[-.5, .7, .8], [.4, -.2, .3]]))
        r = operand(b, data, "residual", [.11, -.05, .31])
        s = operand(b, data, "scale", [1.1, .81, -.37])
        t = operand(b, data, "beta", [-.45, .02, .31])
        residual = b.op("normalize_apply", x, r, s, t, mode="layer_norm", residual=True, affine=2)
        gain = b.op("normalize_apply", x, s, mode="rms_norm", affine=1)
        self.check(b, data, b.op("rms_norm", x, axis=0), b.op("layer_norm", x, s, t),
                   residual, gain, atol=.001)

    def test_rotary(self):
        b, data = Builder(), {}
        x = operand(b, data, "x", np.arange(36).reshape(2, 3, 6)*.025)
        a = operand(b, data, "a", [[.43, -.61]])
        z = operand(b, data, "z", [[.55, .86]])
        self.check(b, data, b.op("rope", x, a, z, width=4, interleaved=True),
                   b.op("rope", x, a, z, width=4))

    def test_attention(self):
        b, data = Builder(), {}
        rng = np.random.default_rng(4)

        def inp(key, shape):
            return operand(b, data, key, rng.random(shape)-.5)

        q = inp("q", (2, 4, 3, 2))
        k = inp("k", (2, 2, 4, 2))
        v = inp("v", (2, 2, 4, 3))
        bias = inp("bias", (3, 4))
        keep = operand(b, data, "keep", np.array([[1, 0, 0, 0], [0]*4, [1, 1, 1, 1]], bool), "bool")
        a = b.op("attention", q, k, v, bias, causal=True, window_left=1)
        c = b.op("attention", q, k, v, keep, window_right=1)
        d = b.op("attention", q, k, v, empty="nan")
        self.check(b, data, a, c, d)
        with self.assertRaisesRegex(InvalidIR, "expanded score"):
            ad.vjp(b.finish(a), q, policy=ad.Policy(max_scores=95))
        pb = ad.vjp(b.finish(c), q)
        result = pb.run(data, {c: Tensor.splat(pb.seed_types[c], 1.)})
        self.assertFalse(result.gradients[q].array()[:, :, 1].any())

    def test_compressed_linear(self):
        for tb, to in itertools.product((True, False), repeat=2):
            b, args = Builder(), {}
            a = operand(b, args, "a", np.arange(-5, 5).reshape(2, 5)/8, "fp16")
            mask = operand(b, args, "masks", [[3, 6, 3], [12, 10, 3]], "u8")
            full = np.arange(-27, 27).reshape(2, 9, 3) % 5 / 8
            w = operand(b, args, "b", full.swapaxes(-2, -1) if tb else full, "fp16")
            bias = operand(b, args, "bias", .125)
            y = b.op("dot_sparse", a, mask, w, bias, transpose_b=tb, transpose_out=to)
            self.check(b, args, y)

    def test_expert_routes(self):
        for router, gated in itertools.product(("external", "full", "selected"), (True, False)):
            with self.subTest(router=router, gated=gated):
                b, args = Builder(), {}
                rng = np.random.default_rng(604)

                def inp(name, shape):
                    return operand(b, args, name, rng.random(shape)-.45)

                x = inp("x", (2, 3))
                up = inp("up", (3, 3, 4))
                down = inp("down", (3, 4, 2))
                gate = [inp("gate", (3, 3, 4))] if gated else []
                if router == "external":
                    ids = operand(b, args, "ids", [[2, 2], [1, 3]], "i32")
                    routes = [ids, inp("weight", (2, 2))]
                else:
                    scores = [[1.2, -.41, .7, .2], [1., 3., -.2, 2.]]
                    routes = [operand(b, args, "logits", scores)]
                table = operand(b, args, "map", [1, 2, 1, 0], "i32")
                residual = inp("residual", (1, 2))
                out = b.op("expert_mlp", x, up, down, *gate, *routes, table, residual, k=2,
                           router=router, gated=gated, residual=True, mapped=True)
                self.check(b, args, out)
                self.check(b, args, out, wrt=(residual,), directions=1)

    def test_device_examples(self):
        for build in classifier, decoder:
            pb, _ = build()
            args, seeds = sample(pb)
            result = pb.run(args, seeds)
            self.assertTrue(all(np.isfinite(t.array()).all() for t in result.gradients.values()))
            self.assertEqual(set(result.gradients), set(pb.request.wrt))
            dual = ad.LinearMap(pb)
            direct = dual.run(args, ad.directions(dual.direction_types))
            self.assertTrue(all(np.isfinite(t.array()).all() for t in direct.products.values()))
            if build is decoder:
                probe = ad.finite_difference(pb, args, ad.directions(pb.gradient_types))
                self.assertTrue(probe.passed, probe)
            else:
                probe = ad.pairing(pb, args, ad.directions(pb.gradient_types), seeds)
                self.assertTrue(probe.passed, probe)
                self.assertEqual(result.gradients["classifier"].type.dtype, DType.FP32)
