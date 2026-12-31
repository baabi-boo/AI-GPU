# SPDX-License-Identifier: Apache-2.0
"""Compose adapters in factor space or affine-combine materialized projections."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from types import MappingProxyType
from typing import Mapping

import numpy as np

from ..ir import DType, InvalidIR, Tensor, fingerprint
from ..ir.types import MAX_ADDRESS, integer
from ..training.config import fp32
from .bank import Bank
from .config import Target
from .fit import replan
from .lower import graph_work
from .plan import Plan
from .verify import digest


@dataclass(frozen=True, slots=True)
class Term:
    bank: Bank = field(repr=False)
    coefficient: float = 1.

    def __post_init__(self):
        if type(self.bank) is not Bank:
            raise InvalidIR("each composition term requires a bank")
        value = fp32(self.coefficient, "adapter mixture coefficient")
        if not value:
            raise InvalidIR("omit adapters with zero coefficient")
        object.__setattr__(self, "coefficient", value)

    def describe(self):
        return {"bank_sha256": self.bank.digest, "coefficient": self.coefficient}


@dataclass(frozen=True, slots=True)
class CompositionBudget:
    max_terms: int = 32
    max_input_bytes: int = 256 << 20
    max_work: int = 1_000_000_000

    def __post_init__(self):
        integer(self.max_terms, "adapter terms", 1, 4096)
        integer(self.max_input_bytes, "composition bytes", 1, MAX_ADDRESS)
        integer(self.max_work, "composition work", 1, (1 << 63)-1)

    def admit(self, terms, *, materialize):
        if type(terms) not in (tuple, list) or not all(type(t) is Term for t in terms):
            raise InvalidIR("expected a bounded list of adapter terms")
        integer(len(terms), "number of adapter terms", 1, self.max_terms)
        first = terms[0].bank.plan
        work = size = 0
        for t in terms:
            plan = t.bank.plan
            size += plan.parameter_bytes
            if materialize:
                work += graph_work(plan.merge)+24*sum(v.type.numel for v in plan.base.values())
            else:
                work += sum(v.type.numel for v in t.bank.values.values())
            if size > self.max_input_bytes or work > self.max_work:
                raise InvalidIR("adapter composition exceeds input or work limit")
            if (first.original != plan.original
                    or tuple(p.geometry for p in first.layers) != tuple(p.geometry for p in plan.layers)):
                raise InvalidIR("mixture requires matching frozen models and selected projections")
        return first, work


def _combined_types(terms, plan, mode, precision):
    for index, layer in enumerate(plan.layers):
        key = layer.geometry.weight
        components = [t.bank.plan.layers[index] for t in terms]
        if any(p.magnitude is not None for p in components):
            raise InvalidIR("direction-normalized factors require blending materialized weights")
        rank = sum(p.target.rank for p in components)
        if rank > layer.geometry.rank_limit:
            raise InvalidIR(f"{key}: total factor rank exceeds matrix order; use blend and fit")
        yield Target(key, rank, mode=mode, precision=precision)


def _component(term, index):
    layer = term.bank.plan.layers[index]
    # Split the magnitude between factors to limit overflow in either
    # stored scale. Leave the coefficient sign on B.
    factor = math.sqrt(abs(term.coefficient)*layer.target.scale)
    base = term.bank.values
    a = base[layer.a].array().astype(np.float64)*factor
    b = base[layer.b].array().astype(np.float64)*math.copysign(factor, term.coefficient)
    return a, b


def concatenate(terms, *, mode="parallel", precision="fp32", budget=CompositionBudget()):
    """Stack A vertically and B horizontally so there are no cross-bank products.

    This preserves the real-arithmetic sum of additive updates. The
    resulting bank has unit scale, no dropout and its own storage
    rounding. Use audit() to measure its deployment error.
    """
    if type(budget) is not CompositionBudget or mode not in ("parallel", "materialized"):
        raise InvalidIR("expected an additive output mode and a composition budget")
    source, _ = budget.admit(terms, materialize=False)
    plan = replan(source, tuple(_combined_types(terms, source, mode, precision)))
    values = {}
    for index, p in enumerate(plan.layers):
        pairs = [_component(t, index) for t in terms]
        a, b = zip(*pairs, strict=True)
        values[p.a] = Tensor.from_array(np.concatenate(a, axis=-2), p.types[p.a])
        values[p.b] = Tensor.from_array(np.concatenate(b, axis=-1), p.types[p.b])
    return plan.bind(values)


@dataclass(frozen=True, slots=True)
class Blend:
    """Affine combination of fully materialized projection tensors in FP32."""

    plan: Plan = field(repr=False)
    terms: tuple[Term, ...]
    weights: Mapping[str, Tensor]
    work: int

    def describe(self):
        return {
            "base_sha256": fingerprint(self.plan.original), "terms": [t.describe() for t in self.terms],
            "work": self.work, "weights_sha256": digest(self.weights),
            "weights": {k: t.digest() for k, t in self.weights.items()},
        }

    def deploy(self):
        """Round once to the original model precision and replace the selected constants."""
        data = {p.merged: Tensor.from_array(self.weights[p.geometry.weight].array(), p.geometry.base)
                for p in self.plan.layers}
        return self.plan.complete_merge(data)


def _add(total, remainder, term):
    # Compensated accumulation keeps a small update when large terms
    # cancel. Accumulate the base independently of its perturbations.
    after = total+term
    low = np.where(np.abs(total) >= np.abs(term), (total-after)+term, (term-after)+total)
    remainder += low
    return after


def blend(terms, *, budget=CompositionBudget()):
    """Compute base + sum_i c_i (merged_i - base) in compensated FP64.

    Unlike factor concatenation this incorporates direction normalization
    and storage rounding at each source. Combine into a new frozen model
    with deploy() or fit a fresh compressed adapter to weights.
    """
    if type(budget) is not CompositionBudget:
        raise InvalidIR("expected a composition budget")
    plan, work = budget.admit(terms, materialize=True)
    totals = {k: tensor.array().astype(np.float64) for k, tensor in plan.base.items()}
    errors = {k: np.zeros_like(v) for k, v in totals.items()}
    for term in terms:
        model = term.bank.merge_reference()
        for name in totals:
            value = model.values[name].value.array().astype(np.float64)
            # Two separate contributions preserve the base correction
            # when its magnitude is far from the merged value.
            totals[name] = _add(totals[name], errors[name], value*term.coefficient)
            old = plan.base[name].array().astype(np.float64)
            totals[name] = _add(totals[name], errors[name], old*(-term.coefficient))
    result = {}
    for key, total in totals.items():
        combined = Tensor.from_array(total+errors[key], plan.base[key].type.cast(DType.FP32))
        if not np.isfinite(combined.array()).all():
            raise ArithmeticError(f"{key}: blended weight exceeds FP32 range")
        result[key] = combined
    return Blend(plan, tuple(terms), MappingProxyType(result), work)
