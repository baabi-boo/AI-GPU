# SPDX-License-Identifier: Apache-2.0
"""Shared test world with one independent application thread per CCL rank."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
import unittest

import torch

from device_case import DeviceCase

if os.environ.get("AIGPU_CCL_LIBRARY"):
    import aigpu_torch.distributed as backend
else:
    backend = None


@unittest.skipUnless(backend, "set AIGPU_CCL_LIBRARY to the distributed CCL build")
class CollectiveCase(DeviceCase):
    def run_ranks(self, worker, *, world_size=3, **settings):
        limits = backend.Settings(timeout=timedelta(seconds=20), **settings)
        with backend.local(world_size, settings=limits) as world:
            with ThreadPoolExecutor(max_workers=world_size) as pool:
                return list(pool.map(worker, world))

    def exact(self, actual, expected):
        torch.testing.assert_close(actual.detach().cpu(), expected.detach().cpu(),
                                   atol=0, rtol=0, equal_nan=True)
