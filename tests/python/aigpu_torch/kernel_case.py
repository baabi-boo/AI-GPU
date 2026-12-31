# SPDX-License-Identifier: Apache-2.0
"""Opt-in comparisons for the C17 kernel library and the PyTorch device plugin."""

import os
import unittest

import torch

from device_case import DeviceCase
from aigpu_torch.kernels import Session


LIBRARY = os.environ.get("AIGPU_TORCH_LIBRARY")


@unittest.skipUnless(LIBRARY, "supply the path to the native library via AIGPU_TORCH_LIBRARY")
class KernelCase(DeviceCase):
    device = "aigpu:1"

    def setUp(self):
        super().setUp()
        self.session = Session(LIBRARY)
        self.addCleanup(self.session.close)
        torch.manual_seed(521)

    def check_close(self, actual, expected, *, atol=3e-5, rtol=3e-5):
        torch.testing.assert_close(actual.detach().cpu(), expected.detach().cpu(), atol=atol, rtol=rtol)

    def compare(self, values, reference, kernel, *, atol=3e-5, rtol=3e-5):
        def clone(device):
            return {key: value.detach().to(device, copy=True).requires_grad_(value.requires_grad)
                    for key, value in values.items()}

        expected, trial = clone("cpu"), clone(self.device)
        target = reference(**expected)
        actual = kernel(**trial)
        self.assertEqual(str(actual.device), self.device)
        self.check_close(actual, target, atol=atol, rtol=rtol)
        upstream = torch.randn_like(target)
        target.backward(upstream)
        actual.backward(upstream.to(self.device))
        for key in trial:
            with self.subTest(gradient=key):
                if expected[key].requires_grad:
                    self.assertIsNotNone(trial[key].grad)
                    self.check_close(trial[key].grad, expected[key].grad, atol=atol, rtol=rtol)
                else:
                    self.assertIsNone(trial[key].grad)
        return actual.detach()
