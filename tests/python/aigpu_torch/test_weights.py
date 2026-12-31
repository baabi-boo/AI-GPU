# SPDX-License-Identifier: Apache-2.0
"""AIGPUW01 image, budget, lifetime, clipping, GPTQ and calibration controls."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import copy
import io
import itertools
import struct

import torch
from torch import nn
import torch.nn.functional as F

from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.nn import bind
from aigpu_torch.weights import (
    Format, GPTQ, Image, Linear, Observer, Projection, Resident, allocate, cache_info, evaluate,
    frontier, materialize, observe, pack, profiles, release,
)
from kernel_case import KernelCase
from sequence_roundtrip import activate
from weights_roundtrip import exercise


class Codec(KernelCase):
    def test_formats(self):
        x = torch.randn(19, 7).t()
        weights = torch.rand(19)
        order = torch.randperm(19)
        formats = [Format(mode, n, 6, 1, 16, .3) for n in range(2, 9) for mode in ("signed", "affine")]
        formats += [Format(mode, 4, 6, 1, 16, .55) for mode in ("e2m1", "nf4")]
        for format in formats:
            with self.subTest(format=format):
                result = pack(self.session, x, format, importance=weights, order=order)
                obj = result.image
                decoded = obj.unpack(self.session)
                error = (decoded.double() - x.double()).abs()
                self.assertAlmostEqual(result.error.squared_error, error.square().sum().item())
                self.assertAlmostEqual(result.error.weighted_error, (error.square() * weights).sum().item())
                self.assertAlmostEqual(result.error.max_error, error.max().item())
                self.assertAlmostEqual(result.rmse, error.square().mean().sqrt().item())
                self.assertEqual(result.error.zeros, int((decoded == 0).sum()))
                self.assertEqual(result.error.overrides, 7 * 4)
                self.assertEqual(obj.layout.nbytes, len(obj.data))
                self.assertEqual(obj.layout.bits_per_weight, len(obj.data) * 8 / x.numel())
                self.assertEqual(Image.read(self.session, obj.data), obj)
                exported = obj.tensor().to(self.device)
                self.assertEqual(Image.read(self.session, exported), obj)
                exported.zero_()
                self.assertNotEqual(obj.tensor().sum().item(), 0)

    def test_malformed_images(self):
        obj = pack(self.session, torch.randn(2, 5), Format(group=4, outliers=1),
                   order=torch.arange(5)).image
        for pos in (0, 8, 12, 20, 24, 28, 32, 36, 40, 48, 56, 64, 84, obj.layout.record_offset):
            data = bytearray(obj.data)
            data[pos:pos + 4] = b"\xff" * 4
            with self.subTest(offset=pos), self.assertRaises(KernelError):
                Image.read(self.session, bytes(data))
            bad = Image(obj.layout, bytes(data))
            with self.assertRaises(KernelError):
                bad.load(self.session)
            with self.assertRaises(KernelError):
                bad.unpack(self.session)
        for bad in (obj.data[:-1], obj.data + b"x"):
            with self.assertRaises(KernelError):
                Image.read(self.session, bad)
        self.assertEqual(cache_info(self.session).images, 0)

    def test_midpoint_affine(self):
        weight = torch.tensor([[-9., 9.]])
        result = pack(self.session, weight, Format("affine", 3))
        self.assertEqual(struct.unpack_from("<I", result.image.data, 68)[0], 4)

    def test_negative_view_stages_once(self):
        data = torch.randn(24, 96)
        view = torch._neg_view(data)
        self.assertTrue(view.is_neg())
        expected = pack(self.session, -data)
        budget = Budget(staging_bytes=data.nbytes + 2 * len(expected.image.data))
        with Session(self.session.library, budget=budget) as session:
            self.assertEqual(pack(session, view), expected)
            for dtype in (torch.float32, torch.float16, torch.bfloat16):
                local = data.to(dtype)
                alternate = torch._neg_view(local.to(self.device))
                self.assertEqual(pack(session, alternate), pack(session, -local))
                self.assertTrue(alternate.is_neg())
        self.assertTrue(view.is_neg())

    def test_pack_rejections(self):
        weight = torch.randn(3, 2)
        for arguments in (dict(order=torch.tensor([1, 1])), dict(order=torch.tensor([0, 3])),
                          dict(order=torch.tensor([0., 1.])), dict(importance=torch.ones(1)),
                          dict(importance=torch.tensor([1., -1.])), dict(importance=torch.tensor([1., torch.nan]))):
            with self.subTest(keys=tuple(arguments)), self.assertRaises((ValueError, KernelError)):
                pack(self.session, weight, **arguments)
        for config in ({"bits": 3}, {"bits": True}, {"group": 0}, {"outliers": 33},
                       {"trials": 2}, {"minimum": .4}, {"trials": 2, "minimum": 1. - 1.e-12}):
            with self.assertRaises(ValueError):
                Format(**config)
        with self.assertRaises(ValueError):
            pack(self.session, weight, Format(group=4, outliers=3))
        with self.assertRaises(ValueError):
            pack(self.session, weight.long())

    def test_gptq(self):
        for n, k, width in ((1, 1, 1), (13, 29, 11), (41, 65, 32)):
            for bits in (2, 3, 4, 8):
                for ordered, legacy in itertools.product((False, True), repeat=2):
                    spec = GPTQ(n, k, width, bits, legacy)
                    codes = torch.randint(0, 1 << bits, (n, k))
                    zeros = torch.randint(int(legacy), 1 << bits, spec.scales)
                    scales = torch.rand(spec.scales) + .2
                    idx = torch.arange(k) // width
                    if ordered:
                        idx = idx[torch.randperm(k)]
                    encoded = spec.encode(codes, zeros, scales, group_index=idx if ordered else None, prefix="a.")
                    image = spec.from_state_dict(self.session, encoded, prefix="a.")
                    expected = (codes - zeros[idx].t()) * scales[idx].t()
                    torch.testing.assert_close(image.unpack(self.session), expected, rtol=0, atol=0)
                    torch.testing.assert_close(spec.export(self.session, image, prefix="a."), encoded)
                    self.assertEqual(image.layout.ordered, ordered)

    def test_invalid_gptq(self):
        spec = GPTQ(3, 9, 4, 3, True)
        args = spec.encode(torch.ones((3, 9), dtype=torch.long),
                           torch.ones(spec.scales, dtype=torch.long), torch.ones(spec.scales))
        for key, broken in (("qweight", torch.zeros(spec.weights)), ("qweight", -torch.ones_like(args["qweight"])),
                            ("qzeros", torch.full_like(args["qzeros"], 7)), ("scales", -args["scales"]),
                            ("g_idx", torch.zeros(9, dtype=torch.int32))):
            with self.subTest(key=key), self.assertRaises((ValueError, KernelError)):
                spec.from_state_dict(self.session, {**args, key: broken})
        with self.assertRaises(ValueError):
            spec.encode(torch.full((3, 9), 8), torch.ones(spec.scales, dtype=torch.long), torch.ones(spec.scales))
        with self.assertRaises(ValueError):
            spec.from_state_dict(self.session, {})


class Projections(KernelCase):
    def test_host_reference(self):
        stats = exercise(self.session)
        self.assertEqual(stats["stats"]["completed"], 9)
        self.assertEqual(stats["stats"]["pullbacks"], 4)

    def test_epilogues_and_subsets(self):
        image = pack(self.session, torch.randn(6, 9), Format("signed", 3, 3)).image
        w = image.unpack(self.session)
        with image.load(self.session) as lease:
            for i, activation in enumerate(("identity", "silu", "gelu", "gelu_tanh",
                                            "relu", "sigmoid", "squared_relu")):
                spec = Projection(activation, partitions=1 + i % 3)
                values = dict(input=torch.randn(2, 3, 9, requires_grad=i != 1),
                              gate=torch.randn(2, 3, 6, requires_grad=i != 2),
                              bias=torch.randn(6, requires_grad=i != 3), enabled=torch.rand(2, 3) > .3)

                def reference(input, gate, bias, enabled):
                    res = activate(F.linear(input, w, bias), activation) * gate
                    return torch.where(enabled[..., None], res, 0.)

                with self.subTest(activation=activation):
                    self.compare(values, reference, lambda **kw: spec(lease, **kw))
            vector = torch.randn(9)
            torch.testing.assert_close(Projection()(lease, vector, enabled=torch.tensor(True)), w @ vector)

    def test_stale_and_forged(self):
        image = pack(self.session, torch.randn(3, 8)).image
        x = torch.randn(2, 8, requires_grad=True)
        proj = Projection()
        lease = image.load(self.session)
        forged = Resident(self.session, image.layout, image.sha256)
        with self.assertRaisesRegex(RuntimeError, "closed or belongs"):
            proj(forged, x)
        with self.assertRaises(TypeError):
            copy.copy(lease)
        with self.assertRaises(TypeError):
            copy.deepcopy(lease)
        output = proj(lease, x)
        lease.close()
        lease.close()
        with self.assertRaisesRegex(RuntimeError, "closed"):
            output.sum().backward()
        self.assertIsNone(x.grad)
        with self.assertRaisesRegex(RuntimeError, "closed"):
            proj(lease, x)

    def test_session_cleans_abandoned_handles(self):
        image = pack(self.session, torch.randn(6, 32)).image
        baseline = cache_info(self.session, backend=True)
        with Session(self.session.library) as other:
            a = image.load(other)
            b = image.load(other)
            self.assertEqual(cache_info(self.session).images, 0)
            self.assertEqual(cache_info(other).images, 2)
            self.assertEqual(cache_info(self.session, backend=True).images, baseline.images + 2)
            a.close()
        self.assertTrue(b.closed)
        self.assertEqual(cache_info(self.session, backend=True).bytes, baseline.bytes)
        b.close()

    def test_admission(self):
        image = pack(self.session, torch.randn(4, 64)).image
        n = len(image.data)
        with Session(self.session.library, budget=Budget(staging_bytes=n * 2)) as other:
            lease = image.load(other)
            with self.assertRaises(ResourceError):
                image.load(other)
            with self.assertRaises(ResourceError):
                Projection()(lease, torch.randn(4, 64))
            self.assertEqual(cache_info(other).bytes, n)
            self.assertFalse(other.calls())
            lease.close()
        with Session(self.session.library, budget=Budget(staging_bytes=n - 1)) as other:
            with self.assertRaises(ResourceError):
                Image.read(other, image.data)

    def test_concurrent_use(self):
        image = pack(self.session, torch.randn(7, 16)).image
        dense = image.unpack(self.session)
        proj = Projection()
        inputs = [torch.randn(2, 16) for _ in range(10)]
        with image.load(self.session) as lease, ThreadPoolExecutor(max_workers=3) as queue:
            ys = list(queue.map(lambda x: proj(lease, x), inputs))
        for actual, x in zip(ys, inputs, strict=True):
            torch.testing.assert_close(actual, F.linear(x, dense))
        info = cache_info(self.session)
        self.assertEqual(info.successful_calls, 10)
        self.assertEqual(info.avoided_bytes, len(image.data) * 9)

    def test_bad_operand_recovery(self):
        image = pack(self.session, torch.randn(4, 8)).image
        with image.load(self.session) as lease:
            x = torch.randn(5, 8)
            for kwargs in (dict(gate=torch.ones(4)), dict(enabled=torch.ones(4)),
                           dict(enabled=torch.full((5,), 2, dtype=torch.uint8))):
                with self.assertRaises(ValueError):
                    Projection()(lease, x, **kwargs)
            with self.assertRaises(KernelError):
                Projection()(lease, x * torch.nan)
            self.assertEqual(cache_info(self.session).successful_calls, 0)
            Projection()(lease, x)
            self.assertEqual(cache_info(self.session).successful_calls, 1)
        for options in ({"alpha": 0.}, {"beta": 0.}, {"activation": "bogus"},
                        {"input_type": "int4"}, {"partitions": False}, {"precast": True}):
            with self.assertRaises(ValueError):
                Projection(**options)


class Modules(KernelCase):
    def test_adapter_and_merged_export(self):
        base = nn.Linear(12, 5)
        layer = Linear.from_linear(self.session, base, Format("nf4"), train_bias=True,
                                   rank=3, adapter_scale=.5, projection=Projection(alpha=1.25))
        self.assertIsNot(layer.bias, base.bias)
        with torch.no_grad():
            layer.up.normal_()
        x = torch.randn(2, 3, 12)
        z = layer(x)
        exported = layer.export_linear()
        self.check_close(z, exported(x))
        z.square().sum().backward()
        self.assertIsNone(base.weight.grad)
        self.assertTrue(all(p.grad is not None for p in layer.parameters()))
        new, error = layer.merge(Format("signed", 5, 6, 6))
        self.assertEqual(error.squared_error, 0.)
        self.assertFalse(new.rank)
        self.check_close(new(x), z)
        self.assertEqual(cache_info(self.session).images, 2)
        release(nn.ModuleList([layer, new]))
        self.assertEqual(cache_info(self.session).images, 0)
        self.check_close(layer(x), exported(x))

    def test_adapter_epilogue(self):
        layer = Linear.from_linear(self.session, nn.Linear(8, 6), rank=2, train_bias=True,
                                   projection=Projection("sigmoid", beta=-.75))
        with torch.no_grad():
            layer.up.normal_()
        w = layer.dense_weight()
        b = layer.bias.detach().clone()
        layer.to(self.device)
        gate, residual = torch.randn(2, 3, 6), torch.randn(2, 3, 6)
        x = torch.randn(2, 3, 8)
        mask = torch.rand(2, 3) > .4
        y = layer(x.to(self.device), enabled=mask.to(self.device), gate=gate.to(self.device),
                  residual=residual.to(self.device))
        expected = torch.where(mask.unsqueeze(-1), F.linear(x, w, b).sigmoid() * gate - .75 * residual, 0.)
        self.check_close(y, expected)
        y.cpu().sum().backward()
        for value in layer.parameters():
            self.assertTrue(value.grad.cpu().isfinite().all())
        with self.assertRaises(ValueError):
            layer.export_linear()

    def test_rebind_preserves_pending_graph(self):
        layer = Linear.from_linear(self.session, nn.Linear(8, 6))
        x = torch.randn(4, 8, requires_grad=True)
        a = layer(x)
        with Session(self.session.library) as other:
            bind(layer, other)
            b = layer(x)
            self.check_close(a, b)
            self.assertEqual(cache_info(other).images, 1)
            self.assertEqual(cache_info(self.session).images, 1)
            (a + b).sum().backward()
            self.assertEqual(other.stats()["pullbacks"], 1)
            self.assertEqual(self.session.stats()["pullbacks"], 1)
        layer.release()
        self.assertEqual(cache_info(self.session).images, 0)

    def test_checkpoint(self):
        a = Linear.from_linear(self.session, nn.Linear(6, 7), Format("nf4"), rank=2)
        b = Linear.from_linear(self.session, nn.Linear(6, 7), Format("affine", 3), rank=2)
        x = torch.randn(3, 6)
        before = b.resident
        stream = io.BytesIO()
        torch.save(a.state_dict(), stream)
        stream.seek(0)
        state = torch.load(stream, weights_only=True)
        b.load_state_dict(state)
        self.assertTrue(before.closed)
        self.check_close(a(x), b(x))
        prior = b.resident
        state["_extra_state"]["image"][0] = 0
        state["bias"] = torch.full_like(state["bias"], 123.)
        state["up"] = torch.full_like(state["up"], 5.)
        with self.assertRaises(KernelError):
            b.load_state_dict(state)
        self.assertIs(prior, b.resident)
        self.check_close(a(x), b(x))
        bad = Linear.from_linear(self.session, nn.Linear(6, 7), rank=2, adapter_scale=2.)
        with self.assertRaises(ValueError):
            b.set_extra_state(bad.get_extra_state())

    def test_inference_and_training(self):
        layer = Linear.from_linear(self.session, nn.Linear(8, 6), rank=2)
        x = torch.randn(4, 8)
        with torch.inference_mode():
            target = layer(x)
        out = layer(x)
        self.check_close(target, out)
        optimizer = torch.optim.SGD(layer.parameters(), lr=.05)
        out.square().mean().backward()
        optimizer.step()
        self.assertLess(layer(x).square().mean().item(), out.square().mean().item())
        self.assertEqual(cache_info(self.session).images, 1)


class Calibration(KernelCase):
    def test_extreme_partial_objective_gap(self):
        base, = evaluate(self.session, nn.Linear(5, 4), [Format()])
        large = float(2 ** 54)
        options = (
            replace(base, name="a", nbytes=1, score=large),
            replace(base, name="b", nbytes=1, score=2.),
            replace(base, name="b", nbytes=2, score=1.),
            replace(base, name="c", nbytes=1, score=1.),
        )
        curve = frontier(options)
        self.assertEqual(curve.select(4)[1], options[2])
        self.assertEqual(curve.summary(), ((3, large + 4.), (4, large)))

    def test_profile_aggregation(self):
        x = torch.tensor([[1., 4., 5.], [2., 2., 1.], [4., 0., 2.]])
        left = Observer(3, chunk_rows=1)
        right = Observer(3)
        left.update(x[:1])
        right.update(x[1:].to(self.device))
        left.merge(right.snapshot())
        result = left.snapshot()
        self.assertEqual(result.count, 3)
        self.assertEqual(result.squares, (21., 20., 30.))
        self.assertEqual(result.peaks, (4., 4., 5.))
        self.assertEqual(result.order().tolist(), [2, 0, 1])
        torch.testing.assert_close(result.importance(), x.square().sum(0) / 30)
        with self.assertRaises(ValueError):
            left.update(x * torch.nan)
        self.assertEqual(result, left.snapshot())
        left.reset()
        with self.assertRaises(ValueError):
            left.snapshot()
        x[1] = torch.nan
        self.assertEqual(left.update(x, enabled=torch.tensor([True, False, True])), 2)
        self.assertEqual(left.snapshot().squares, (17., 16., 29.))

    def test_hooks_and_aliases(self):
        layer = nn.Linear(17, 17)
        model = nn.Sequential(layer, nn.ReLU(), layer)
        x = torch.randn(2, 4, 17)
        with observe(model) as observers:
            model(x)
            layer(input=x)
        stats = profiles(observers)
        self.assertEqual(stats.keys(), {"0"})
        self.assertEqual(stats["0"].count, 24)
        with self.assertRaises(RuntimeError):
            with observe(model):
                raise RuntimeError("failed evaluation")
        self.assertFalse(layer._forward_pre_hooks)
        selection = allocate(self.session, model, [Format("nf4"), Format("affine", 8)], 2000,
                             profiles=stats, ordered=True)
        self.assertTrue(selection.records()[0]["ordered"])
        selection.install(self.session, model)
        self.assertIs(model[0], model[2])
        self.assertIsInstance(model[0], Linear)
        dense = model[0].export_linear()
        self.check_close(model(x), dense(dense(x).relu()))
        self.assertEqual(cache_info(self.session).images, 1)
        self.assertEqual(cache_info(self.session).avoided_bytes, selection.nbytes)

    def test_knapsack(self):
        model = nn.Sequential(nn.Linear(19, 23), nn.SiLU(), nn.Linear(23, 13), nn.Linear(13, 11))
        formats = [Format("signed", 2), Format("affine", 3), Format(), Format("affine", 8)]
        x = torch.randn(2, 3, 19)
        with observe(model) as observers:
            model(x)
        samples = profiles(observers)
        trials = evaluate(self.session, model, formats, profiles=samples)
        curve = frontier(trials)
        self.assertGreater(len(curve.points), 2)
        combinations = list(itertools.product(*([c for c in trials if c.name == name] for name in samples)))
        for budget in {sum(c.nbytes for c in option) for option in combinations}:
            expected = min((sum(c.score for c in choice), sum(c.nbytes for c in choice))
                           for choice in combinations if sum(c.nbytes for c in choice) <= budget)
            winners = curve.select(budget)
            self.assertAlmostEqual(sum(c.score for c in winners), expected[0])
            self.assertEqual(sum(c.nbytes for c in winners), expected[1])
            self.assertEqual(winners, frontier(trials, budget=budget).select(budget))
        usage, loss = curve.summary()[1]
        chosen = materialize(self.session, model, curve.select(usage), profiles=samples)
        self.assertAlmostEqual(chosen.score, loss)
        self.assertEqual(chosen.nbytes, usage)
        self.assertEqual(len(chosen.records()), len(samples))
        with self.assertRaises(ResourceError):
            curve.select(1)
        for kwargs in (dict(max_states=1), dict(max_transitions=2), dict(budget=1)):
            with self.assertRaises(ResourceError):
                frontier(trials, **kwargs)
        with torch.no_grad():
            model[0].weight.add_(1.)
        with self.assertRaisesRegex(ValueError, "changed"):
            materialize(self.session, model, curve.select(usage), profiles=samples)
        self.assertIsInstance(model[0], nn.Linear)

    def test_transaction(self):
        model = nn.Sequential(nn.Linear(11, 7), nn.Linear(7, 5))
        options = [Format(), Format("affine", 6)]
        choice = allocate(self.session, model, options, 4096)
        model[1] = nn.Linear(7, 6)
        with self.assertRaises(ValueError):
            choice.install(self.session, model)
        self.assertIs(type(model[0]), nn.Linear)
        selective = allocate(self.session, model, options, 4096, names=["1"])
        selective.install(self.session, model)
        self.assertIs(type(model[0]), nn.Linear)
        self.assertIs(type(model[1]), Linear)
        root = allocate(self.session, model[0], options, 4096)
        self.assertIsInstance(root.install(self.session, model[0]), Linear)
