# SPDX-License-Identifier: Apache-2.0
"""Owner-local update arithmetic, separate from all collective and storage side effects."""

from __future__ import annotations

import math

import numpy as np

from .._abi import CollectiveError, Status
from ..conversions import decode, encode
from ..replicated.buckets import scalar_dtype
from .rules import AdamW, LAMB, Lion, SGD


class NumericalIssue(Exception):
    """A recoverable veto. This never describes a transport or allocation failure."""

    def __init__(self, name, stage):
        super().__init__(f"cannot publish {stage} for {name}")
        self.name = name
        self.stage = stage


def _narrow(name, stage, values):
    """Perform one storage rounding, rejecting overflow and nonfinite results."""
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        result = np.asarray(values, dtype=np.float32, order="C")
    if not np.all(np.isfinite(result)):
        raise NumericalIssue(name, stage)
    return result


def widen(layout, fields, library):
    """Decode local model pieces through the same native formats as the collective API."""
    result = {}
    for name, raw in fields.items():
        scalar = layout.placement[name].scalar
        result[name] = decode(raw.view(scalar_dtype(scalar)), library=library)
    return result


def weights(layout, slots, library, role="master"):
    """Create the exact raw bits for a model all-gather. No saturation is permitted."""
    result = {}
    for name, value in layout.select(slots, role).items():
        scalar = layout.placement[name].scalar
        try:
            raw = encode(value, scalar_dtype(scalar), overflow="reject", library=library)
        except CollectiveError as error:
            if error.status in (Status.OVERFLOW, Status.NON_FINITE):
                raise NumericalIssue(name, "weights") from error
            raise
        result[name] = raw.view(scalar.bits)
    return result


def unscale(gradients, scale):
    """Receive FP32 gradients as raw words and unscale before CCL sees a numeric operand."""
    result = {}
    for name, raw in gradients.items():
        if np.any((raw & np.uint32(0x7f800000)) == np.uint32(0x7f800000)):
            raise NumericalIssue(name, "input")
        values = raw.view(np.float32)
        if scale != 1:
            with np.errstate(under="ignore"):
                values = np.divide(values, np.float32(scale), dtype=np.float32)
        result[name] = np.asarray(values).view(np.uint32)
    return result


def combine(layout, slots, reduced, count):
    """Mean over all accepted microbatches, with one FP32 rounding per accumulation."""
    result = {}
    for name, raw in reduced.items():
        gradient = raw.view(np.float32)
        if count:
            previous = slots[layout.slots[name]["pending"]]
            prior = previous.astype(np.float64) * count
            gradient = _narrow(name, "pending", (prior + gradient) / (count + 1))
        result[name] = gradient
    return result


def pending(layout, prior, gradients=None):
    """Retain unmodified arrays and either clear or replace the partial-window means."""
    output = dict(prior)
    for name, current in layout.select(prior, "pending").items():
        part = gradients[name] if gradients is not None else np.zeros_like(current)
        output[layout.slots[name]["pending"]] = part
    return output


def squared(value):
    """FP64 dot product without dispatching a threaded BLAS reduction."""
    flat = np.asarray(value, dtype=np.float64).reshape(-1)
    return float(np.einsum("i,i->", flat, flat, optimize=False))


def _bias(beta, step):
    # expm1 retains the small denominator when beta is very close
    # to one, including the first update and long-running schedules.
    return -math.expm1(step * math.log(beta)) if beta else 1.0


def _sgd(method, step, name, slots, candidate, gradient, decay):
    if not method.decoupled:
        gradient = gradient + decay * candidate[slots["master"]].astype(np.float64)
    result = gradient
    if method.momentum:
        key = slots["velocity"]
        if step == 1:
            update = gradient
        else:
            current = candidate[key].astype(np.float64)
            update = current * method.momentum + gradient * (1 - method.dampening)
        candidate[key] = _narrow(name, "velocity", update)
        result = candidate[key].astype(np.float64)
        if method.nesterov:
            result = gradient + method.momentum * result
    return result


def _lion(method, name, slots, candidate, gradient):
    key = slots["velocity"]
    momentum = candidate[key].astype(np.float64)
    update = np.sign(momentum * method.beta1 + gradient * (1 - method.beta1))
    stored = momentum * method.beta2 + gradient * (1 - method.beta2)
    candidate[key] = _narrow(name, "velocity", stored)
    return update


def _adam(method, step, name, slots, candidate, gradient):
    first = slots["first"]
    second = slots["second"]
    m = candidate[first].astype(np.float64) * method.beta1
    v = candidate[second].astype(np.float64) * method.beta2
    candidate[first] = _narrow(name, "first", m + gradient * (1 - method.beta1))
    candidate[second] = _narrow(name, "second", v + gradient * gradient * (1 - method.beta2))
    denominator = candidate[second]
    if type(method) is AdamW and method.amsgrad:
        key = slots["maximum"]
        denominator = np.asarray(np.maximum(candidate[key], denominator))
        candidate[key] = denominator
    corrected = denominator.astype(np.float64) / _bias(method.beta2, step)
    numerator = candidate[first].astype(np.float64) / _bias(method.beta1, step)
    return numerator / (np.sqrt(corrected) + method.epsilon)


def propose(layout, prior, gradients, step, factor):
    """Compute candidate moments and FP64 directions without changing any live object."""
    candidate = pending(layout, prior)
    directions = {}
    with np.errstate(under="ignore"):
        for name, raw in gradients.items():
            group = layout.parameters[name]
            method = group.method
            slots = layout.slots[name]
            gradient = raw.astype(np.float64) * factor
            if type(method) is SGD:
                direction = _sgd(method, step, name, slots, candidate, gradient, group.decay)
            elif type(method) is Lion:
                direction = _lion(method, name, slots, candidate, gradient)
            else:
                direction = _adam(method, step, name, slots, candidate, gradient)
                if type(method) is LAMB:
                    # LAMB includes the regularizer in the global trust ratio.
                    direction = direction + group.decay * prior[slots["master"]].astype(np.float64)
            if not np.all(np.isfinite(direction)):
                raise NumericalIssue(name, "direction")
            directions[name] = direction
    return candidate, directions


def apply(layout, candidate, directions, rates, trust):
    """Update masters, storing any moving averages only after the final FP32 narrowing."""
    with np.errstate(under="ignore"):
        for name, direction in directions.items():
            slots = layout.slots[name]
            key = slots["master"]
            current = candidate[key].astype(np.float64)
            group = layout.parameters[name]
            method = group.method
            if type(method) in (AdamW, Lion) or (type(method) is SGD and method.decoupled):
                # Decay the master independently. Adding decay to the
                # direction first can erase it at large weight scales.
                current *= 1 - rates[name] * group.decay
            weight = current - rates[name] * trust.get(name, 1.0) * direction
            candidate[key] = _narrow(name, "master", weight)
            if layout.ema is not None:
                key = slots["average"]
                average = candidate[key].astype(np.float64)
                new = candidate[slots["master"]].astype(np.float64)
                value = average * layout.ema + new * (1 - layout.ema)
                candidate[key] = _narrow(name, "average", value)
