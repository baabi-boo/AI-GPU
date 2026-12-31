# SPDX-License-Identifier: Apache-2.0
"""Checked C array layout and row-major addressing for spatial transforms."""

import ctypes as c
from math import prod

from reference_sequence import U32, case
from reference_spatial import offset


class Pair(c.Structure):
    _fields_ = [
        ("rank", U32), ("input", U32*3), ("output", U32*3), ("batches", U32), ("channels", U32),
    ]

    @classmethod
    def make(cls, source, target, batches=1, channels=1):
        case.assertEqual(len(source), len(target))
        return cls(len(source), (U32*3)(*source), (U32*3)(*target), batches, channels)

    @property
    def source(self):
        return tuple(self.input[:self.rank])

    @property
    def target(self):
        return tuple(self.output[:self.rank])

    @property
    def nx(self):
        return self.batches*self.channels*prod(self.source)

    @property
    def ny(self):
        return self.batches*self.channels*prod(self.target)

    def input_index(self, b, channel, site, last):
        return offset(b, channel, site, self.channels, self.source, last)

    def output_index(self, b, channel, site, last):
        return offset(b, channel, site, self.channels, self.target, last)
