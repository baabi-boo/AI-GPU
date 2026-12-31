# SPDX-License-Identifier: Apache-2.0
"""B2 fused projection layouts, head normalization and differentiable RoPE."""

from .layout import Layout, Shard, Streams
from .native import Transform, transform
from .layers import HeadTransform, Projection
from .rotary import PositionMap, RotaryTable
from .documents import Documents, Segment, Visibility
from .attention import AttentionBatch, SelfAttention

__all__ = [
    "HeadTransform", "Layout", "PositionMap", "Projection", "RotaryTable",
    "Shard", "Streams", "Transform", "transform",
    "AttentionBatch", "Documents", "Segment", "SelfAttention", "Visibility",
]
