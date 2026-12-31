# SPDX-License-Identifier: Apache-2.0
"""TensorIR-native low-rank adaptation for dense and grouped spatial projections."""

from .bank import Bank
from .calibration import Calibration, CalibrationBudget, calibrate
from .composition import Blend, CompositionBudget, Term, blend, concatenate
from .config import Policy, Recipe, Target
from .fit import Fit, FitBudget, Reconstruction, fit
from .geometry import Geometry, Keep, Projection, discover
from .interchange import Binding, NameMap
from .native import Execution, NativeAudit, replay_native, run_native
from .package import Package
from .plan import Plan
from .rank import Assignment, Curve, Search, Selection, select
from .training import FineTune, optimizer
from .verify import Audit, AuditBudget, Case, audit

__all__ = (
    "Assignment", "Audit", "AuditBudget", "Bank", "Binding", "Blend", "Calibration",
    "CalibrationBudget", "Case", "CompositionBudget", "Curve", "Execution", "FineTune", "Fit", "FitBudget",
    "Geometry", "Keep", "NameMap", "NativeAudit", "Package", "Plan", "Policy", "Projection",
    "Recipe", "Reconstruction", "Search", "Selection", "Target", "Term", "audit", "blend",
    "calibrate", "concatenate", "discover", "fit", "optimizer", "replay_native", "run_native", "select",
)
