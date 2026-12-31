# SPDX-License-Identifier: Apache-2.0
"""Fresh native model and private Linux checkpoint directory per test."""

from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import aigpu_drm as d
import aigpu_drm.store as st
import aigpu_drm.tensor as t


def values(number):
    data = np.arange(12 * 256, dtype="<u4").reshape(12, 256)
    data[3, 4] ^= number
    return data


class Case(unittest.TestCase):
    def setUp(self):
        self.runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.board = self.stack.enter_context(self.runtime.mock())
        self.file = self.stack.enter_context(self.board.open(uid=500))
        self.lease = self.stack.enter_context(self.file.reserve())
        self.root = Path(self.stack.enter_context(TemporaryDirectory()))
        self.path = self.root / "store"

    def create(self, path=None, **kwargs):
        return st.Store.create(self.runtime, path or self.path, **kwargs)

    def image(self, number):
        with t.Bundle.from_arrays(self.lease, {"x": values(number)}) as group:
            return group.snapshot()

    def fill(self, store, count):
        for index in range(1, count + 1):
            with self.image(index) as image:
                store.append(image, expected=index - 1, label=f"epoch-{index}")
        return store.catalog()

    def check(self, store, revision=0, *, number=None):
        index = store.catalog().lookup(revision)
        with store.read(revision) as image:
            np.testing.assert_array_equal(image.read("x"), values(number or index.number))
            self.assertEqual(index.state, image.info().checksum)
            self.assertEqual(index.expanded, len(image.encode()))
