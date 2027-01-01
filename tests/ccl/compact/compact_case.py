# SPDX-License-Identifier: Apache-2.0
"""Typed owner fixture shared by live transport and planning checks."""

from dataclasses import replace

import numpy as np

from aigpu_ccl import retrieval as r
from scoring_case import Scores


def values(dtype=np.float16):
    return np.array([[0., 0., 1.], [3., -4., 0.], [0., .25, -.5],
                     [3., -4., 0.], [2.5, 2., 2.], [0., -0., 0.]], dtype=dtype)


class Typed(Scores):
    def setUp(self):
        super().setUp()
        self.setup(data=values())

    def index_at(self, rank, *, query="f16", compact=True, verify=True,
                 metric="dot", block_rows=2, fit=True):
        config = r.Scorer(self.engines[rank], verify=verify, fit=fit, compact=compact,
                          queries=query)
        return replace(self.index, scorer=config, metric=metric, block_rows=block_rows)

    def split(self, dtype=np.float16):
        source = values(dtype)
        return source[:2], source[2:], source[1:1]
