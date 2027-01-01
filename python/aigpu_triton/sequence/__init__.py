# SPDX-License-Identifier: Apache-2.0
"""Segmented affine prefix programs, derivative kernels and reusable block combiners."""

from .duality import Duality, Row, check, check_recording
from .filter import Forward, Gradient, Plan, Tangent, Tape
from .kernels import advance, pullback, tangent
from .recording import Recording, Retention, Update
from .operators import (
    compose, compose_complex, largest, merge_logsumexp, merge_moments, merge_norm, merge_softmax,
    prefix_logsumexp, prefix_norm, prefix_softmax, prefix_stats,
)

__all__ = (
    "Duality", "Forward", "Gradient", "Plan", "Row", "Tangent", "Tape", "advance", "check",
    "Recording", "Retention", "Update", "check_recording",
    "compose", "compose_complex", "largest", "merge_logsumexp", "merge_moments", "merge_norm",
    "merge_softmax", "prefix_logsumexp", "prefix_norm", "prefix_softmax", "prefix_stats",
    "pullback", "tangent",
)
