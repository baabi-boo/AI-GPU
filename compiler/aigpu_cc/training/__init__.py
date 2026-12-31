# SPDX-License-Identifier: Apache-2.0
"""Functional TensorIR training graphs with typed persistent state and explicit targets."""

from .clock import Action, Clock
from .config import Adafactor, AdamW, Group, Lion, Recipe, SGD, Scaling, Schedule
from .data import Dataset, Samples, Sampling
from .executor import Native, Observation, Reference, StaleState, Trainer
from .lowering import Cell, Controls, Measures
from .losses import (
    binary_cross_entropy, contrastive, cosine_distance, cross_entropy, log_probabilities, regression,
)
from .models import Change, average, changes, export_weights, freeze, warm_start
from .program import Attempt, Program, Step
from .progress import Criteria, Progress, Verdict, Window
from .sequence import Cost, RunBudget, Segment, replay, train
from .state import State

__all__ = (
    "Action", "Adafactor", "AdamW", "Attempt", "Cell", "Change", "Clock", "Controls", "Group",
    "Lion", "Measures",
    "Cost", "Criteria", "Dataset", "Native", "Observation", "Program", "Progress", "Recipe",
    "Reference", "RunBudget", "SGD", "Samples", "Sampling", "Scaling", "Schedule", "Segment",
    "StaleState", "State", "Step", "Trainer", "Verdict", "Window",
    "average", "binary_cross_entropy", "changes", "contrastive", "cosine_distance", "cross_entropy",
    "export_weights", "freeze", "log_probabilities", "regression", "replay", "train", "warm_start",
)
