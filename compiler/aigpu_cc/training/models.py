# SPDX-License-Identifier: Apache-2.0
"""Export and inspect model parameters independently of the optimizer and scaler."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Mapping

import numpy as np

from ..autodiff.request import names
from ..ir import DType, InvalidIR, Tensor
from ..ir.types import MAX_ADDRESS, integer
from .program import Program
from .state import State


def _checked(program, state):
    if type(program) is not Program or type(state) is not State or state.program_sha256 != program.digest:
        raise InvalidIR("model parameters belong to another program")


def _value(state, name, masters):
    source = state.slots[name]
    return source.get("master", source["parameter"]) if masters else source["parameter"]


def export_weights(state, directory, *, masters=False, max_shard_bytes=2 << 30):
    """Write only learned tensors with source names and no optimizer buffers."""
    from ..frontend import write_checkpoint
    if type(state) is not State or type(masters) is not bool:
        raise InvalidIR("expected a training state and a boolean precision choice")
    role = "masters" if masters else "model"
    data = {k: _value(state, k, masters) for k in state.parameters}
    metadata = {
        "format": "aigpu.training.parameters.v1", "precision": role,
        "source_state": state.digest, "source_program": state.program_sha256,
        "accepted_steps": str(state.clock.steps),
    }
    return write_checkpoint(directory, data, metadata=metadata, max_shard_bytes=max_shard_bytes)


def freeze(program, state, *, outputs=None):
    """Build an inference graph from selected source results and the last accepted weights."""
    _checked(program, state)
    graph = program.source
    selected = graph.outputs if outputs is None else names(outputs, "inference result")
    if not set(selected).issubset(graph.outputs):
        raise InvalidIR("inference results must be public outputs of the source graph")
    subset = graph.slice(selected)
    retained = {k: v for k, v in state.parameters.items() if k in subset.types}
    return subset.specialize(retained)


def _initial(destination, tensors):
    # A rounded model is paired with its exact FP32 starting master.
    weights, masters = {}, {}
    for name, spec in destination.parameter_types.items():
        tensor = tensors[name]
        if (type(tensor) is not Tensor or not tensor.type.dtype.floating
                or tensor.type.shape != spec.shape):
            raise InvalidIR(f"{name}: incompatible initialization tensor")
        values = tensor.array()
        weights[name] = Tensor.from_array(values, spec)
        if spec.dtype != DType.FP32:
            masters[name] = Tensor.from_array(values, dtype=DType.FP32, layout=spec.layout)
    return destination.initial(weights, masters=masters)


def warm_start(destination, state, *, bindings=None, fresh=None, masters=True):
    """Initialize a new recipe or model without carrying momentum or update counters.

    Bind destination names to source parameters. Unbound parameters
    require fresh values. All conversions preserve logical axis order.
    """
    if type(destination) is not Program or type(state) is not State or type(masters) is not bool:
        raise InvalidIR("warm start requires a destination program and an existing state")
    parameters = destination.parameter_types
    if fresh is None:
        fresh = {}
    if bindings is None:
        bindings = {k: k for k in parameters if k in state.parameters}
    if (not isinstance(bindings, Mapping) or not isinstance(fresh, Mapping)
            or set(bindings) & set(fresh) or set(bindings) | set(fresh) != set(parameters)):
        raise InvalidIR("warm-start bindings and fresh weights must partition all parameters")
    result = dict(fresh)
    for key, source in bindings.items():
        if type(source) is not str or source not in state.parameters:
            raise InvalidIR(f"{key}: no such source parameter")
        result[key] = _value(state, source, masters)
    return _initial(destination, result)


def _flat(tensor, first, last):
    """Read a bounded span in physical order without widening the entire tensor."""
    spec = tensor.type
    if spec.dtype == DType.BF16:
        high = np.frombuffer(tensor.data, dtype="<u2")[first:last].astype("<u4")
        high <<= 16
        return high.view("<f4").astype(np.float64)
    dtype = "<f2" if spec.dtype == DType.FP16 else "<f4"
    return np.frombuffer(tensor.data, dtype=dtype)[first:last].astype(np.float64)


def _chunks(elements, chunk):
    for first in range(0, elements, chunk):
        yield first, min(first+chunk, elements)


def _mix(values, weights, denominator, chunk):
    """Neumaier-compensated weighted average followed by one narrowing to master FP32."""
    spec = values[0].type
    result = np.empty(spec.numel, dtype="<f4")
    for first, last in _chunks(spec.numel, chunk):
        total = np.zeros(last-first, dtype=np.float64)
        correction = np.zeros_like(total)
        for weight, tensor in zip(weights, values, strict=True):
            term = weight*_flat(tensor, first, last)
            updated = total+term
            correction += np.where(np.abs(total) >= np.abs(term),
                                   (total-updated)+term, (term-updated)+total)
            total = updated
        result[first:last] = (total+correction)/denominator
    wide = spec.cast(DType.FP32)
    return Tensor(wide, result.tobytes())


def average(program, states, *, weights=None, masters=True, max_bytes=1 << 30, chunk=65536):
    """Combine matching accepted models and initialize a fresh optimizer state.

    Equal weights implement a uniform checkpoint average. Explicit
    nonnegative weights allow a validation-selected or exponential mix.
    The byte budget charges the full states, even when reused.
    """
    integer(chunk, "averaging chunk", 1, 1 << 20)
    integer(max_bytes, "state byte limit", 1, MAX_ADDRESS)
    if type(states) not in (tuple, list) or not 1 <= len(states) <= 4096 or type(masters) is not bool:
        raise InvalidIR("provide a nonempty bounded sequence of training states")
    for state in states:
        _checked(program, state)
    if program.state_bytes*len(states) > max_bytes:
        raise InvalidIR("averaging exceeds aggregate state byte limit")
    if weights is None:
        weights = (1.,)*len(states)
    if (type(weights) not in (tuple, list) or len(weights) != len(states)
            or any(type(w) not in (float, int) or not 0. <= w <= 1.e100 for w in weights)):
        raise InvalidIR("expected one finite nonnegative averaging weight per state")
    scale = max(weights)
    if not scale:
        raise InvalidIR("at least one averaging weight must be positive")
    normalized = tuple(float(w/scale) for w in weights)
    denominator = math.fsum(normalized)
    combined = {}
    for key in program.recipe.parameters:
        sources = [_value(state, key, masters) for state in states]
        combined[key] = _mix(sources, normalized, denominator, chunk)
    return _initial(program, combined)


def _logical(linear, spec):
    coords = np.unravel_index(linear, spec.physical_shape)
    return tuple(int(coords[i]) for i in spec.storage_order)


@dataclass(frozen=True, slots=True)
class Change:
    """Drift of one parameter or optimizer slot measured at logical coordinates."""

    parameter: str
    role: str
    elements: int
    different_words: int
    different_values: int
    maximum_absolute: float
    maximum_index: tuple[int, ...]
    before: float
    after: float
    l2: float
    before_l2: float
    after_l2: float
    cosine: float | None

    @property
    def relative_l2(self):
        return self.l2/self.before_l2 if self.before_l2 else None

    def describe(self):
        return {**asdict(self), "relative_l2": self.relative_l2}


def _difference(key, role, a, b, chunk):
    spec = a.type
    index = words = values = 0
    first_value = last_value = 0.
    largest = -1.
    before = after = delta = dot = 0.
    raw_a = np.frombuffer(a.data, dtype=f"<u{spec.dtype.bytes}")
    raw_b = np.frombuffer(b.data, dtype=f"<u{spec.dtype.bytes}")
    for i, end in _chunks(spec.numel, chunk):
        x, y = _flat(a, i, end), _flat(b, i, end)
        gap = y-x
        abs_gap = np.abs(gap)
        position = int(np.argmax(abs_gap))
        if abs_gap[position] > largest:
            largest = float(abs_gap[position])
            index = i+position
            first_value, last_value = float(x[position]), float(y[position])
        before += float(np.dot(x, x))
        after += float(np.dot(y, y))
        delta += float(np.dot(gap, gap))
        dot += float(np.dot(x, y))
        words += int(np.count_nonzero(raw_a[i:end] != raw_b[i:end]))
        values += int(np.count_nonzero(gap))
    cosine = None
    left, right = math.sqrt(before), math.sqrt(after)
    if left and right:
        cosine = min(1., max(-1., dot/(left*right)))
    return Change(key, role, spec.numel, words, values, largest, _logical(index, spec),
                  first_value, last_value, math.sqrt(delta), left, right, cosine)


def changes(before, after, *, include_optimizer=False, chunk=65536):
    """Compare matching states, distinguishing stored-word changes from real changes."""
    integer(chunk, "comparison chunk", 1, 1 << 20)
    if (type(before) is not State or type(after) is not State or type(include_optimizer) is not bool
            or before.program_sha256 != after.program_sha256):
        raise InvalidIR("compare two states of one training program")
    results = []
    for name, slots in before.slots.items():
        for role, tensor in slots.items():
            if include_optimizer or role in ("parameter", "master"):
                results.append(_difference(name, role, tensor, after.slots[name][role], chunk))
    return tuple(results)
