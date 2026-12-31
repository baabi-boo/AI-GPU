# SPDX-License-Identifier: Apache-2.0
"""Model conversion and compact frozen training."""

from copy import deepcopy
import io

import torch
import torch.nn.functional as F

from kernel_case import KernelCase
from aigpu_torch import nn
from aigpu_torch.packed import Linear, FrozenLinear, convert, fp8
from aigpu_torch.precision import Recipe, banks, set_phase


class Layers(KernelCase):
    def test_ordinary_layer_metadata_is_inert(self):
        ordinary = torch.nn.Linear(1, 1, bias=False)
        with torch.no_grad():
            ordinary.weight.fill_(1.)
        ordinary.activation = "relu"
        ordinary.arithmetic = "external"
        ordinary.rank = 123
        ordinary.adapter_scale = 1.
        ordinary.up = "metadata"
        ordinary.down = False
        x = torch.tensor([-1.])
        dense = Linear.wrap(self.session, ordinary, recipes={})
        self.check_close(dense(x), ordinary(x), atol=0, rtol=0)
        self.assertEqual(dense.rank, 0)
        self.assertIsNone(dense.up)
        self.assertIsNone(dense.down)
        frozen = FrozenLinear.from_linear(self.session, ordinary, Recipe(mode="fixed", initial=1.))
        self.check_close(frozen(x), ordinary(x), atol=0, rtol=0)

    def test_tied_optimization(self):
        a = torch.nn.Linear(5, 5)
        b = torch.nn.Linear(5, 5)
        b.weight = a.weight
        model = torch.nn.Sequential(a, b, a)
        optim = torch.optim.SGD(model.parameters(), lr=.01, momentum=.9)
        source = torch.randn(3, 5)
        model(source).square().sum().backward()
        optim.step()
        optim.zero_grad()
        momentum = optim.state[a.weight]["momentum_buffer"]
        expected = model(source)
        rng = torch.get_rng_state()
        self.assertIs(convert(model, self.session, phase="calibrate"), model)
        self.assertEqual(len(banks(model)), 2)
        self.assertTrue(torch.equal(rng, torch.get_rng_state()))
        self.assertIs(model[0], model[2])
        self.assertIs(model[0].weight, model[1].weight)
        self.assertIs(model[0].weight, a.weight)
        current = model(source)
        self.check_close(current, expected)
        current.square().sum().backward()
        optim.step()
        self.assertIs(optim.state[a.weight]["momentum_buffer"], momentum)
        self.assertEqual(model[2].bank.histories()["weight"].steps, 2)
        set_phase(model, "frozen")
        model(source).sum().backward()
        self.assertEqual(model[1].bank.histories()["upstream"].steps, 1)

    def test_conversion_refuses_hooks_before_any_mutation(self):
        model = torch.nn.Sequential(torch.nn.Linear(3, 3), torch.nn.Linear(3, 5))
        hook = model[1].register_forward_hook(lambda module, values, result: result)
        with self.assertRaises(ValueError):
            convert(model, self.session)
        self.assertIs(type(model[0]), torch.nn.Linear)
        hook.remove()
        root = convert(model[0], self.session, recipes={})
        self.assertIsInstance(root, Linear)
        self.assertIsNone(root.bank)
        x = torch.randn(3)
        self.check_close(root(x), model[0](x))

    def test_existing_b2_adapter_and_autocast(self):
        dense = nn.Linear(self.session, 6, 5, rank=2, adapter_scale=.4,
                          activation="silu", device=self.device)
        with torch.no_grad():
            dense.up.normal_()
        layer = Linear.wrap(self.session, dense, recipes=fp8(), columns=("input",), phase="off")
        self.assertEqual(layer.rank, 2)
        self.assertIs(layer.down, dense.down)
        self.assertIs(layer.up, dense.up)
        x = torch.randn(2, 5, 6, device=self.device)
        with torch.autocast("aigpu", dtype=torch.bfloat16):
            self.check_close(layer(x), dense(x))
        set_phase(layer, "train")
        layer(x).sum().backward()
        self.assertGreater(dense.up.grad.cpu().norm().item(), 0.)
        self.assertEqual(layer.bank.histories()["input"].steps, 1)

    def test_gated_block_and_reload(self):
        model = nn.GatedMLP(self.session, 6, 9, device=self.device)
        convert(model, self.session, recipes=fp8(history=2, power_of_two=True))
        x = torch.randn(2, 6, device=self.device)
        model(x).square().sum().backward()
        other = nn.GatedMLP(self.session, 6, 9, device=self.device)
        convert(other, self.session, recipes=fp8(history=2, power_of_two=True))
        other.load_state_dict(deepcopy(model.state_dict()))
        self.check_close(other(x), model(x), rtol=0, atol=0)
        self.assertEqual([b.histories() for b in banks(model).values()],
                         [b.histories() for b in banks(other).values()])

    def test_frozen_qlora_and_weight_archive(self):
        base = nn.Linear(self.session, 11, 5, device=self.device, rank=3, adapter_scale=.1)
        with torch.no_grad():
            base.up.normal_()
        frozen = FrozenLinear.from_linear(self.session, base, Recipe("nvfp4"),
                                          rank=2, adapter_scale=.3, train_bias=True,
                                          column_major=True)
        self.assertEqual(set(dict(frozen.named_parameters())), {"bias", "down", "up"})
        self.assertEqual(frozen.packed_bytes, 11 * 9)
        x = torch.randn(3, 11, device=self.device, requires_grad=True)
        plane = frozen.weight_plane()
        w = plane.dequantize().to(self.device)
        plane.payload.zero_()
        self.check_close(frozen(x), F.linear(x, w, frozen.bias))
        with torch.no_grad():
            frozen.up.normal_()
        y = frozen(x)
        upstream = torch.randn_like(y)
        inputs = (x, frozen.bias, frozen.down, frozen.up)
        leaves = torch.autograd.grad(y, inputs, upstream)
        expected = F.linear(x, w + .3 * (frozen.up @ frozen.down), frozen.bias)
        self.check_close(y, expected)
        for actual, ref in zip(leaves, torch.autograd.grad(expected, inputs, upstream), strict=True):
            self.check_close(actual, ref)
        file = io.BytesIO()
        torch.save(frozen.state_dict(), file)
        file.seek(0)
        state = torch.load(file, weights_only=True, map_location="cpu")
        frozen.load_state_dict(state)
        self.check_close(frozen(x), y, rtol=0, atol=0)
        state["_extra_state"]["weight"]["scales"].zero_()
        with self.assertRaises(ValueError):
            frozen.load_state_dict(state)
        self.check_close(frozen(x), y, rtol=0, atol=0)

    def test_uneven_policies(self):
        layer = Linear(self.session, 3, 8, bias=False,
                       recipes={"upstream": Recipe("e5m2")}, columns=("upstream",))
        x = torch.randn(2, 3)
        self.check_close(layer(x), F.linear(x, layer.weight))
        layer(x).sum().backward()
        self.assertEqual(layer.bank.histories()["upstream"].steps, 1)
        with self.assertRaises(ValueError):
            Linear(self.session, 3, 8, recipes={"gate": Recipe()})
        with self.assertRaises(ValueError):
            Linear(self.session, 3, 8, columns=("down",))
        with self.assertRaises(ValueError):
            FrozenLinear.from_linear(self.session, layer, Recipe(), train_bias=True)
        state = layer.state_dict()
        state["_extra_state"]["columns"] = ()
        with self.assertRaises(ValueError):
            layer.load_state_dict(state)
