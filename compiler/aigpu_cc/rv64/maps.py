# SPDX-License-Identifier: Apache-2.0
"""Emit verified scalar register streams as inline assembly over typed addresses."""

from __future__ import annotations

from ..scalar import LANES
from ..ir import InvalidIR


def _addresses(k, frame):
    for i, address in enumerate(k.values):
        element = address.element(k.index, k.shape)
        yield f"src{i}", f"{address.pointer} + 4u * ({element})"
    yield "out", f"{k.target.pointer} + 4u * ({k.target.element(k.index)})"
    if frame.nbytes:
        # Slots occupy adjacent stripes of a warp-private section.
        base = "reinterpret_cast<uint8_t*>(__local_mem())"
        warp = f"(threadIdx.x / {LANES}u) * {frame.warp_bytes}u"
        lane = f"(threadIdx.x % {LANES}u) * {frame.stride}u"
        yield "scratch", f"{base} + {warp} + {lane}"


def emit(k):
    program = k.stage.maps
    if tuple(value.spec for value in k.values) != program.operands:
        raise InvalidIR("map kernel operand types differ from its register program")
    with k.entry():
        k.line("__asm__ volatile(")
        for word in program.words:
            k.line(f'  "{word.text}\\n\\t"')
        k.line("  :")
        addresses = tuple(_addresses(k, program.scratch))
        for i, (name, expression) in enumerate(addresses):
            prefix = ":" if not i else " "
            suffix = "," if i+1 < len(addresses) else ""
            k.line(f'  {prefix} [{name}] "r"({expression}){suffix}')
        clobbers = ['"memory"', *(f'"f{n}"' for n in program.used_registers)]
        k.line("  : " + ", ".join(clobbers) + ");")
