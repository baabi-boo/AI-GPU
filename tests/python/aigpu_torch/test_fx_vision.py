# SPDX-License-Identifier: Apache-2.0
"""Spatial ATen capture, structural lowering, training and exported inference."""

from __future__ import annotations

import copy
import unittest
import warnings

import torch
from torch import nn
import torch.nn.functional as F
from torch.fx.experimental.proxy_tensor import make_fx

from aigpu_cc import dumps, loads
from aigpu_torch.fx import Backend, Unsupported, capture

from fx_conv_roundtrip import exercise
from fx_roundtrip import run


class VisionCase(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(702)
        self.backend = Backend.reference()
        self.addCleanup(self.backend.close)
        self.addCleanup(torch._dynamo.reset)

    def training(self, model, shape, *, layout=torch.contiguous_format):
        x = torch.randn(shape).contiguous(memory_format=layout).requires_grad_()
        result = run(self.backend, model, (x,))
        self.assertIn("input0", result["gradients"])
        for record in self.backend.compilations[-2:]:
            graph = record.program.graph
            self.assertEqual(graph, loads(dumps(graph)))
        return x

    def exported(self, model, x):
        model.eval()
        with torch.no_grad():
            program = self.backend.exported(torch.export.export(model, (x,)))
            torch.testing.assert_close(program(x), model(x), equal_nan=True)
            other = copy.deepcopy(model)
            for param in other.parameters():
                param.uniform_(-1., 1.)
            program.rebind(other.state_dict())
            y = x.flip(-1)
            torch.testing.assert_close(program(y), other(y), equal_nan=True)

    def test_grouped_roundtrip(self):
        self.assertEqual(set(exercise(self.backend)["errors"].values()), {0.})

    def test_1d_grouped_dilation(self):
        self.training(nn.Conv1d(4, 8, 3, stride=2, padding=2, groups=2, dilation=2), (2, 4, 8))

    def test_1d_grouped_transpose(self):
        self.training(nn.ConvTranspose1d(4, 6, 3, stride=3, padding=2, output_padding=1,
                                         dilation=2, groups=2), (2, 4, 7))

    def test_channels_last(self):
        self.training(nn.Conv2d(2, 3, (2, 3), bias=False, padding=1, dilation=(2, 1)),
                      (1, 2, 5, 6), layout=torch.channels_last)

    def test_volume_boundary(self):
        self.training(nn.Conv3d(4, 2, (2, 3, 2), stride=(2, 1, 2), padding=(2, 1, 0),
                                dilation=(3, 1, 1), groups=2), (1, 4, 5, 4, 4))

    def test_volume_transposed_holes(self):
        self.training(nn.ConvTranspose3d(2, 2, (1, 3, 2), stride=2, output_padding=(1, 0, 1),
                                         groups=2), (2, 2, 3, 2, 2))

    def test_unbatched_export(self):
        self.exported(nn.Conv2d(3, 4, 3, padding="same"), torch.randn(3, 4, 5))
        self.exported(nn.ConvTranspose1d(3, 4, 3), torch.randn(3, 5))

    def test_even_same_export(self):
        # Even kernels need more padding on the right.
        module = nn.Conv1d(2, 4, 4, padding="same", groups=2)
        x = torch.randn(1, 2, 7)
        # ATen can issue a process-wide, once-only warning about
        # materializing an asymmetric pad while tracing this operation.
        with warnings.catch_warnings(record=True) as emitted:
            warnings.filterwarnings("always", "Using padding='same' with even kernel lengths", UserWarning)
            program = torch.export.export(module, (x,))
        for warning in emitted:
            self.assertIn("zero-padded copy", str(warning.message))
        exported = self.backend.exported(program)
        expected = F.conv1d(F.pad(x, (1, 2)), module.weight, module.bias, groups=2)
        torch.testing.assert_close(exported(x), expected)

    def test_volume_export(self):
        self.exported(nn.Conv3d(1, 2, 2, padding="valid"), torch.randn(1, 1, 3, 4, 5))
        self.exported(nn.ConvTranspose3d(2, 4, 2, groups=2), torch.randn(1, 2, 3, 4, 5))

    def test_selective_derivatives(self):
        def derivative(x, weight, dy):
            return torch.ops.aten.convolution_backward(
                dy, x, weight, [4], [2, 1], [1, 0], [1, 1], False, [0, 0], 1, [False, True, True])

        x = torch.randn(2, 3, 4, 5)
        w = torch.randn(4, 3, 2, 2)
        dy = torch.randn_like(F.conv2d(x, w, stride=(2, 1), padding=(1, 0)))
        args = x, w, dy
        program = self.backend.lower(make_fx(derivative)(*args), args)
        torch.testing.assert_close(program(*args), derivative(*args))
        graph = self.backend.compilations[-1].program.graph
        self.assertNotIn("conv2d_dx", {n.kind for n in graph.nodes})

    def test_output_padding_limit(self):
        model = nn.ConvTranspose2d(1, 1, 2, stride=1, dilation=2, output_padding=1)
        x = torch.randn(1, 1, 3, 4)
        with self.assertRaisesRegex(Unsupported, "output padding"):
            self.backend.exported(torch.export.export(model, (x,)))

    def test_volume_limit(self):
        module = nn.Conv3d(1, 1, 3)
        x = torch.randn(1, 1, 200, 3, 3)
        with self.assertRaisesRegex(Unsupported, "depth-plane"):
            self.backend.exported(torch.export.export(module, (x,)))

    def test_average_divisors(self):
        for include, divisor in ((True, None), (False, None), (True, 5)):
            with self.subTest(include=include, divisor=divisor):
                self.training(nn.AvgPool2d((3, 2), stride=2, padding=1, ceil_mode=True,
                                           count_include_pad=include, divisor_override=divisor),
                              (1, 2, 4, 5))

    def test_dilated_max_indices(self):
        self.training(nn.MaxPool2d((3, 2), dilation=(2, 1), stride=(1, 2), padding=1,
                                   ceil_mode=True), (1, 2, 5, 4))

    def test_adaptive_overlapping_reduction(self):
        for module in (nn.AdaptiveAvgPool2d, nn.AdaptiveMaxPool2d):
            with self.subTest(module=module):
                self.training(module((4, 3)), (1, 2, 3, 7))

    def test_signal_pools(self):
        for module in (nn.AvgPool1d(3), nn.MaxPool1d(2), nn.AdaptiveAvgPool1d(3),
                       nn.AdaptiveMaxPool1d(4)):
            with self.subTest(module=module):
                self.training(module, (1, 2, 7))

    def test_volume_pools(self):
        for module in (nn.AvgPool3d(2, ceil_mode=True), nn.MaxPool3d(3, stride=1, padding=1),
                       nn.AdaptiveAvgPool3d((1, 2, 3)), nn.AdaptiveMaxPool3d((2, 1, 4))):
            with self.subTest(module=module):
                self.training(module, (1, 1, 3, 4, 5))

    def test_nan_and_tie_order(self):
        z = float("-inf")
        n = float("nan")
        x = torch.tensor([[[[z, z, 3., n, n], [z, z, 3., 3., n]]]])
        for m in (nn.MaxPool2d(2, stride=1, padding=1, return_indices=True),
                  nn.AdaptiveMaxPool2d((2, 4), return_indices=True)):
            with self.subTest(module=m):
                fn = self.backend.lower(make_fx(m)(x), [x])
                y, indices = fn(x)
                expected, locations = m(x)
                torch.testing.assert_close(y, expected, equal_nan=True)
                torch.testing.assert_close(indices, locations)
                self.assertEqual(indices.dtype, torch.long)

    def test_pool_exports(self):
        for module in (nn.AdaptiveMaxPool1d(3, return_indices=True), nn.MaxPool1d(3),
                       nn.AdaptiveAvgPool1d(4), nn.AvgPool1d(2)):
            with self.subTest(module=module):
                self.exported(module, torch.randn(2, 3, 8))
        self.exported(nn.Sequential(nn.Conv2d(2, 3, 2), nn.MaxPool2d(2), nn.AdaptiveAvgPool2d(1)),
                      torch.randn(2, 2, 5, 4))

    def test_padding_does_not_propagate_nan(self):
        x = torch.tensor([[[[float("nan"), 2., 3.], [1., 4., 7.]]]])
        f = nn.AvgPool2d(2, stride=1, padding=1)
        out = self.backend.lower(make_fx(f)(x), [x])(x)
        torch.testing.assert_close(out, f(x), equal_nan=True)

    def test_large_window_budget(self):
        f = nn.MaxPool2d(32, stride=1)
        x = torch.randn(1, 1, 65, 65)
        with self.assertRaisesRegex(Unsupported, "tap budget"):
            capture(make_fx(f)(x), [x])

    def test_bfloat16_pool(self):
        x = torch.randn(2, 3, 5, 4).bfloat16()
        f = nn.AvgPool2d(3, stride=2, padding=1)
        torch.testing.assert_close(self.backend.lower(make_fx(f)(x), [x])(x), f(x))
