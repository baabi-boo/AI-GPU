# SPDX-License-Identifier: Apache-2.0
"""Stable requests for disk-backed contractions, independent of the local target."""

from __future__ import annotations

from dataclasses import asdict, fields

from .. import autodiff as ad
from ..bundle import publish_new, read_file
from ..ir import InvalidIR
from ..ir.codec import decode_json, encode_json, type_record
from ..passes.einsum.equation import Equation, MAX_INPUTS
from ..passes.einsum.request import _check, _operand, _policy

from .plan import Plan
from .traffic import Export, Limits


FORMAT = "aigpu.stream.request.v1"
_MAX_BYTES = 128 << 10


def _options(data, key, cls):
    settings = data.get(key, {})
    _check(settings, set(), {f.name for f in fields(cls)}, key)
    return cls(**settings)


def parse(document):
    """Validate the entire request before reading any data from the model."""
    data = decode_json(document, limit=_MAX_BYTES)
    required = {"format", "expression", "operands", "widths"}
    optional = {"order", "policy", "path", "gradients", "differentiation",
                "compensated", "limits", "export"}
    _check(data, required, optional, "stream request")
    if data["format"] != FORMAT:
        raise InvalidIR("unsupported stream request format")
    operands = data["operands"]
    if type(operands) is not list or not 1 <= len(operands) <= MAX_INPUTS:
        raise InvalidIR("expected a bounded operand array")
    equation = Equation(data["expression"], [_operand(t) for t in operands])
    if "order" in data and type(data["order"]) is not list:
        raise InvalidIR("expected a loop order array")
    if "path" in data and data["path"] is None:
        raise InvalidIR("explicit path cannot be null")
    differentiation = None
    if "differentiation" in data:
        differentiation = _options(data, "differentiation", ad.Policy)
    return Plan(
        equation, data["widths"], order=data.get("order"), policy=_policy(data.get("policy", {})),
        path=data.get("path"), gradients=data.get("gradients", False),
        differentiation=differentiation, compensated=data.get("compensated", True),
        limits=_options(data, "limits", Limits), export=_options(data, "export", Export),
    )


def serialize(plan):
    """Freeze the selected contraction tree, including order, limits and precision."""
    if type(plan) is not Plan:
        raise InvalidIR("expected a stream plan")
    request = {
        "format": FORMAT,
        "expression": plan.equation.expression,
        "operands": [type_record(t.type) for t in plan.equation.terms],
        "widths": plan.grid.widths,
        "order": plan.grid.names,
        "path": plan.path,
        "policy": plan.policy.describe(),
        "gradients": plan.gradients,
        "compensated": plan.compensated,
        "limits": asdict(plan.limits),
        "export": asdict(plan.export),
    }
    if plan.gradients:
        request["differentiation"] = asdict(plan.differentiation)
    encoded = encode_json(request, pretty=True)
    if len(encoded) > _MAX_BYTES:
        raise InvalidIR("stream request exceeds size limit")
    return encoded


def read_request(path):
    return parse(read_file(path, limit=_MAX_BYTES))


def write_request(path, plan):
    publish_new(path, serialize(plan))
