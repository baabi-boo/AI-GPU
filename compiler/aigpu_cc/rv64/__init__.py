# SPDX-License-Identifier: Apache-2.0
"""RV64 Vortex compute tile lowering and explicit SimX execution."""

from .artifact import Module, compile_native
from .build import Environment
from .cache import Cache, CacheMiss, Compilation, Family
from .compare import Comparison, Mismatch, Tolerance, compare_graph, compare_tensor
from .flash_verify import VerifiedFlash, compare_flash, flash_operands, replay_flash, verify_flash_run
from .flash_verify import VerifiedSchedule, replay_scheduled, verify_scheduled_run
from .fold_assess import FoldAssessment, RowCheck, assess_folds
from .mx_verify import ExpertReplay, FoldReplay, MapReplay, NormalizationReplay, ScanReplay
from .moe_select import ExpertPolicy, ExpertSelection, select_experts, verify_experts
from .metrics import Fault, Metrics, Progress
from .mx_verify import MatrixReplay, ScheduleReplay, VerifiedMX, compare_mx, mx_operands, replay_mx, verify_mx_run
from .mx_verify import VerifiedTFR, compare_tfr, replay_tfr, tfr_operands, verify_tfr_run
from .plan import Mode, Options, Plan, Stage, lower
from .norm_select import Selection, SelectionPolicy, select_norm, verify_selection
from .process import InvocationError
from .profile import Profile
from .result import Result, Verified, read_run, verify_run
from .runtime import DeviceError, Session
from .source import emit_source
from .sparse_select import SparseExample, SparsePolicy, SparseSelection, assess_sparse, select_sparse, verify_sparse


__all__ = (
    "Cache", "CacheMiss", "Compilation", "Comparison", "DeviceError", "Environment", "Family",
    "Fault", "FoldAssessment", "FoldReplay", "InvocationError", "Metrics", "RowCheck", "assess_folds",
    "Mismatch", "Mode", "Module", "Options", "Plan", "Profile", "Progress", "Result", "Session",
    "Stage", "Tolerance", "Verified", "compare_graph", "compare_tensor", "compile_native",
    "emit_source", "lower", "read_run", "verify_run",
    "MatrixReplay", "ScheduleReplay", "VerifiedMX", "compare_mx", "mx_operands", "replay_mx", "verify_mx_run",
    "VerifiedTFR", "compare_tfr", "replay_tfr", "tfr_operands", "verify_tfr_run",
    "VerifiedFlash", "compare_flash", "flash_operands", "replay_flash", "verify_flash_run",
    "NormalizationReplay", "VerifiedSchedule", "replay_scheduled", "verify_scheduled_run",
    "MapReplay", "ScanReplay", "Selection", "SelectionPolicy", "select_norm", "verify_selection",
    "ExpertReplay", "ExpertPolicy", "ExpertSelection", "select_experts", "verify_experts",
    "SparseExample", "SparsePolicy", "SparseSelection", "assess_sparse", "select_sparse", "verify_sparse",
)
