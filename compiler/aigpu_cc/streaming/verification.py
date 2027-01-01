# SPDX-License-Identifier: Apache-2.0
"""Independent exact comparison for small complete contractions and adjoints."""

from __future__ import annotations

from aigpu_sdk.weights import open_weights

from .. import rv64
from ..frontend import read_checkpoint
from ..ir import Builder, InvalidIR
from ..ir.types import MAX_ADDRESS, integer
from ..passes import einsum as es

from .plan import Plan


def check(plan, directory, output, *, tolerance=rv64.Tolerance(),
          budget=es.Budget(), max_bytes=256 << 20):
    """Compare against a single-rounding exact mathematical result.

    This optional independent oracle materializes the complete small
    example. max_bytes applies to the total raw input and output payload.
    Neither the tile contraction path nor its summation order is reused.
    """
    if type(plan) is not Plan or type(tolerance) is not rv64.Tolerance:
        raise InvalidIR("expected a stream plan and comparison tolerance")
    integer(max_bytes, "verification bytes", 0, MAX_ADDRESS)
    required = sum(p.type.nbytes for p in plan.inputs+plan.outputs)
    if required > max_bytes:
        raise InvalidIR(f"verification payload {required} exceeds {max_bytes}")
    with open_weights(output) as store:
        if store.metadata.get("aigpu.stream.plan") != plan.digest():
            raise InvalidIR("output checkpoint identifies a different stream plan")
    example = es.Case.load(plan.equation, directory, gradients=plan.gradients, budget=budget,
                           max_bytes=max_bytes)
    witness = Builder("stream_results")
    names = [witness.input(p.name, p.type) for p in plan.outputs]
    actual = read_checkpoint(witness.finish(*names), output, max_bytes=max_bytes)
    expected = (example.expected.output, *example.expected.gradients)
    measurements = tuple(rv64.compare_tensor(key, value, actual[key], tolerance)
                         for key, value in zip(names, expected, strict=True))
    return es.Verification(tolerance, measurements)
