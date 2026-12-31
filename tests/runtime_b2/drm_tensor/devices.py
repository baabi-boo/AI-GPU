# SPDX-License-Identifier: Apache-2.0
"""Common software board fixtures. Always run with a real configured DSO."""

from contextlib import ExitStack
import os
import unittest

import aigpu_drm as d
from aigpu_drm.tensor import Tensor


PAGE = d.PAGE_BYTES
LIB = os.environ["AIGPU_DRM_LIB"]


class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = d.Runtime(LIB)

    def setUp(self):
        self._stack = ExitStack()
        self.addCleanup(self._stack.close)
        self.own = self._stack.enter_context
        self.board = self.own(self.runtime.mock())
        self.file = self.own(self.board.open(uid=26))
        self.lease = self.own(self.file.reserve())

    def upload(self, array, **options):
        return self.own(Tensor.from_array(self.lease, array, **options))

    def empty(self, shape, dtype, **options):
        return self.own(Tensor.empty(self.lease, shape, dtype, **options))
