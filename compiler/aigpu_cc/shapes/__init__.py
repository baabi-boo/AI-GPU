# SPDX-License-Identifier: Apache-2.0
"""Bounded symbolic inputs with exact runtime dispatch to verified static programs."""

from .archive import ShapeArchive
from .expressions import Dim, Expression, evaluate_term
from .family import CacheInfo, Family, Rejection, Variant
from .template import ShapeTemplate

__all__ = (
    "CacheInfo", "Dim", "Expression", "Family", "Rejection", "ShapeTemplate",
    "ShapeArchive", "Variant", "evaluate_term",
)
