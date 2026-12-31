# SPDX-License-Identifier: Apache-2.0
"""Emit checked SGD, AdamW and Lion state transitions directly in TensorIR."""

from __future__ import annotations

from ..autodiff.emit import Emitter
from ..ir import DType, InvalidIR
from .config import Adafactor, AdamW, Lion, SGD


def fold(e: Emitter, kind, values):
    """A deterministic balanced fold across otherwise unrelated parameter blocks."""
    row = tuple(values)
    if not row:
        raise InvalidIR(f"cannot combine an empty sequence with {kind}")
    while len(row) > 1:
        pairs = tuple(e.op(kind, row[i], row[i+1]) for i in range(0, len(row)-1, 2))
        row = pairs+(row[-1],) if len(row) % 2 else pairs
    return row[0]


def reduce(e: Emitter, kind, key):
    if not e.type(key).rank:
        return key
    return e.op(kind, key)


def finite(e: Emitter, value):
    return reduce(e, "all", e.op("isfinite", value))


def clip(e: Emitter, gradients, limit):
    """Clip global norm without forming an unscaled sum of squares.

    The factorization peak * length is retained for FP64 host reporting.
    Applying the cap to normalized components avoids a potentially
    subnormal scalar multiplier on very large inputs.
    """
    maxima = (reduce(e, "max", e.op("abs", value)) for value in gradients.values())
    peak = fold(e, "maximum", maxima)
    zero = e.fill(0.)
    no_mass = e.op("eq", peak, zero)
    scale = e.op("where", no_mass, e.fill(1.), peak)
    ratios = {key: e.op("div", value, scale) for key, value in gradients.items()}
    partials = [reduce(e, "sum", e.op("square", value)) for value in ratios.values()]
    length = e.op("sqrt", e.total(partials))
    if limit is None:
        return gradients, peak, length, e.fill(False, dtype=DType.BOOL)
    threshold = e.op("div", e.fill(limit), e.op("where", no_mass, e.fill(1.), length))
    shrink = e.op("gt", peak, threshold)
    result = {k: e.op("where", shrink, e.times(ratios[k], threshold), v)
              for k, v in gradients.items()}
    return result, peak, length, shrink


def _blend(e, previous, value, beta):
    """Convex moment blend with independently rounded FP32 coefficients."""
    return e.op("add", e.times(previous, e.fill(beta)), e.times(value, e.fill(1.-beta)))


def _sgd(e, method, g, old, control):
    if not method.momentum:
        return g, {}
    blend = e.op("add", e.times(old["velocity"], e.fill(method.momentum)),
                 e.times(g, e.fill(1.-method.dampening)))
    velocity = e.op("where", control["first"], g, blend)
    direction = g
    if method.nesterov:
        direction = e.op("add", g, e.times(velocity, e.fill(method.momentum)))
    else:
        direction = velocity
    return direction, {"velocity": velocity}


def _adam(e, method, g, old, control):
    mean = _blend(e, old["mean"], g, method.beta1)
    # Downweight before squaring. This allows a finite second moment
    # when the gradient square itself overflows FP32.
    new = e.times(e.fill(1.-method.beta2), g, g)
    square = e.op("add", e.times(old["square"], e.fill(method.beta2)), new)
    state = {"mean": mean, "square": square}
    variance = square
    if method.amsgrad:
        variance = e.op("maximum", square, old["maximum"])
        state["maximum"] = variance
    m = e.op("div", mean, control["bias1"])
    root = e.op("div", e.op("sqrt", variance), control["root2"])
    denominator = e.op("add", root, e.fill(method.epsilon))
    return e.op("div", m, denominator), state


def _lion(e, method, g, old):
    sign_input = _blend(e, old["mean"], g, method.beta1)
    zero = e.fill(0.)
    negative = e.op("where", e.op("lt", sign_input, zero), e.fill(-1.), zero)
    direction = e.op("where", e.op("gt", sign_input, zero), e.fill(1.), negative)
    return direction, {"mean": _blend(e, old["mean"], g, method.beta2)}


def proposal(e: Emitter, group, gradient, old, control):
    """Emit a candidate update. No state is modified until all groups pass their checks."""
    primal = old["parameter"]
    master = old.get("master", primal)
    g = e.op("neg", gradient) if group.maximize else gradient
    rate = control["rate"]
    if isinstance(group.method, Adafactor):
        from .factor import update
        return update(e, group, g, old, control)
    base = master
    if group.weight_decay:
        decay = e.fill(group.weight_decay)
        if group.decoupled:
            factor = e.op("sub", e.fill(1.), e.times(rate, decay))
            base = e.times(base, factor)
        else:
            g = e.op("add", g, e.times(master, decay))
    method = group.method
    if isinstance(method, SGD):
        direction, slots = _sgd(e, method, g, old, control)
    elif isinstance(method, AdamW):
        direction, slots = _adam(e, method, g, old, control)
    elif isinstance(method, Lion):
        direction, slots = _lion(e, method, g, old)
    else:
        raise InvalidIR("optimizer is not supported by the training compiler")
    updated = e.op("sub", base, e.times(rate, direction))
    if "master" in old:
        slots["master"] = updated
    slots["parameter"] = e.cast(updated, e.type(primal).dtype)
    return slots
