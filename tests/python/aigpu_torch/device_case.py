# SPDX-License-Identifier: Apache-2.0
import unittest

import torch
import aigpu_torch


class DeviceCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = aigpu_torch.register(devices=2, memory_bytes=1 << 25)
        cls.api = torch.aigpu

    def setUp(self):
        self.api.set_device(0)
        for ix in range(2):
            self.api.reset_counters(ix)
            self.api.reset_peak_memory_stats(ix)

    def same_data(self, actual, expected, *, index=None):
        ordinal = self.api.current_device() if index is None else index
        self.assertEqual(actual.device, torch.device("aigpu", ordinal))
        torch.testing.assert_close(actual.cpu(), expected, atol=0, rtol=0, equal_nan=True)
