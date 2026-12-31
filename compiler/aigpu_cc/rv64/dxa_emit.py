# SPDX-License-Identifier: Apache-2.0
"""Emit true warp-gather DXA issues and restore arbitrary logical block order."""

from __future__ import annotations

from ..ir import InvalidIR
from .dxa import Issue
from .emit import Kernel, coordinates, scalar_offset


PREAMBLE = b"""#include <vx_dxa.h>
#include <vx_barrier.h>
#ifndef VX_CFG_EXT_DXA_ENABLE
#error "DXA block_load requires the Vortex DXA extension"
#endif
"""


def _origins(k: Kernel, issue: Issue) -> tuple[str, ...]:
    """Record invalid signed coordinates before issuing on a safe substitute."""
    values = []
    for dim in range(issue.rank):
        location = ("program", f"{dim}u")
        signed = k.values[1].read(location)
        name = f"coord_{dim}"
        k.let(name, f"index_of({signed}, 0x80000000u, done, item)")
        values.append(name)
    return tuple(values)


def _restore(k: Kernel, issue: Issue, origins: tuple[str, ...]):
    block = issue.load
    d = block.descriptor
    width = d.tile_bytes // d.width
    with k.scope(f"for (uint32_t lane = threadIdx.x; lane < {width}u; lane += {k.stage.block}u)"):
        index = coordinates(block.shape, "lane")
        local = scalar_offset(index, block.local_steps)
        # The model coalesces row-major byte spans and checks an edge at
        # span entry. Mask each logical element independently, including
        # a last partial packed span whose first element was in range.
        valid = [f"({origins[i]} + {index[axis]} < {d.sizes[i]}u)"
                 for i, axis in enumerate(block.order)]
        k.let("inside", " && ".join(valid))
        k.store(f"inside ? local[{local}] : 0u", ("program", *index), raw=True)


def emit(k: Kernel):
    stage = k.stage
    issue = stage.dxa
    if type(issue) is not Issue:
        raise InvalidIR("expected a DXA stage")
    width = issue.load.descriptor.width * 8
    with k.scope(f"__kernel void {stage.symbol}(Arguments* __UNIFORM__ args)"):
        k.line("auto* arena = reinterpret_cast<uint8_t*>(args->arena);")
        k.line(f"auto* local = reinterpret_cast<uint{width}_t*>(__local_mem());")
        k.line(f"Completion done{{{stage.ordinal}u, Fault::none, 0, 0}};")
        k.line("vortex::barrier ready(0);")
        k.line("#pragma clang loop unroll(disable)")
        with k.scope(f"for (uint32_t program = blockIdx.x; program < {issue.programs}u; "
                     f"program += {stage.grid}u)"):
            k.let("item", f"program * {stage.block}u + threadIdx.x")
            k.line("++done.work;")
            origins = _origins(k, issue)
            # An empty window needs no transaction. In particular, do not
            # register an expected completion for an entirely clipped tile.
            overlaps = [f"({name} < {limit}u)" for name, limit in
                        zip(origins, issue.load.descriptor.sizes)]
            k.let("overlaps", " && ".join(overlaps))
            with k.scope("if (overlaps && get_sub_group_id() == 0)"):
                k.line("ready.expect_tx(1);")
                k.line(f"vx_dxa_issue_{issue.rank}d_wg({issue.assignment.slot}u, ready.id(), "
                       f"local, {', '.join(origins)});")
            k.line("ready.arrive_and_wait();")
            _restore(k, issue, origins)
            # A CTA must finish reading before warp 0 reuses the local tile.
            if issue.programs > stage.grid:
                k.line("ready.arrive_and_wait();")
        k.line("record(args, thread(), done);")
