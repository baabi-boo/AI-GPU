# SPDX-License-Identifier: Apache-2.0
"""Memory updates, checkpoint replay, recurrent gradients and grouped mixer layout."""

import itertools

import torch
import torch.nn.functional as F

from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.sequence import (
    Boundaries, Delta, DeltaLayout, DeltaMixer, State, Stream,
)
from delta_roundtrip import compare, exercise, reference, sample, vectors
from kernel_case import KernelCase
from sequence_roundtrip import causal_reference


def flatten(value):
    return torch.cat((value.output.flatten(), value.carry().flatten()))


class Recurrence(KernelCase):
    def test_example(self):
        report = exercise(self.session)
        self.assertEqual(len(report["errors"]), 12)
        self.assertEqual(report["stats"]["pullbacks"], 1)

    def test_all_combinations(self):
        for normalized, additive, keyed, learned in itertools.product((False, True), repeat=4):
            options = dict(normalize_q=normalized, normalize_k=not learned or normalized,
                           sigmoid_beta=normalized, softplus=learned, additive=additive,
                           silu_gate=keyed, scale=.71, checkpoint=3)
            spec = Delta(**options)
            data = vectors()
            if not keyed:
                data["decay"] = sample(2, 6, 4)
            if not learned:
                del data["log_a"], data["dt_bias"]
                data["decay"] = (-data["decay"].detach().abs()).requires_grad_()
            if not normalized:
                data["beta"] = (torch.rand(2, 6, 4) * 1.5).requires_grad_()
            with self.subTest(**options):
                self.compare(data, lambda **kw: flatten(reference(spec, **kw, final=True)),
                             lambda **kw: flatten(spec(self.session, **kw, final=True)))

    def test_all_gradient_subsets(self):
        spec = Delta(normalize_q=True, normalize_k=True, sigmoid_beta=True, softplus=True,
                     checkpoint="auto")
        for target in ("q", "k", "v", "initial", "gate", "dt_bias", "log_a", "decay", "beta", "value_decay"):
            data = vectors()
            for key, t in data.items():
                if t.is_floating_point():
                    t.requires_grad_(key == target)
            with self.subTest(gradient=target):
                spec.estimate(self.session, **data)
                self.compare(data, lambda **kw: reference(spec, **kw).output,
                             lambda **kw: spec(self.session, **kw).output)
                self.assertEqual(self.session.calls()[-1].gradients, (target,))

    def test_final_only_disabled(self):
        data = vectors()
        data["enabled"].fill_(False)
        data["reset"].fill_(True)
        result = Delta(softplus=True, sigmoid_beta=True)(self.session, **data, final=True)
        self.check_close(result.carry(), data["initial"])
        self.assertEqual(result.output.count_nonzero().item(), 0)
        result.final.sum().backward()
        for key, value in data.items():
            if value.requires_grad:
                torch.testing.assert_close(value.grad, torch.full_like(value, float(key == "initial")))

    def test_checkpoint_and_stream(self):
        spec = Delta(softplus=True, sigmoid_beta=True, normalize_k=True, normalize_q=True, checkpoint=2)
        options = vectors(tokens=13)
        target = reference(spec, **options, final=True)
        leaves = [v for v in options.values() if v.requires_grad]
        stream = Stream(max_tokens=5)
        planned = stream.estimate(self.session, spec, **options, final=True)
        self.assertEqual(planned.calls, 3)
        self.assertEqual([v.tokens for v in planned.windows], [5, 5, 3])
        out = stream(self.session, spec, **options, final=True)
        compare((out.output, out.carry()), (target.output, target.carry()), leaves)
        with Session(self.session.library, budget=Budget(staging_bytes=planned.peak_staging)) as limited:
            adaptive = Stream()
            schedule = adaptive.estimate(limited, spec, **options, final=True)
            self.assertGreater(schedule.calls, 1)
            again = adaptive(limited, spec, **options, final=True)
            self.check_close(again.output, out.output)
        with Session(self.session.library, budget=Budget(staging_bytes=80)) as tiny:
            with self.assertRaises(ResourceError):
                stream(tiny, spec, **options, final=True)
            self.assertFalse(tiny.calls())

    def test_detach(self):
        x = vectors()
        x["enabled"].fill_(True)
        x["reset"].zero_()
        rule = Delta(softplus=True, sigmoid_beta=True, normalize_k=True)
        y = Stream(2, detach=True)(self.session, rule, **x, final=True)
        y.final.sum().backward()
        self.assertFalse(x["v"].grad[:, :4].any())
        self.assertTrue(x["v"].grad[:, 4:].abs().max() > 0.)

    def test_plain_and_reduced(self):
        for dtype in (torch.float32, torch.float16, torch.bfloat16):
            data = {name: value.detach().to(dtype).requires_grad_() for name, value in
                    vectors(heads=2).items() if name in ("q", "k", "v")}
            op = Delta()
            result = op(self.session, **data, final=True)
            self.assertEqual(result.output.dtype, dtype)
            self.assertEqual(result.final.dtype, torch.float32)
            expected = reference(op, **data, final=True)
            self.check_close(result.output, expected.output, atol=.01, rtol=.01)
            self.check_close(result.final, expected.final)
            result.output.float().sum().backward()
            self.assertTrue(all(t.grad.dtype == dtype for t in data.values()))

    def test_shape_and_numerical_failures(self):
        for invalid in (dict(scale=0.), dict(epsilon=-1.), dict(checkpoint=1), dict(checkpoint=False),
                        dict(additive=1), dict(normalize_q="true")):
            with self.assertRaises(ValueError):
                Delta(**invalid)
        q, k, v = sample(1, 3, 2, 3), sample(1, 3, 2, 3), sample(1, 3, 4, 2)
        for op in (Delta(softplus=True), Delta(sigmoid_beta=True), Delta(silu_gate=True)):
            with self.assertRaises(ValueError):
                op(self.session, q, k, v)
        for invalid in (dict(log_a=sample(4)), dict(initial=sample(1, 4, 2, 3)),
                        dict(value_decay=sample(1, 3, 4)), dict(enabled=torch.ones(1, 2)),
                        dict(decay=sample(1, 3, 2)), dict(beta=sample(1, 3, 4, 1))):
            with self.assertRaises(ValueError):
                Delta()(self.session, q, k, v, **invalid)
        for invalid in (dict(beta=torch.full((1, 3, 4), 3.)), dict(decay=torch.ones(1, 3, 4))):
            with self.assertRaises(KernelError):
                Delta()(self.session, q, k, v, **invalid)
        self.check_close(Delta()(self.session, q, k, v).output, reference(Delta(), q, k, v).output)


def model_reference(layer, input, state, boundaries, residual):
    layout = layer.layout
    prefix = input.shape[:2]
    qkv = layer.in_proj_qkvz.weight
    control = layer.in_proj_ba.weight
    blocks = qkv.chunk(layout.groups, dim=0)
    activations = [F.linear(input, w).split(layout.parts, dim=-1) for w in blocks]
    q, k, v, z = [torch.cat(items, dim=-1) for items in zip(*activations, strict=True)]
    rates = [F.linear(input, w).chunk(2, dim=-1) for w in control.chunk(layout.groups, dim=0)]
    beta, duration = [torch.cat(items, dim=-1) for items in zip(*rates, strict=True)]
    conv = causal_reference(layer.filter.spec, torch.cat([q, k, v], dim=2), layer.filter.weight,
                            initial=state.history, **boundaries.operands(), final=layout.kernel > 1)
    q, k, v = conv.output.split((layout.key_width, layout.key_width, layout.value_width), dim=-1)
    q = q.reshape(*prefix, layout.groups, layout.keys)
    k = k.reshape_as(q)
    v = v.reshape(*prefix, layout.heads, layout.values)
    initial = state.scan.reshape(input.size(0), layout.heads, layout.keys, layout.values)
    core = reference(layer.rule, q, k, v, initial=initial, beta=beta, decay=duration,
                     log_a=layer.log_a, dt_bias=layer.dt_bias, **boundaries.operands(), final=True)
    output = F.rms_norm(core.output, (layout.values,), layer.norm.weight, layout.epsilon)
    y = F.linear((output * F.silu(z.reshape_as(v))).flatten(2), layer.out_proj.weight)
    result = torch.where(boundaries.enabled[..., None], y + residual, 0.)
    return result, core.final.flatten(1, 2), conv.final


class GatedModel(KernelCase):
    def test_grouped_reference(self):
        for groups, kernel in ((1, 4), (2, 3), (4, 1)):
            layout = DeltaLayout(9, 4, groups, 3, 5, kernel)
            model = DeltaMixer(self.session, layout, stream=Stream(3), checkpoint=2)
            x, r = sample(2, 8, 9), sample(2, 8, 9)
            masks = Boundaries(torch.rand(2, 8) > .3, torch.rand(2, 8) > .8)
            scan, history = layout.geometry.shapes(2)
            initial = State(sample(*scan), sample(*history) if history else None)
            with self.subTest(groups=groups, kernel=kernel):
                actual = model(x, state=initial, boundaries=masks, final=True, residual=r)
                expected = model_reference(model, x, initial, masks, r)
                outputs = (actual.output, actual.state.scan, actual.state.history)
                leaves = (x, r, *model.parameters(), initial.scan, initial.history)
                compare(tuple(y for y in outputs if y is not None), tuple(y for y in expected if y is not None),
                        tuple(y for y in leaves if y is not None))

    def test_training_and_reorder(self):
        layout = DeltaLayout(7, 4, 2, 3, 2)
        model = DeltaMixer(self.session, layout).to(self.device)
        optimizer = torch.optim.SGD(model.parameters(), lr=.01)
        for _ in range(3):
            x = sample(3, 6, 7).detach().to(self.device)
            all_steps = model(x, final=True)
            prefix = model(x[:, :4], final=True)
            order = [2, 0, 2, 1]
            tail = model(x.cpu()[order, 4:].to(self.device), state=prefix.carry().select(order), final=True)
            self.check_close(tail.output, all_steps.output.cpu()[order, 4:])
            self.check_close(tail.state.scan, all_steps.state.scan.cpu()[order])
            self.check_close(tail.state.history, all_steps.state.history.cpu()[order])
            loss = tail.output.cpu().square().sum()
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            self.assertTrue(all(t.grad is not None and t.grad.cpu().isfinite().all()
                                for t in model.parameters()))
            optimizer.step()

    def test_checkpoint_conversion(self):
        layout = DeltaLayout(7, 4, 2, 3, 2)
        a = DeltaMixer(self.session, layout)
        b = DeltaMixer(self.session, layout)
        prefixed = a.export_weights(prefix="block.", separate=True)
        prefixed["unrelated"] = torch.randn(1)
        b.import_weights(prefixed, prefix="block.", separate=True)
        torch.testing.assert_close(a.export_weights(), b.export_weights())
        before = b.export_weights()
        with self.assertRaises(ValueError):
            b.import_weights(prefixed, prefix="block.")
        prefixed["block.dt_bias"].fill_(3.)
        prefixed["block.out_proj.weight"].fill_(torch.nan)
        with self.assertRaises(ValueError):
            b.import_weights(prefixed, prefix="block.", separate=True)
        torch.testing.assert_close(before, b.export_weights())
        b.import_weights(a.export_weights())
        x = sample(2, 5, 7)
        self.check_close(a(x).output, b(x).output)
        columns = a.export_weights(separate=True)
        names = ("in_proj_qkv", "in_proj_z", "in_proj_b", "in_proj_a")
        with self.assertRaises(ValueError):
            layout.pack_rows(*(columns[k + ".weight"].t() for k in names))

    def test_config_and_budget(self):
        data = dict(model_type="qwen3_next", hidden_size=6, linear_num_value_heads=4,
                    linear_num_key_heads=2, linear_key_head_dim=3, linear_value_head_dim=5)
        layout = DeltaLayout.from_config(data)
        layer = DeltaMixer(self.session, layout)
        memory = layer.zero_state(3)
        self.assertEqual(tuple(layout.memory(memory).shape), (3, 4, 3, 5))
        with self.assertRaises(ResourceError):
            layer.zero_state(3, max_bytes=memory.nbytes - 1)
        for key, value in (("model_type", "qwen2"), ("linear_num_key_heads", 3),
                           ("hidden_act", "relu"), ("linear_key_head_dim", 0)):
            with self.assertRaises(ValueError):
                DeltaLayout.from_config({**data, key: value})
        with self.assertRaises(ValueError):
            layer(sample(3, 5, 7))
        with self.assertRaises(ValueError):
            layer(sample(2, 3, 6), state=memory)
        self.assertFalse(self.session.calls())
