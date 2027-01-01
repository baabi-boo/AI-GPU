# SPDX-License-Identifier: Apache-2.0
"""Prepare shape variants, limits and stable output contracts without reading tensor data."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib

from .. import autodiff as ad
from ..ir import InvalidIR
from ..ir.codec import encode_json
from ..passes import einsum as es

from .grid import Grid, Port
from .lowering import Update, Variant, updates
from .traffic import Demand, Export, IO, Limits, Traffic, demand, storage


def _address(port, tile):
    window = port.window(tile)
    width = port.type.dtype.bytes
    first, _ = next(window.spans(width, max_runs=window.runs))
    return {
        "name": port.name, "start": window.start, "stop": window.stop,
        "first_byte": first, "runs": window.runs, "bytes": window.elements*width,
        "first_visit": port.first(tile), "last_visit": port.last(tile),
    }


@dataclass(frozen=True, slots=True, init=False)
class Plan:
    """Search the largest tile, then lower the same tree for every exact tail.

    The tree is local to each tile. A projected value may participate in a
    second, ordered reduction over tiles. TensorIR handles both phases.
    """

    grid: Grid
    policy: es.Policy
    gradients: bool
    differentiation: ad.Policy | None
    compensated: bool
    inputs: tuple[Port, ...]
    outputs: tuple[Port, ...]
    targets: tuple[Update, ...]
    variants: tuple[Variant, ...] = field(repr=False)
    demands: tuple[IO, ...]
    traffic: Traffic
    limits: Limits
    export: Export

    def __init__(self, equation, widths, *, order=None, policy=es.Policy(), path=None,
                 gradients=False, differentiation=None, compensated=True,
                 limits=Limits(), export=Export()):
        if type(limits) is not Limits or type(export) is not Export:
            raise InvalidIR("expected stream limits and export settings")
        if type(policy) is not es.Policy:
            raise InvalidIR("expected local contraction policy")
        if differentiation is not None and (not gradients or type(differentiation) is not ad.Policy):
            raise InvalidIR("a differentiation policy requires a gradient program")
        if gradients and differentiation is None:
            differentiation = ad.Policy()
        grid = Grid(equation, widths, order=order)
        limits.check(tiles=grid.count, variants=grid.variants)
        inputs, outputs = grid.ports(gradients)
        targets = updates(outputs, compensated)
        scratch, layout = storage(targets, export, limits)
        variants = []
        charges = []
        total = Demand()
        for tile, count in grid.catalog():
            transfers = demand(tile, inputs, targets, limits)
            flags = sum(u.compensated for u in targets)
            limits.check(arguments_bytes=transfers.transferred+flags)
            local = grid.local(tile.index)
            recipe = es.Plan(local, policy, path=path)
            if path is None:
                path = recipe.winner.path
            program = es.Program(recipe, gradients=gradients, differentiation=differentiation)
            item = Variant.build(tile, count, program, inputs, targets)
            if (item.input_bytes != transfers.source_bytes+transfers.prior_bytes+flags
                    or item.output_bytes != transfers.written_bytes):
                raise InvalidIR("internal tile payload accounting error")
            total = total.include(item, transfers, limits)
            variants.append(item)
            charges.append(transfers)
        if total.tiles != grid.count or len(variants) != grid.variants:
            raise InvalidIR("internal incomplete tile coverage")
        traffic = Traffic(total, scratch, layout)
        limits.check(transfer_bytes=traffic.transfer_bytes)
        for key, value in (
                ("grid", grid), ("policy", policy), ("gradients", gradients),
                ("differentiation", differentiation), ("compensated", compensated),
                ("inputs", inputs), ("outputs", outputs), ("targets", targets),
                ("variants", tuple(variants)), ("demands", tuple(charges)),
                ("traffic", traffic), ("limits", limits), ("export", export)):
            object.__setattr__(self, key, value)

    @property
    def equation(self):
        return self.grid.equation

    @property
    def path(self):
        return self.variants[0].program.plan.winner.path

    def inspect(self, index):
        """Explain the exact input and scratch windows for a single iteration."""
        tile = self.grid.at(index)
        return {
            "tile": tile.describe(),
            "inputs": [_address(p, tile) for p in self.inputs],
            "updates": [
                {**_address(t.result, tile), "priors": t.prior, "planes": t.planes,
                 "done": t.done} for t in self.targets
            ],
            "traffic": asdict(self.demands[tile.variant]),
        }

    def describe(self):
        return {
            "format": "aigpu.stream.plan.v1",
            "grid": self.grid.describe(),
            "policy": self.policy.describe(),
            "path": self.path,
            "gradients": self.gradients,
            "differentiation": asdict(self.differentiation) if self.gradients else None,
            "compensated": self.compensated,
            "inputs": [p.describe(self.grid) for p in self.inputs],
            "outputs": [p.describe(self.grid) for p in self.outputs],
            "limits": asdict(self.limits),
            "export": asdict(self.export),
            "variants": [
                {**variant.describe(), "traffic": asdict(transfers)}
                for variant, transfers in zip(self.variants, self.demands)
            ],
            "traffic": self.traffic.describe(),
        }

    def digest(self):
        return hashlib.sha256(encode_json(self.describe())).hexdigest()
