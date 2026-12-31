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
from .attention_layout import BlockMask, Rotation, ScorePlane, Sequence
from .attention import Attention, AttentionResult, attention

__all__ = [
    "Activation", "Attention", "AttentionResult", "BlockMask", "Budget", "Call",
    "Classification", "CrossEntropy", "Dispatch",
    "ExpertMLP", "Footprint", "Gate", "KernelError", "LossSummary", "Operator",
    "ResourceError", "Rotation", "Routed", "ScorePlane", "Sequence", "Session",
    "attention", "cross_entropy", "experts", "linear",
    "normalize", "pointwise", "softmax",
]
