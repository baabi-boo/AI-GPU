# SPDX-License-Identifier: Apache-2.0
"""Shape and storage contracts shared by host and RV64 gated expert calls."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import prod

import numpy as np

from ..config import ModelConfig
from ..errors import InvalidModel, ResourceLimit, boolean, check, integer, number
from ..geometry import ceil_div


MAX_INDEX = (1 << 32) - 1
SCORING = ("softmax", "sigmoid")
GROUPING = ("maximum", "corrected_pair")
NORMALIZATION = ("off", "selected", "accepted")
PRIORITY = ("token", "probability", "choice")
ACTIVATIONS = ("silu", "gelu", "gelu_tanh", "relu")


def _finite_float(value, name, *, positive=False):
    value = number(value, name, 0., float(np.finfo(np.float32).max))
    narrowed = float(np.float32(value))
    check((value == 0 and not positive) or narrowed > 0, f"{name} underflows float32")
    return narrowed


@dataclass(frozen=True, slots=True)
class Gate:
    experts: int
    top: int
    groups: int = 1
    selected_groups: int = 1
    scoring: str = "softmax"
    grouping: str = "maximum"
    normalize: str = "selected"
    priority: str = "token"
    capacity: int = 0
    alignment: int = 1
    scale: float = 1.

    def __post_init__(self):
        for key, lo, hi in (("experts", 1, MAX_INDEX), ("top", 1, MAX_INDEX), ("groups", 1, MAX_INDEX),
                            ("selected_groups", 1, MAX_INDEX), ("capacity", 0, MAX_INDEX),
                            ("alignment", 1, MAX_INDEX)):
            object.__setattr__(self, key, integer(getattr(self, key), key, lo, hi))
        check(self.experts % self.groups == 0 and self.selected_groups <= self.groups,
              "invalid expert groups")
        check(self.top <= self.width * self.selected_groups, "insufficient eligible experts")
        for key, choices in (("scoring", SCORING), ("grouping", GROUPING),
                             ("normalize", NORMALIZATION), ("priority", PRIORITY)):
            value = getattr(self, key)
            check(isinstance(value, str) and value in choices, f"unsupported routing {key}")
        if self.correction:
            check(self.width >= 2 and self.scoring == "sigmoid",
                  "corrected pairs require sigmoid and at least two members per group")
        object.__setattr__(self, "scale", _finite_float(self.scale, "expert weight scale", positive=True))

    @property
    def width(self):
        return self.experts // self.groups

    @property
    def correction(self):
        return self.grouping == "corrected_pair"

    def allowed(self, tokens):
        n = integer(tokens, "tokens", 1, MAX_INDEX)
        return min(self.capacity, n) if self.capacity else n

    def rows(self, tokens):
        """Worst case number of rows in the aligned expert dispatch buffer."""
        per_expert = self.allowed(tokens)
        requests = int(tokens) * self.top
        first = min(requests, self.experts)
        traffic = first + (requests - first) // self.alignment
        available = self.experts * ceil_div(per_expert, self.alignment)
        return min(traffic, available) * self.alignment

    def uniform_capacity(self, tokens, numerator=1, denominator=1, *, minimum=1):
        length = integer(tokens, "tokens", 1, MAX_INDEX)
        factor = integer(numerator, "numerator", 1, MAX_INDEX)
        divisor = integer(denominator, "denominator", 1, MAX_INDEX)
        keep = integer(minimum, "minimum capacity", 0, length)
        value = ceil_div(length * self.top * factor, self.experts * divisor)
        return min(length, max(keep, value))


@dataclass(frozen=True, slots=True)
class Network:
    gate: Gate
    inputs: int
    intermediate: int
    outputs: int
    activation: str = "silu"
    clip: float = 0.
    biases: bool = False

    def __post_init__(self):
        check(isinstance(self.gate, Gate), "expected a routing policy")
        for name in ("inputs", "intermediate", "outputs"):
            value = integer(getattr(self, name), name, 1, MAX_INDEX)
            object.__setattr__(self, name, value)
        check(isinstance(self.activation, str) and self.activation in ACTIVATIONS,
              "unsupported expert activation")
        object.__setattr__(self, "clip", _finite_float(self.clip, "activation clip"))
        boolean(self.biases, "expert biases")
        check(max(self.intermediate, self.outputs) * self.gate.experts <= MAX_INDEX,
              "expert matrix stack exceeds native row limit", ResourceLimit)

    @classmethod
    def for_model(cls, config, layer, *, alignment=1):
        check(isinstance(config, ModelConfig), "expected a model configuration")
        layer = integer(layer, "layer", 0, config.layers - 1)
        check(config.uses_experts(layer), "layer has no routed experts", InvalidModel)
        spec = config.mixture
        gate = Gate(experts=spec.experts, top=spec.selected, groups=spec.groups,
                    selected_groups=spec.selected_groups, scale=spec.scale, scoring=spec.scoring,
                    grouping="corrected_pair" if spec.correction else "maximum",
                    normalize="selected" if spec.normalize else "off", alignment=alignment)
        names = {"swish": "silu", "gelu_new": "gelu_tanh", "gelu_pytorch_tanh": "gelu_tanh"}
        return cls(gate, config.hidden, spec.width, config.hidden,
                   activation=names.get(config.activation, config.activation), biases=config.mlp_bias)

    def parameter_shapes(self):
        count = self.gate.experts
        up = count, self.intermediate, self.inputs
        shapes = {"gate": up, "up": up, "down": (count, self.outputs, self.intermediate)}
        if self.gate.correction:
            shapes["correction"] = (count,)
        if self.biases:
            shapes["gate_bias"] = shapes["up_bias"] = (count, self.intermediate)
            shapes["down_bias"] = count, self.outputs
        return shapes

    @property
    def weight_bytes(self):
        return 4 * sum(prod(shape) for shape in self.parameter_shapes().values())


@dataclass(frozen=True, slots=True)
class Operation:
    network: Network
    tokens: int
    residual: bool = False
    mask: bool = False

    def __post_init__(self):
        check(isinstance(self.network, Network), "expected a gated expert network")
        object.__setattr__(self, "tokens", integer(self.tokens, "token count", 1, MAX_INDEX))
        boolean(self.residual, "residual")
        boolean(self.mask, "enabled mask")
        check(self.assignments <= MAX_INDEX and self.rows <= MAX_INDEX,
              "expert dispatch exceeds 32-bit row limit", ResourceLimit)
        check(self.host_bytes <= (1 << 63) - 1, "expert address calculation overflow", ResourceLimit)

    @property
    def assignments(self):
        return self.tokens * self.network.gate.top

    @property
    def rows(self):
        return self.network.gate.rows(self.tokens)

    @property
    def flags(self):
        return int(self.network.biases) | (int(self.residual) << 1) | (int(self.mask) << 2)

    def inputs(self):
        dims = self.network
        shapes = dims.parameter_shapes()
        shapes.update(input=(self.tokens, dims.inputs), logits=(self.tokens, dims.gate.experts))
        if self.residual:
            shapes["residual"] = self.tokens, dims.outputs
        if self.mask:
            shapes["enabled"] = (self.tokens,)
        return shapes

    def outputs(self):
        dims = self.network
        slots = self.tokens, dims.gate.top
        return {"y": (self.tokens, dims.outputs), "indices": slots, "weights": slots,
                "counts": (dims.gate.experts,)}

    @property
    def host_bytes(self):
        """FP32 staging, uint8 enabled mask and full result including diagnostics."""
        return sum(prod(shape) * scalar(key).itemsize
                   for key, shape in {**self.inputs(), **self.outputs()}.items())

    def as_record(self):
        return {**asdict(self), "weight_bytes": self.network.weight_bytes,
                "host_bytes": self.host_bytes, "packed_rows": self.rows,
                "assignments": self.assignments}


def scalar(name):
    if name == "enabled":
        return np.dtype(np.uint8)
    if name in ("counts", "indices"):
        return np.dtype(np.uint32)
    return np.dtype(np.float32)
