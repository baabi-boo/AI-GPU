# SPDX-License-Identifier: Apache-2.0
"""Test model conversion, retained topology and standard-module dispatch."""

from contextlib import nullcontext
from copy import deepcopy
from importlib.util import find_spec
import json
import unittest

import torch
from torch import nn

from aigpu_torch import nn as native
from aigpu_torch.dispatch import Log, bind
from aigpu_torch.kernels import Session
from aigpu_torch.models import Policy, inspect_model, prepare
from aigpu_torch.vision import ConvNd
from kernel_case import KernelCase, LIBRARY
from models_roundtrip import exercise


class Inspection(unittest.TestCase):
    def test_report(self):
        layer = nn.Linear(3, 5)
        module = nn.Sequential(layer, nn.BatchNorm1d(5), nn.Sequential(layer, nn.ReLU()))
        plan = inspect_model(module)
        self.assertEqual(plan.parameters, 30)
        self.assertEqual(plan.buffers, 11)
        self.assertEqual(len(plan.leaves), 3)
        self.assertEqual(plan.converted[0].paths, ("0", "2.0"))
        self.assertEqual(json.loads(json.dumps(plan.as_record()))["leaves"][0]["kind"], "Linear")
        with self.assertRaisesRegex(ValueError, "conflicting"):
            inspect_model(module, Policy(exclude=["2"]))
        with self.assertRaisesRegex(ValueError, "unknown exclusions"):
            inspect_model(module, Policy(exclude=["2.2"]))
        self.assertEqual(len(inspect_model(module, Policy([])).retained), 3)

    def test_arguments(self):
        for kwargs in (dict(families=["wrong"]), dict(families=["linear"] * 2),
                       dict(exclude="first"), dict(exclude=[".broken"]), dict(exclude=["a"] * 2),
                       dict(convolution="auto"), dict(indexed_pool=1)):
            with self.assertRaises(ValueError):
                Policy(**kwargs)
        with self.assertRaises(ValueError):
            inspect_model(nn.Linear(1, 1), {"linear": True})
        with self.assertRaises(ValueError):
            inspect_model(object())
        module = nn.Sequential()
        module.append(module)
        with self.assertRaisesRegex(ValueError, "cyclic"):
            inspect_model(module)

    def test_preserve_custom_type(self):
        class Constant(nn.Linear):
            def forward(self, input):
                return input + 1
        model = nn.Sequential(Constant(3, 3), nn.Linear(3, 3))
        self.assertEqual(len(inspect_model(model).retained), 1)


class Adaptation(KernelCase):
    def test_training_roundtrip(self):
        result = exercise(self.session, self.device)
        self.assertLess(max(result["errors"].values()), 3.e-6)

    def test_ties(self):
        for share in (False, True):
            linear = nn.Linear(3, 3, bias=False)
            other = nn.Linear(3, 3)
            other.weight = linear.weight
            bn = nn.BatchNorm1d(3)
            extra = nn.BatchNorm1d(3)
            extra.running_var = bn.running_var
            source = nn.Sequential(linear, linear, bn, other, extra)
            other.eval()
            source[2].weight.requires_grad_(False)
            settings = Policy(exclude=["3"])
            bundle = prepare(self.session, source, share=share, policy=settings)
            model = bundle.model
            self.assertIs(model[0], model[1])
            self.assertIsInstance(model[0], native.Linear)
            self.assertIs(type(model[3]), nn.Linear)
            self.assertFalse(model[3].training)
            self.assertTrue(model[2].training)
            self.assertFalse(model[2].weight.requires_grad)
            self.assertIs(model[3].weight, model[1].weight)
            self.assertIs(model[2].running_var, model[4].running_var)
            self.assertEqual(model[0].weight is linear.weight, share)
            self.assertEqual(model[2].running_var is bn.running_var, share)
            self.assertEqual(list(source.state_dict()), list(model.state_dict()))
            loss = model(torch.randn(4, 3)).square().mean()
            loss.backward()
            self.assertIsNotNone(model[0].weight.grad)
            self.assertEqual(linear.weight.grad is not None, share)
            self.assertEqual(bn.num_batches_tracked.item(), int(share))
            self.assertEqual(model[2].num_batches_tracked.item(), 1)
            self.assertIs(type(source[0]), nn.Linear)
            with self.assertRaises(ValueError):
                prepare(self.session, model)

    def test_optimizer_identity(self):
        model = nn.Sequential(nn.Linear(3, 5), nn.SiLU(), nn.Linear(5, 3))
        expected = deepcopy(model)
        optimizer = torch.optim.AdamW(model.parameters(), lr=.001)
        target = torch.optim.AdamW(expected.parameters(), lr=.001)
        for step in range(4):
            if step == 1:
                mapped = prepare(self.session, model, share=True).model
            x = torch.randn(9, 3)
            for network, state in ((model if step == 0 else mapped, optimizer), (expected, target)):
                state.zero_grad()
                network(x).square().mean().backward()
                state.step()
            for left, right in zip(model.parameters(), expected.parameters(), strict=True):
                self.check_close(left, right)

    def test_move_preserving_links(self):
        a, b = nn.Linear(3, 3), nn.Linear(3, 3)
        b.weight = a.weight
        source = nn.Sequential(a, b)
        native_pair = prepare(self.session, source, device=self.device).model
        self.assertIs(native_pair[0].weight, native_pair[1].weight)
        self.assertEqual(str(native_pair[1].weight.device), self.device)
        self.assertEqual(source[0].weight.device.type, "cpu")
        x = torch.randn(4, 3)
        reference = source(x)
        actual = native_pair(x.to(self.device))
        self.check_close(actual, reference)
        reference.sum().backward()
        actual.sum().backward()
        self.check_close(native_pair[0].weight.grad, a.weight.grad)
        with self.assertRaises(ValueError):
            prepare(self.session, source, share=True, device=self.device)
        with self.assertRaises(ValueError):
            prepare(self.session, source, device="meta")

    def test_exclude(self):
        model = nn.Sequential(nn.Sequential(nn.ReLU(inplace=True)), nn.Linear(3, 3))
        with self.assertRaisesRegex(ValueError, r"0\.0 .*in-place"):
            prepare(self.session, model)
        bundle = prepare(self.session, model, policy=Policy(exclude=["0"]))
        self.assertIs(type(bundle.model[0][0]), nn.ReLU)
        self.assertIs(type(bundle.model[1]), native.Linear)
        self.assertEqual(bundle.plan.retained[0].paths, ("0.0",))

    def test_restrictions(self):
        hooked = nn.Linear(3, 3)
        hooked.register_forward_hook(lambda *args: None)
        state = nn.Linear(3, 3)
        state.register_load_state_dict_pre_hook(lambda *args: None)
        strange = nn.Linear(3, 3)
        strange.register_buffer("extra", torch.empty(1))
        owner = nn.Linear(3, 3)
        owner.child = nn.Linear(3, 3)
        for layer in (hooked, state, strange, owner, nn.LayerNorm((3, 4)), nn.RMSNorm(3),
                      nn.Softmax(dim=0), nn.Softplus(beta=2), nn.Linear(3, 4, dtype=torch.float64)):
            with self.subTest(layer=layer), self.assertRaises(ValueError):
                prepare(self.session, layer)
        with self.assertRaises(ValueError):
            prepare(self.session, nn.ReLU(), share=1)

    def test_storage_and_hooks(self):
        a, b = nn.Linear(4, 4), nn.Linear(4, 4)
        b.weight = nn.Parameter(a.weight.t())
        model = nn.Sequential(a, b)
        with self.assertRaisesRegex(ValueError, "alias"):
            prepare(self.session, model)
        out = prepare(self.session, model, share=True).model
        self.assertIs(out[1].weight, b.weight)
        a.weight.register_hook(lambda grad: grad * 2.)
        with self.assertRaisesRegex(ValueError, "hook"):
            prepare(self.session, a)
        self.assertIs(prepare(self.session, a, share=True).model.weight, a.weight)

    def test_reserved_native_parameters(self):
        for layer, name in ((nn.Conv2d(1, 1, 1, bias=False), "gain"),
                            (nn.Linear(1, 1), "down"), (nn.Linear(1, 1), "up"),
                            (nn.RMSNorm(1, eps=.1), "bias"), (nn.AvgPool2d(2), "log_temperature")):
            layer.register_parameter(name, nn.Parameter(torch.tensor([2.])))
            for share in (True, False):
                with self.subTest(layer=layer, share=share), self.assertRaisesRegex(ValueError, "native-only"):
                    prepare(self.session, layer, share=share)
        self.assertFalse(self.session.calls())

    def test_families(self):
        for module in (nn.LayerNorm(6), nn.LayerNorm(6, bias=False),
                       nn.LayerNorm(6, elementwise_affine=False), nn.RMSNorm(6, eps=.001),
                       nn.GroupNorm(2, 4), nn.ReLU(), nn.SiLU(), nn.Mish(), nn.LeakyReLU(.2),
                       nn.Sigmoid(), nn.Tanh(), nn.ELU(.3), nn.Hardswish(), nn.Hardtanh(),
                       nn.Softplus(), nn.GELU(), nn.GELU(approximate="tanh"),
                       nn.Softmax(-1), nn.LogSoftmax(-1)):
            with self.subTest(module=module):
                x = torch.tensor([-3., -1., 0., .5, 1., 3.]).expand(2, 4, 6).clone().requires_grad_()
                result = prepare(self.session, module).model.to(self.device)
                self.compare(dict(x=x), lambda x: module(x), lambda x: result(x))
                if isinstance(module, nn.RMSNorm):
                    self.check_close(result(x=x.to(self.device)), module(x=x))

    def test_spatial_policy_and_restore(self):
        source = nn.Sequential(nn.ConvTranspose1d(2, 2, 2), nn.MaxPool1d(2), nn.AdaptiveAvgPool1d(2))
        spec = Policy(convolution="indexed", indexed_pool=True)
        result = prepare(self.session, source, policy=spec).model
        self.assertIsInstance(result[0], ConvNd)
        self.assertTrue(result[1].spec.indexed)
        self.assertFalse(result[2].spec.indexed)
        self.assertEqual(result[0].spec.algorithm, "indexed")
        sample = torch.randn(2, 2, 9)
        self.check_close(result(sample), source(sample))
        result[0].bias.detach().fill_(.5)
        source.load_state_dict(result.state_dict(), strict=True)
        self.check_close(result(sample), source(sample))
        with Session(LIBRARY) as other:
            native.bind(result, other)
            self.check_close(result(sample), source(sample))
            self.assertEqual(other.stats()["completed"], 3)

    @unittest.skipUnless(find_spec("transformers"), "needs Transformers")
    def test_transformers_resnet(self):
        from transformers import ResNetConfig, ResNetForImageClassification

        config = ResNetConfig(num_channels=3, embedding_size=4, hidden_sizes=[4, 8],
                              depths=[1, 1], layer_type="basic", num_labels=5)
        seed = ResNetForImageClassification(config)
        for convert in (True, False):
            reference = deepcopy(seed)
            if convert:
                trial = prepare(self.session, seed).model
                context = nullcontext()
            else:
                trial = deepcopy(seed)
                log = Log()
                context = bind(self.session, self.device, log=log)
            trial.to(self.device)
            with context:
                for mode in (True, False):
                    x = (torch.randn(2, 3, 15, 17) * .3).requires_grad_()
                    y = x.detach().to(self.device).requires_grad_()
                    expected = reference.train(mode)(x).logits
                    actual = trial.train(mode)(y).logits
                    self.check_close(actual, expected)
                    grad = torch.randn_like(expected)
                    expected.backward(grad)
                    actual.backward(grad.to(self.device))
                    self.check_close(y.grad, x.grad)
                    for name, param in trial.named_parameters():
                        self.check_close(param.grad, reference.get_parameter(name).grad)
                    for name, value in trial.named_buffers():
                        self.check_close(value, reference.get_buffer(name))
            if not convert:
                self.assertEqual(log.stats()["operations"]["native_batch_norm"], 12)
                self.assertEqual(log.stats()["operations"]["convolution"], 12)
