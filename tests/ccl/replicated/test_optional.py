# SPDX-License-Identifier: Apache-2.0
"""Additional native FP8 and typed BF16 checks when the NumPy dtype extension is present."""

from importlib.util import find_spec
import unittest

import numpy as np

import aigpu_ccl.managed as m
import aigpu_ccl.replicated as rp
import aigpu_drm.tensor as t
from managed_case import Case, equal, schema


@unittest.skipUnless(find_spec("ml_dtypes"), "requires ml_dtypes")
class LowPrecision(Case):
    def test_floating_encodings(self):
        self.start(2)
        scalars = (t.Scalar.BF16, t.Scalar.E4M3FN, t.Scalar.E5M2)
        inputs = [{s.value: np.full((3, 7), value, s.dtype) for s in scalars} for value in (.5, 1.)]
        placement = m.Placement.partition(schema(inputs[0]), 2, {s.value: 1 for s in scalars})
        for wide in (False, True):
            plan = rp.ReplicaPlan(placement, "reduce_scatter", reductions=rp.Reduction(promote=wide),
                                  limits=rp.BucketLimits(31))
            replicas = [self.own(plan.input(i).upload(lease, inputs[i])) for i, lease in enumerate(self.leases)]
            parts = self.run_ranks(lambda i: plan.run(self.groups[i], replicas[i], self.leases[i]))
            expected = {s.value: np.full((3, 7), 1.5, np.float32 if wide else s.dtype) for s in scalars}
            for i, value in enumerate(parts):
                equal(value.shard.arrays(), plan.output(i).extract(expected))
