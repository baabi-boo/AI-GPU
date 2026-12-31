# SPDX-License-Identifier: Apache-2.0
"""Explicit B2 kernel calls with PyTorch gradients and resource accounting.

The C library is opened only on construction of a Session. Passing just
the library selects its host implementation. Also supplying the RV64
module selects device execution, with no automatic retry on the host.
"""

from .session import Budget, Call, Footprint, KernelError, ResourceError, Session
from .operators import Activation, Operator, linear, normalize, pointwise, softmax
from .objectives import Classification, CrossEntropy, LossSummary, cross_entropy
from .experts import Dispatch, ExpertMLP, Gate, Routed, experts

__all__ = [
    "Activation", "Budget", "Call", "Classification", "CrossEntropy", "Dispatch",
    "ExpertMLP", "Footprint", "Gate", "KernelError", "LossSummary", "Operator",
    "ResourceError", "Routed", "Session", "cross_entropy", "experts", "linear",
    "normalize", "pointwise", "softmax",
]
