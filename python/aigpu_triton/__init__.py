# SPDX-License-Identifier: Apache-2.0
"""AIGPU block kernels with checked TensorIR and explicit device selection."""

from . import language
from .access import Effect
from .archive import Archive, Recipe, specialize_file
from .calls import Breakdown, CallTree, Invocation, ValueType
from .capture import Capture, capture, feeds, verify
from .contracts import Diagnostic, Grid, LanguageError, Limits, MemoryConflict, ResourceError, Site, Usage
from .dxa import Descriptor, Register, Transfer
from .kernel import Bound, Compilation, Kernel, Statistics, from_source, jit
from .language import cdiv, next_power_of_2
from .linker import Inline, Package, Unit, inline, inline_source
from .networks import Expansion, Layer, Network
from .runtime import Executable, Native, Reference, Report, SimX, default_options
from .transfers import Run, Window
from .tuning import Autotuned, Config, Tune, TunedReport, autotune

__all__ = (
    "Archive", "Autotuned", "Bound", "Capture", "Compilation", "Config", "Descriptor", "Diagnostic",
    "Effect", "Executable", "Grid", "Inline", "Package", "Unit", "inline", "inline_source",
    "Breakdown", "CallTree", "Invocation", "ValueType",
    "Expansion", "Layer", "Network",
    "Kernel", "LanguageError", "Limits", "MemoryConflict", "Native", "Reference", "Register",
    "Recipe", "Report", "ResourceError", "Run", "SimX", "Site", "Statistics", "Transfer", "Usage", "Window",
    "Tune", "TunedReport", "autotune", "capture", "cdiv", "default_options", "feeds", "from_source",
    "jit", "language", "next_power_of_2",
    "specialize_file", "verify",
)
