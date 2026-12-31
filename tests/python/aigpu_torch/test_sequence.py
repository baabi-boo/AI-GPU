# SPDX-License-Identifier: Apache-2.0
"""End-state, gradient, chunking and checkpoint tests for sequence layers."""

import torch
import torch.nn.functional as F

from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.nn import bind
from aigpu_torch.qkv import Documents
from aigpu_torch.sequence import (
    Boundaries, Causal, Dynamics, Filter, Geometry, Layout, Mixer, Scan, State, Stream,
)
from kernel_case import KernelCase
from sequence_roundtrip import causal_reference, run, scan_reference


def sample(*dims):
    return (torch.randn(*dims) * .45).requires_grad_()


def trajectory(tokens=7, channels=8):
    return dict(input=sample(2, tokens, channels), initial=sample(2, channels, 3),
                delta=sample(2, tokens, 4), bias=sample(4), a=sample(4),
                b=sample(2, tokens, 2, 3), c=sample(2, tokens, 2, 3), skip=sample(channels),
                gate=sample(2, tokens, channels), enabled=torch.rand(2, tokens) < .8,
                reset=torch.rand(2, tokens) < .3)


def sequence():
    return dict(input=sample(2, 7, 4), initial=sample(2, 4, 6), bias=sample(6),
                filter=sample(6, 2, 4), input_gate=sample(2, 7, 4), gate=sample(2, 7, 6),
                residual=sample(2, 7, 6), enabled=torch.rand(2, 7) < .8, reset=torch.rand(2, 7) < .25)


def flatten(r):
    return torch.cat([r.output.flatten(), r.carry().flatten()])


class StatefulKernels(KernelCase):
    def compare_results(self, values, reference, spec, stream=None):
        def actual(**kw):
            if stream is None:
                return flatten(spec(self.session, **kw, final=True))
            return flatten(stream(self.session, spec, **kw, final=True))

        return self.compare(values, lambda **kw: flatten(reference(spec, **kw, final=True)), actual)

    def test_grouped_and_diagonal(self):
        for i in range(8):
            options = Scan(exact_hold=bool(i & 1), head_skip=bool(i & 2), checkpoint=3,
                           minimum=.5, maximum=.93)
            with self.subTest(i=i):
                v = trajectory()
                if options.head_skip:
                    v["skip"] = sample(4)
                if i & 4:
                    v["a"] = sample(4, 3)
                if i & 2:
                    v["c"] = sample(8, 3)
                if i & 1:
                    v["b"] = sample(8, 3)
                self.compare_results(v, scan_reference, options)
                self.compare_results(v, scan_reference, options, Stream(3))

    def test_direct_rates_and_limits(self):
        data = trajectory()
        data["a"] = torch.tensor([0., -1., -.05, 0.], requires_grad=True)
        data["delta"] = torch.full((2, 7, 4), .5, requires_grad=True)
        data.pop("bias")
        spec = Scan(log_a=False, softplus=False, exact_hold=True, minimum=.5, maximum=1.)
        self.compare_results(data, scan_reference, spec)
        error = data.copy()
        error["enabled"] = torch.ones_like(data["enabled"])
        error["a"] = torch.ones(4)
        with self.assertRaises(KernelError):
            spec(self.session, **error)
        self.assertTrue(torch.isfinite(spec(self.session, **data).output).all())

    def test_gradient_subsets(self):
        for values, reference, op in ((trajectory(), scan_reference, Scan(checkpoint=3)),
                                      (sequence(), causal_reference, Causal(2, 2))):
            for key, value in values.items():
                if not value.requires_grad:
                    continue
                with self.subTest(op=op, key=key):
                    v = {k: t.detach().requires_grad_(k == key) for k, t in values.items()}
                    self.compare_results(v, reference, op, Stream(4))

    def test_negative_unbounded_duration(self):
        data = trajectory()
        data.pop("bias")
        data["delta"] = torch.full((2, 7, 4), .5)
        data["delta"][0, 2, 1] = -.1
        data["enabled"][0, 2] = True
        direct = Scan(softplus=False)
        with self.assertRaises(ValueError):
            scan_reference(direct, **data)
        with self.assertRaises(KernelError):
            direct(self.session, **data)
        data["enabled"][0, 2] = False
        self.compare_results(data, scan_reference, direct)

    def test_saves_only_required_tape(self):
        full = Scan()
        small = Scan(checkpoint="auto")
        for n in range(1, 512):
            interval = small.interval(n)
            rows = (n + interval - 1) // interval + interval - 1 if interval else n
            self.assertEqual(rows, min([n] + [(n + k - 1) // k + k - 1 for k in range(2, n)]))
        values = trajectory(67)
        self.assertLess(small.estimate(self.session, **values).staging,
                        full.estimate(self.session, **values).staging)
        self.assertEqual(small.estimate(self.session, **values, gradients=("gate",)),
                         full.estimate(self.session, **values, gradients=("gate",)))
        self.assertEqual(self.session.stats()["attempted"], 0)

    def test_gated_filter_reset_replay(self):
        for activation in ("identity", "silu", "gelu", "gelu_tanh", "sigmoid", "squared_relu", "relu"):
            with self.subTest(activation=activation):
                data = sequence()
                data["reset"][:, 3] = True
                data["enabled"][0] = False
                data["enabled"][1, 3] = True
                op = Causal(2, 2, activation, "sigmoid", "silu", -.5, recompute=True)
                self.compare_results(data, causal_reference, op)
                self.compare_results(data, causal_reference, op, Stream(2))

    def test_disabled_entire_batch_and_only_terminal_upstream(self):
        v = trajectory()
        v["enabled"].fill_(False)
        result = Stream(1)(self.session, Scan(), **v, final=True)
        self.check_close(result.carry(), v["initial"], atol=0., rtol=0.)
        self.assertFalse(result.output.any())
        self.assertFalse(result.carry(detach=True).requires_grad)
        result.carry().sum().backward()
        self.check_close(v["initial"].grad, torch.ones_like(v["initial"]))
        self.assertFalse(v["input"].grad.any())

    def test_truncated_backpropagation(self):
        x = torch.ones((1, 8, 1), requires_grad=True)
        k = torch.ones((1, 1, 6))
        initial = sample(1, 1, 5)
        history = Stream(3, detach=True)(self.session, Causal(), x, k, initial=initial, final=True)
        history.carry().sum().backward()
        self.check_close(x.grad.flatten(), torch.tensor([0., 0., 0., 0., 0., 0., 1., 1.]))
        self.assertIsNone(initial.grad)
        Stream(2, detach=True)(self.session, Causal(), x, k, initial=initial).output[0, 0].backward()
        self.check_close(initial.grad, torch.ones_like(initial))

    def test_budget_includes_carried_gradients(self):
        values = trajectory(13)
        values.pop("initial")
        constrained = Stream(4).estimate(self.session, Scan(), **values, final=True)
        self.assertEqual(constrained.calls, 4)
        self.assertEqual(constrained.last.tokens, 1)
        self.assertTrue(constrained.body.initial)
        with Session(self.session.library, budget=Budget(staging_bytes=constrained.peak_staging)) as session:
            with self.assertRaises(ResourceError):
                Stream(adaptive=False)(session, Scan(), **values, final=True)
            self.assertEqual(session.stats()["attempted"], 0)
            plan = Stream().estimate(session, Scan(), **values, final=True)
            result = Stream()(session, Scan(), **values, final=True)
            reference = scan_reference(Scan(), **values, final=True)
            self.check_close(flatten(result), flatten(reference))
            result.output.sum().backward()
            self.assertEqual(session.stats()["completed"], 2 * plan.calls)
            self.assertEqual(session.stats()["peak_staging"], plan.peak_staging)
        with Session(self.session.library, budget=Budget(staging_bytes=8)) as session:
            with self.assertRaises(ResourceError):
                Stream()(session, Scan(), **values)
            self.assertEqual(session.stats()["attempted"], 0)

    def test_half_parameter_cancellation(self):
        x = torch.tensor([[[500.], [-500.]]])
        weight = torch.ones((1, 1, 1), dtype=torch.float16, requires_grad=True)
        result = Stream(1)(self.session, Causal(), x, weight)
        result.output.backward(torch.full_like(x, 500.))
        self.assertEqual(weight.grad.item(), 0.)
        with self.assertRaises(ValueError):
            result.carry()

    def test_binary_mask_and_version(self):
        values = sequence()
        values["reset"] = torch.full((2, 7), 2, dtype=torch.uint8)
        with self.assertRaises(ValueError):
            Causal(2, 2)(self.session, **values)
        values["reset"].zero_()
        r = Causal(2, 2)(self.session, **values, final=True)
        values["enabled"].logical_not_()
        with self.assertRaises(RuntimeError):
            r.output.sum().backward()

    def test_reject_dimension_errors(self):
        for options in (dict(checkpoint=1), dict(minimum=3., maximum=1.), dict(softplus=1)):
            with self.assertRaises(ValueError):
                Scan(**options)
        for options in (dict(groups=0), dict(beta=0.), dict(activation="unknown")):
            with self.assertRaises(ValueError):
                Causal(**options)
        for key, val in (("input", sample(2, 7, 7)), ("c", sample(2, 7, 4, 3)),
                         ("b", sample(2, 7, 3)), ("a", sample(8)), ("enabled", torch.ones(2, 7)),
                         ("initial", sample(2, 3, 8)), ("gate", sample(2, 6, 8))):
            with self.subTest(key=key), self.assertRaises(ValueError):
                Scan()(self.session, **{**trajectory(), key: val})
        with self.assertRaises(ValueError):
            Causal()(self.session, sample(2, 3, 2), sample(4, 2, 1), final=True)
        with self.assertRaises(ValueError):
            Stream(1).estimate(self.session, Scan(), **trajectory(), gradients=("enabled",))


class SequenceLayers(KernelCase):
    def test_filter_from_conv(self):
        original = torch.nn.Conv1d(4, 6, 4, groups=2, dilation=2)
        layer = Filter.from_conv(self.session, original, share=True)
        copied = Filter.from_conv(self.session, original, stream=Stream(3))
        self.assertIs(layer.weight, original.weight)
        self.assertIsNot(copied.weight, layer.weight)
        x = sample(2, 10, 4)
        target = original(F.pad(x.transpose(1, 2), (6, 0))).transpose(1, 2)
        self.check_close(layer(x).output, target)
        self.check_close(copied(x).output, target)
        self.assertEqual(copied.estimate(x).calls, 4)
        with self.assertRaises(ValueError):
            Filter.from_conv(self.session, torch.nn.Conv1d(4, 4, 2, stride=2))
        with self.assertRaises(ValueError):
            layer.load_state_dict(Filter(self.session, 4, 4, output=6, spec=Causal(2)).state_dict())

    def test_fixed_dynamics(self):
        op = Dynamics(self.session, 8, 3, heads=4, fixed_b=True, fixed_c=True, dt_min=.01, dt_max=.01)
        self.check_close(F.softplus(op.dt_bias), torch.full((4,), .01))
        x, dt = sample(2, 7, 8), sample(2, 7, 4)
        y = op(x, dt, final=True)
        y.output.sum().backward()
        self.assertTrue(all(p.grad is not None for p in op.parameters()))
        self.assertEqual(op.estimate(x, dt, final=True).first.backward, self.session.calls()[-1].footprint)
        with self.assertRaises(ValueError):
            op(x, dt, b=sample(2, 7, 1, 3))
        with self.assertRaises(ValueError):
            Dynamics(self.session, 8, 3, heads=4)(sample(2, 7, 4), dt,
                                                    sample(2, 7, 1, 3), sample(2, 7, 1, 3))
        with self.assertRaises(ValueError):
            Dynamics(self.session, 8, 3, spec=Scan(log_a=False))

    def test_history_repacking(self):
        state = Geometry(4, 3, 7, 2).zeros(3)
        state.scan.normal_().requires_grad_()
        state.history.normal_().requires_grad_()
        a, b = state.chunks([1, 2])
        joined = State.join([b, a])
        expected = state.select([1, 2, 0])
        self.check_close(joined.scan, expected.scan)
        self.check_close(joined.history, expected.history)
        fork = joined.select(torch.tensor([2, 2, 0, 1]))
        fork.scan.sum().backward()
        self.check_close(state.scan.grad[:, 0, 0], torch.tensor([2., 1., 1.]))
        snapshot = fork.snapshot(device=self.device).snapshot(device="cpu")
        fork.detach().scan.zero_()
        self.assertTrue(snapshot.scan.any())
        self.assertFalse(snapshot.scan.requires_grad)
        with self.assertRaises(ValueError):
            state.select([3])
        with self.assertRaises(ResourceError):
            State.join([a, b], max_bytes=state.nbytes - 1)
        with self.assertRaises(ResourceError):
            state.select([0, 1], max_bytes=4)
        with self.assertRaises(ValueError):
            State.join((state, State(state.scan)))

    def test_packed_document_isolation(self):
        docs = Documents([[3, 2], [4], []], time=7)
        controls = Boundaries.packed(docs)
        layer = Mixer(self.session, Layout(4, 8, 2, 4, 2, bias=True), stream=Stream(3))
        x = sample(*docs.shape, 4)
        y = layer(x, boundaries=controls, state=layer.zero_state(3), residual=x, final=True)
        isolated = [layer(u[None], residual=u[None]).output[0] for u in docs.split(x)]
        self.check_close(y.output, docs.assemble(isolated))
        self.assertFalse(y.state.history[2].any())
        self.assertFalse(y.state.scan[2].any())
        y.output[0, 3:].sum().backward()
        self.assertFalse(x.grad[0, :3].any())
        self.assertTrue(x.grad[0, 3:5].any())

    def test_full_vs_explicit_carry_and_reload(self):
        for kernel in (1, 4):
            layout = Layout(4, 8, 2, 4, kernel=kernel)
            layer = Mixer(self.session, layout)
            controls = Boundaries.packed(Documents([[5, 2], [2, 3]], time=7), carry_first=True)
            x = sample(2, 7, 4)
            y = layer(x, boundaries=controls, final=True)
            first = layer(x[:, :3], boundaries=controls.span(0, 3), final=True)
            copy = Mixer(self.session, layout, stream=Stream(1))
            copy.load_state_dict(layer.state_dict())
            second = copy(x[:, 3:], state=first.carry(), boundaries=controls.span(3, 7), final=True)
            self.check_close(torch.cat((first.output, second.output), 1), y.output)
            self.check_close(second.state.scan, y.state.scan)
            if kernel > 1:
                self.check_close(second.state.history, y.state.history)
            else:
                self.assertIsNone(second.state.history)
            with self.assertRaises(ResourceError):
                layer.zero_state(4, max_bytes=2)
            with self.assertRaises(ValueError):
                layer(x, state=layer.zero_state(3))

    def test_mixed_dtype_and_rebinding(self):
        layer = Mixer(self.session, Layout(4, 8, 2, 4), device=self.device, dtype=torch.bfloat16)
        x = sample(2, 5, 4).to(device=self.device, dtype=torch.bfloat16)
        with Session(self.session.library) as second:
            bind(layer, second)
            value = layer(x, final=True)
            self.assertEqual(value.output.dtype, torch.bfloat16)
            self.assertEqual(value.state.scan.dtype, torch.float32)
            self.assertEqual(value.state.history.dtype, torch.float32)
            value.output.sum().backward()
            self.assertEqual(second.stats()["completed"], 10)
        self.assertEqual(self.session.stats()["attempted"], 0)

    def test_import_all_or_nothing(self):
        cfg = dict(model_type="mamba2", hidden_size=4, expand=2, num_heads=4, head_dim=2,
                   state_size=3, n_groups=2, use_bias=True)
        layout = Layout.from_config(cfg)
        layer = Mixer(self.session, layout)
        second = Mixer(self.session, layout)
        weights = layer.export_weights(prefix="a.")
        old = second.export_weights(prefix="a.")
        with self.assertRaises(ValueError):
            second.import_weights({**weights, "a.conv1d.bias": torch.full_like(weights["a.conv1d.bias"], torch.inf)},
                                  prefix="a.")
        for key, v in second.export_weights(prefix="a.").items():
            self.check_close(v, old[key], atol=0., rtol=0.)
        second.import_weights(weights, prefix="a.")
        for key, v in second.export_weights(prefix="a.").items():
            self.check_close(v, weights[key], atol=0., rtol=0.)
        with self.assertRaises(ValueError):
            Layout.from_config({**cfg, "head_dim": 3})
        with self.assertRaises(ValueError):
            Layout.from_config({**cfg, "time_step_limit": [0, 0]})

    def test_end_to_end(self):
        result = run(self.session)
        self.assertLess(max(result["gradients"].values()), 1.e-5)
