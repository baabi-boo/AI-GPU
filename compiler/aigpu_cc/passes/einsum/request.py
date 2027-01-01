# SPDX-License-Identifier: Apache-2.0
"""Checked and reproducible contraction requests. Read only types and search controls."""

from __future__ import annotations

from dataclasses import fields

from ...bundle import publish_new, read_file
from ...ir import InvalidIR
from ...ir.codec import decode_json, encode_json, parse_type, type_record

from .equation import Equation, MAX_INPUTS
from .plan import Plan
from .planning import Limits, Policy


FORMAT = "aigpu.einsum.request.v1"
_MAX_BYTES = 64 << 10


def _check(data, required, optional, what):
    if type(data) is not dict or not required <= data.keys() <= required | optional:
        raise InvalidIR(f"invalid {what} fields")


def _operand(data):
    _check(data, {"shape", "dtype"}, {"layout"}, "operand")
    return parse_type({"layout": "row", **data})


def _policy(data):
    _check(data, set(), {f.name for f in fields(Policy)}, "policy")
    options = data.copy()
    if "limits" in options:
        limits = options["limits"]
        _check(limits, set(), {f.name for f in fields(Limits)}, "limits")
        options["limits"] = Limits(**limits)
    return Policy(**options)


def parse(data) -> Plan:
    """Parse a versioned request and recompute the plan, including every selected bound."""
    values = decode_json(data, limit=_MAX_BYTES)
    _check(values, {"format", "expression", "operands"}, {"policy", "path"}, "request")
    if values["format"] != FORMAT:
        raise InvalidIR("unsupported contraction format")
    operands = values["operands"]
    if type(operands) is not list or not 1 <= len(operands) <= MAX_INPUTS:
        raise InvalidIR("expected a bounded operand array")
    equation = Equation(values["expression"], [_operand(t) for t in operands])
    policy = _policy(values.get("policy", {}))
    if "path" in values and values["path"] is None:
        raise InvalidIR("an explicit path cannot be null")
    return Plan(equation, policy, path=values.get("path"))


def serialize(plan: Plan, *, choice=None) -> bytes:
    """Keep an existing explicit path or freeze a chosen frontier entry by index."""
    if type(plan) is not Plan:
        raise InvalidIR("expected a contraction plan")
    record = {
        "format": FORMAT,
        "expression": plan.equation.expression,
        "operands": [type_record(t.type) for t in plan.equation.terms],
        "policy": plan.policy.describe(),
    }
    if choice is not None:
        record["path"] = plan.select(choice).path
    elif plan.specified:
        record["path"] = plan.winner.path
    data = encode_json(record, pretty=True)
    if len(data) > _MAX_BYTES:
        raise InvalidIR("contraction request exceeds size limit")
    return data


def read_request(path):
    return parse(read_file(path, limit=_MAX_BYTES))


def write_request(path, plan, *, choice=None):
    publish_new(path, serialize(plan, choice=choice))
