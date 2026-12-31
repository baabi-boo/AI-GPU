# SPDX-License-Identifier: Apache-2.0
"""Interpret the admitted CTA stripe and hidden-band schedule with FP32 reductions."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import struct

import numpy as np

from ..ir import InvalidIR, Tensor
from ..reference import Limits
from .arithmetic import _Operands
from .schedule import Program


@dataclass(frozen=True, slots=True)
class Receipt:
    tiles: int
    route_visits: int
    hidden_bands: int
    hidden_elements: int
    products: int
    barriers: int
    stores: int
    route_sha256: str

    def check(self, program: Program):
        g, p = program.grid, program.problem
        observed = (self.tiles, self.route_visits, self.hidden_bands, self.hidden_elements,
                    self.products, self.barriers, self.stores)
        planned = (g.tiles, g.tiles*p.k, g.tiles*p.k*g.bands, g.tiles*p.k*p.hidden,
                   program.cost.products, program.cost.barriers, p.operation.type.numel)
        if observed != planned:
            raise InvalidIR("expert execution counters differ from the planned tile coverage")

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Replay:
    output: Tensor
    receipt: Receipt


def replay(program: Program, args: tuple[Tensor, ...], *, limits: Limits = Limits()):
    """Apply the declared storage rounding and account for all recomputed projections.

    The replay counts each producer once per CTA. This re-creates the
    arithmetic at each destination without interleaving independent CTAs.
    """
    if type(program) is not Program or type(limits) is not Limits:
        raise InvalidIR("expected an expert program and host replay limits")
    g, p = program.grid, program.problem
    limits.check_node(p.operation, p.inputs)
    if program.cost.work > limits.max_work:
        raise InvalidIR("tiled expert replay exceeds work limit")
    data = _Operands(p, args)
    result = np.empty(p.operation.type.shape, np.float32)
    digest = hashlib.sha256()
    digest.update(struct.pack("<III", p.tokens, p.experts, p.k))
    tiles = visits = bands = hidden = products = barriers = stores = 0
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        for tile in range(g.tiles):
            token, stripe = divmod(tile, g.splits)
            first = stripe*g.output_tile
            columns = slice(first, min(first+g.output_tile, p.outputs))
            output = np.zeros(columns.stop-first, np.float32)
            row = data.routes.at(token)
            tiles += 1
            barriers += 1
            for route in row.choices:
                visits += 1
                if stripe == 0:
                    digest.update(struct.pack("<If", route.expert, route.weight))
                down = np.zeros_like(output)
                for band in range(g.bands):
                    bands += 1
                    span = g.window(band)
                    features = data.project(token, route.table, slice(span.start, span.stop))[3]
                    hidden += len(features)
                    products += len(features)*p.width*(1+p.gated)
                    barriers += 1
                    for feature, value in zip(span, features, strict=True):
                        down += data.read(2, route.table, feature, columns)*value
                        products += len(down)
                    barriers += 1
                output += down*np.float32(route.weight)
            if p.residual:
                output += data.residual[token, columns]
            result[token, columns] = output
            stores += len(output)
    receipt = Receipt(tiles, visits, bands, hidden, products, barriers, stores, digest.hexdigest())
    receipt.check(program)
    return Replay(Tensor.from_array(result, p.operation.type), receipt)
