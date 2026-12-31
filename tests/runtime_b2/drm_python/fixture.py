# SPDX-License-Identifier: Apache-2.0
"""Integration cases always load the explicitly configured software driver."""

from contextlib import contextmanager
import os
import unittest

import aigpu_drm as d


PAGE = d.PAGE_BYTES
LIBRARY = os.environ["AIGPU_DRM_LIB"]


class Client(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = d.Runtime(LIBRARY)

    def own(self, ref):
        self.addCleanup(ref.close)
        return ref

    def setUp(self):
        self.board = self.own(self.runtime.mock())
        self.file = self.own(self.board.open(11))

    @contextmanager
    def status(self, expected, driver_errno=None):
        with self.assertRaises(d.DriverError) as got:
            yield
        self.assertIs(got.exception.status, expected, got.exception)
        self.assertTrue(got.exception.operation)
        if driver_errno is not None:
            self.assertEqual(got.exception.progress.driver_errno, -driver_errno)

    def reserve(self, quota=d.Quota(), *, policy=d.FaultPolicy.MANUAL):
        return self.own(self.file.reserve(quota, policy=policy))

    def mapped(self, lease, size=PAGE, domain=d.Domain.MANAGED):
        return self.own(lease.allocate(size, domain, mapped=True))
