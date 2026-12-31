# SPDX-License-Identifier: Apache-2.0
"""B2 serving primitives. The NumPy path is an executable host reference."""

from .attention import AttentionCost, AttentionResult, attend, attend_batch
from .batch import Batch, Predictor, Span
from .blocks import Tile, View
from .cache import Append, Cache, CacheStats, Checkpoint
from .config import ModelConfig
from .decoding import TokenGraph
from .distribution import Distribution, Filters
from .engine import Engine
from .errors import (Closed, Conflict, InvalidModel, InvalidRequest, NotFound,
                     NumericalError, ResourceLimit, ServingError, StateError)
from .geometry import Capacity, Geometry
from .masks import Policy, alibi_slopes
from .model import Decoder, ModelOptions
from .parameters import ArrayWeights, SafeWeights, Storage
from .scoring import perplexity, rank, score_tokens
from .requests import Collector, Event, Request, Result
from .sampling import Choice, Sampler, Sampling
from .scheduler import Limits
from .speculative import ModelDraft, PromptLookup
from .rotary import Rotary, RotaryConfig

__all__ = [
    "ArrayWeights", "Decoder", "ModelConfig", "ModelOptions", "SafeWeights", "Storage",
    "perplexity", "rank", "score_tokens",
    "Batch", "Choice", "Collector", "Distribution", "Engine", "Event", "Filters", "Limits",
    "ModelDraft", "Predictor", "PromptLookup", "Request", "Result", "Sampler", "Sampling",
    "Span", "TokenGraph",
    "Append", "AttentionCost", "AttentionResult", "Cache", "CacheStats", "Capacity",
    "Checkpoint", "Closed", "Conflict", "Geometry", "InvalidModel", "InvalidRequest",
    "NotFound", "NumericalError", "Policy", "ResourceLimit", "Rotary", "RotaryConfig",
    "ServingError", "StateError", "Tile", "View", "alibi_slopes", "attend", "attend_batch",
]
