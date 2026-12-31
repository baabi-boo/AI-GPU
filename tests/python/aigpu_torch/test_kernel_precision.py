# SPDX-License-Identifier: Apache-2.0
"""Independent PyTorch decoders, delayed scale decisions and transactional state."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import io
import json
import math

import torch

from kernel_case import KernelCase, LIBRARY
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.nn import bind, sessions
from aigpu_torch.precision import (
    FORMATS, History, Plane, Quantizer, Recipe, ScaleBank, banks, encode,
    encoding, estimate, report, set_phase,
)


class Planes(KernelCase):
    def test_formats_and_uneven_multidimensional_lines(self):
        for fmt in FORMATS:
            data = torch.randn(39, 3, 11, device=self.device).permute(1, 2, 0)
            recipe = Recipe(fmt, mode="current")
            with self.subTest(format=fmt):
                result = encode(self.session, data, recipe, columns=True, restore_columns=True)
                for plane, reference, stats in ((result.rows, result.restored, result.report.rows),
                                                (result.columns, result.restored_columns, result.report.columns)):
                    decoded = plane.dequantize(chunk=1)
                    self.check_close(decoded, reference, atol=0, rtol=0)
                    self.check_close(plane.transpose().dequantize(), decoded.flatten(0, 1).T, atol=0, rtol=0)
                    sliced = plane.select_lines(1, 2)
                    matrix = decoded.reshape(33, 39)
                    expected = matrix[:, 1:3] if plane.column_major else matrix[1:3]
                    self.check_close(sliced.dequantize(), expected, atol=0, rtol=0)
                    self.assertEqual(stats.max_error, (data.cpu() - reference).abs().max().item())
                    self.assertEqual(stats.zeros, (reference == 0).sum().item())
                    self.assertEqual(stats.relative_error, stats.max_error / stats.peak)
                    self.assertEqual(plane.nbytes, plane.physical[0] *
                                     sum(encoding(fmt).pitch(plane.physical[1])))
                    self.assertEqual(plane.codes().shape, data.shape)
                    self.assertTrue(bool((plane.codes() < 1 << encoding(fmt).bits).all()))

    def test_independent_torch_casts(self):
        values = torch.tensor([[-0., 0., 1., 4., 1.0625, 1.125, 1.375, 1.875, 1.9375],
                               [-.00003, .00005, -1., -2., -3., -4., 5., 0., 12.]])
        for fmt in ("e4m3fn", "e5m2", "fp16", "bf16"):
            kind = encoding(fmt).torch_type
            codes = values.to(kind).view(torch.uint8 if kind.itemsize == 1 else torch.uint16)
            result = encode(self.session, values, Recipe(fmt, mode="fixed", initial=1.), restore=False)
            self.assertIsNone(result.restored)
            self.assertTrue(torch.equal(result.rows.codes(), codes.to(torch.int32)))
            self.check_close(result.decode(), values.to(kind).float(), atol=0, rtol=0)
            self.assertTrue(torch.signbit(result.decode()[0, 0]))
            self.assertIsNone(result.report.columns)
            with self.assertRaises(ValueError):
                result.decode(columns=True)

    def test_independent_integer_clipping(self):
        values = torch.arange(-520., 520.5, .5)
        for fmt, high in (("int4", 7), ("int8", 127)):
            trial = encode(self.session, values, Recipe(fmt, mode="fixed", initial=2.))
            ref = torch.round(values / 2.).clamp(-1 - high, high) * 2.
            self.check_close(trial.decode(), ref, atol=0, rtol=0)
            self.assertEqual(trial.report.rows.underflow, 4)
            clips = (values < (-1 - high) * 2.) | (values > high * 2.)
            self.assertEqual(trial.report.rows.clipped_fraction, clips.sum().item() / len(values))

    def test_weights_only_archive(self):
        result = encode(self.session, torch.randn(2, 39), Recipe("mxe3m2"), columns=True, restore=False)
        archive = io.BytesIO()
        torch.save(result.columns.as_record(), archive)
        archive.seek(0)
        state = torch.load(archive, weights_only=True)
        recovered = Plane.from_record(state)
        self.check_close(recovered.dequantize(), result.decode(columns=True), atol=0, rtol=0)
        state["payload"].zero_()
        self.assertFalse(torch.equal(recovered.payload, state["payload"]))
        self.assertEqual(result.history, History.from_record(result.history.as_record()))

    def test_malformed_packed_records(self):
        def plane(fmt):
            return encode(self.session, torch.ones(1, 3), Recipe(fmt)).rows.as_record()

        for fmt, key, index, code in (
            ("int4", "payload", -1, 0xA0), ("mxe2m3", "payload", 2, 4),
            ("mxfp4", "payload", -1, 1), ("mxe4m3fn", "scales", 0, 255),
            ("nvfp4", "scales", 0, 0), ("nvfp4", "scales", 0, 128),
            ("e4m3fn", "payload", 0, 127), ("e5m2", "payload", 0, 124),
        ):
            state = plane(fmt)
            state[key][0, index] = code
            with self.subTest(fmt=fmt), self.assertRaises(ValueError):
                Plane.from_record(state)
        for key, bad in (("version", True), ("scale", -1), ("payload", torch.empty(1, 3)),
                         ("shape", (1, 1)), ("scales", torch.zeros(1, 1, dtype=torch.uint8))):
            state = plane("e5m2")
            state[key] = bad
            with self.assertRaises(ValueError):
                Plane.from_record(state)

    def test_resource_admission(self):
        source = torch.randn(3, 5)
        options = dict(peers=(1., 2.), columns=True, restore_columns=True)
        recipe = Recipe("mxfp4")
        need = estimate(self.session, source.shape, recipe, **options)
        self.assertEqual(self.session.stats()["attempted"], 0)
        with Session(LIBRARY, budget=Budget(staging_bytes=need.staging - 1)) as limited:
            with self.assertRaises(ResourceError):
                encode(limited, source, recipe, **options)
            self.assertEqual(limited.stats()["attempted"], 0)
        with Session(LIBRARY, budget=Budget(staging_bytes=need.staging)) as exact:
            result = encode(exact, source, recipe, **options)
            self.assertEqual(need, result.report.footprint)
            self.assertGreaterEqual(need.scratch,
                                    result.rows.nbytes + result.columns.nbytes + 2 * source.nbytes)

    def test_recipe_failure_modes(self):
        for kwargs in (dict(format="fp4"), dict(power_of_two=True, initial=3.),
                       dict(mode="fixed"), dict(mode="current", interval=2),
                       dict(history=4097), dict(margin=32), dict(minimum=4., maximum=2.),
                       dict(mode="fixed", initial=.125, margin=1), dict(initial=torch.inf)):
            with self.assertRaises(ValueError):
                Recipe(**kwargs)
        for value in (torch.ones(3, dtype=torch.float64), torch.tensor(1.), torch.empty(0, 1)):
            with self.assertRaises(ValueError):
                encode(self.session, value, Recipe())
        with self.assertRaises(ValueError):
            encode(self.session, torch.ones(5), Recipe("bf16", initial=2.))
        with self.assertRaises(ValueError):
            encode(self.session, torch.ones(2), Recipe(), peers=[-.25])
        with self.assertRaises(ValueError):
            encode(self.session, torch.ones(2), Recipe(), restore_columns=True)
        with self.assertRaises(KernelError):
            encode(self.session, torch.ones(2), Recipe(minimum=1.25, maximum=1.75, power_of_two=True))


class Decisions(KernelCase):
    def test_max_last_rms_window_and_peers(self):
        for kind in ("delayed_max", "delayed_last", "delayed_rms"):
            recipe = Recipe(mode=kind, interval=2, history=3, initial=1.)
            history = recipe.start()
            observations = []
            for step, local in enumerate((2., 0., 500., 700., 3., 4., 0., 0., 0., 0.), start=1):
                peers = (8., 14.) if step == 1 else ()
                observations.append(max((local, *peers)))
                window = observations[-3:]
                result = encode(self.session, torch.tensor([-local]), history, peers=peers)
                native = result.report
                self.assertEqual(native.step, step)
                self.assertEqual(native.used_scale, history.scale)
                self.assertEqual(result.rows.scale, history.scale)
                self.assertEqual(result.history.recent, tuple(window))
                if kind == "delayed_max":
                    reference = max(window)
                elif kind == "delayed_last":
                    reference = window[-1]
                else:
                    reference = math.sqrt(sum(v * v for v in window) / len(window))
                self.assertEqual(native.reference, torch.tensor(reference).item())
                if step % 2 or not reference:
                    self.assertEqual(native.next_scale, history.scale)
                else:
                    self.assertGreaterEqual(native.next_scale, native.reference / 448.)
                    lower = torch.nextafter(torch.tensor(native.next_scale), torch.tensor(0.))
                    self.assertLess(lower.item(), native.reference / 448.)
                history = result.history

    def test_bounds_power_and_current_zero(self):
        current = Recipe(mode="current", minimum=.1, maximum=3., margin=1, power_of_two=True)
        for peak, expected in ((1., .125), (40., .25), (0., .25), (3000., 2.), (0., 2.)):
            result = encode(self.session, torch.tensor([peak]), current)
            self.assertEqual(result.report.used_scale, expected)
            current = result.history
        cold = encode(self.session, torch.zeros(1), Recipe())
        self.assertEqual(cold.history.scale, 1.)
        self.assertEqual(cold.report.rows.relative_error, 0.)


class Streams(KernelCase):
    def test_autograd_streams_and_phases(self):
        recipe = Recipe("e4m3fn", mode="fixed", initial=.125)
        gradient = Recipe("e5m2", mode="fixed", initial=.5)
        quant = Quantizer(self.session, recipe, gradient=gradient, gradient_columns=True)
        self.assertEqual(sessions(quant), (self.session,))
        self.assertEqual(banks(quant), {"bank": quant.bank})
        for phase, steps in (("train", 1), ("calibrate", 2), ("frozen", 2), ("off", 2)):
            set_phase(quant, phase)
            values = torch.randn(3, 9, device=self.device, requires_grad=True)
            upstream = torch.randn_like(values)
            result = quant(values, peers=(8.,), gradient_peers=(4.,))
            result.backward(upstream)
            expected, adjoint = values.detach().cpu(), upstream.cpu()
            if phase in ("train", "frozen"):
                expected = (expected * 8).to(torch.float8_e4m3fn).float() / 8.
                adjoint = (adjoint * 2).to(torch.float8_e5m2).float() / 2.
            self.check_close(result, expected, atol=0, rtol=0)
            self.check_close(values.grad, adjoint, atol=0, rtol=0)
            self.assertTrue(all(x.steps == steps for x in quant.bank.histories().values()))
            json.dumps(report(quant), allow_nan=False)
        self.assertFalse(quant.bank.reports())

    def test_failed_freeze_and_cast_keep_all_channels(self):
        a = Quantizer(self.session, Recipe("mxfp4"))
        b = Quantizer(self.session, Recipe("nvfp4"))
        pair = torch.nn.Sequential(a, b)
        a(torch.ones(2))
        with self.assertRaises(ValueError):
            set_phase(pair, "frozen")
        self.assertEqual(a.phase, "train")
        self.assertEqual(b.phase, "train")
        pair(torch.ones(2))
        saved = deepcopy(pair.state_dict())
        with self.assertRaises(KernelError):
            a(torch.tensor([1., torch.nan]))
        self.assertEqual(saved, pair.state_dict())
        set_phase(pair, "frozen")
        with self.assertRaises(ValueError):
            b.bank.reset()
        set_phase(pair, "train")
        b.bank.reset("value")
        self.assertEqual(b.bank.histories()["value"].steps, 0)

    def test_independent_gradient_and_version(self):
        q = Quantizer(self.session, Recipe("int4"), columns=True)
        source = torch.randn(3, 16, device=self.device, dtype=torch.bfloat16, requires_grad=True)
        upstream = torch.randn_like(source)
        q(source).backward(upstream)
        self.check_close(source.grad, upstream, atol=0, rtol=0)
        with self.assertRaises(ValueError):
            q(source, gradient_peers=(1.,))
        gradient = Quantizer(self.session, Recipe(), gradient=Recipe("mxfp4"))
        for mutate in ("phase", "restore", "bind"):
            out = gradient(source)
            with Session(LIBRARY) as temporary:
                if mutate == "phase":
                    set_phase(gradient, "calibrate")
                elif mutate == "restore":
                    gradient.load_state_dict(gradient.state_dict())
                else:
                    bind(gradient, temporary)
                with self.assertRaisesRegex(RuntimeError, "configuration changed"):
                    out.backward(upstream)
            bind(gradient, self.session)
            set_phase(gradient, "train")
        self.assertEqual(gradient.bank.histories()["gradient"].steps, 0)

    def test_checkpoint_and_incomplete_records(self):
        q = Quantizer(self.session, Recipe("mxe2m3", interval=2), gradient=Recipe())
        q(torch.randn(2, 17, requires_grad=True)).sum().backward()
        stream = io.BytesIO()
        torch.save(q.state_dict(), stream)
        stream.seek(0)
        saved = torch.load(stream, weights_only=True)
        with Session(LIBRARY) as session:
            other = Quantizer(session, Recipe("mxe2m3", interval=2), gradient=Recipe())
            other.load_state_dict(saved)
            for _ in range(3):
                source = torch.randn(2, 17)
                self.check_close(other(source), q(source), atol=0, rtol=0)
            self.assertEqual(other.state_dict(), q.state_dict())
        previous = deepcopy(q.state_dict())
        for fault in ("keys", "scale", "future", "layout", "cold", "mode"):
            data = deepcopy(saved)
            item = data["bank._extra_state"]["histories"]["gradient"]
            if fault == "keys":
                del item["recipe"]["history"]
            elif fault == "scale":
                item["scale"] = 1e38
            elif fault == "future":
                item["ring"] = (1.,) * 16
            elif fault == "layout":
                data["_extra_state"]["columns"] = True
            elif fault == "mode":
                item["recipe"]["mode"] = "current"
            else:
                item["scale"] = 0.
            with self.assertRaises(ValueError):
                q.load_state_dict(data)
            self.assertEqual(previous, q.state_dict())

    def test_concurrent_calls(self):
        bank = ScaleBank(self.session, {"a": Recipe(history=32)})
        sources = [torch.tensor([float(i)]) for i in range(1, 33)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            out = list(pool.map(lambda x: bank.pack("a", x, restore=False), sources))
        self.assertEqual(sorted(v.history.steps for v in out), list(range(1, 33)))
        self.assertEqual(sorted(bank.histories()["a"].recent), list(range(1, 33)))
        self.assertEqual(bank.histories()["a"].steps, 32)
