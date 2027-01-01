# SPDX-License-Identifier: Apache-2.0
"""Emit a Vortex multi-entry source translation unit from typed operations."""

from __future__ import annotations

from ..ir import InvalidIR
from ..ir.infer import ELEMENTWISE, PACKED
from ..ir.shape import MOVEMENT, REDUCTIONS
from .dxa_emit import PREAMBLE as DXA_PREAMBLE, emit as emit_dxa
from .elementwise import elementwise, generator, quantized
from .emit import Kernel
from .flash import emit as emit_attention
from .layers import layer
from .lowp import packed
from .maps import emit as emit_map
from .fold import emit as emit_fold
from .scan import emit as emit_scan
from .moe import emit as emit_moe
from .movement import movement
from .mx import emit as emit_mx
from .norm import emit as emit_norm
from .plan import Plan
from .reductions import reduction
from .sparse import emit as emit_sparse
from .tiled import emit as emit_tile
from .wgmma import emit as emit_group
from .wmma import emit as emit_matrix


MAX_SOURCE = 8 << 20


def _body(kernel: Kernel):
    kind = kernel.kind
    if kind in ELEMENTWISE or kind in ("swiglu", "geglu"):
        elementwise(kernel)
    elif kind in MOVEMENT:
        movement(kernel)
    elif kind in REDUCTIONS:
        reduction(kernel)
    elif kind in PACKED:
        packed(kernel)
    elif kind in ("requantize", "quantize", "dequantize"):
        quantized(kernel)
    elif kind in ("fill", "arange"):
        generator(kernel)
    else:
        layer(kernel)


def emit_source(plan: Plan) -> bytes:
    """No user-defined label, path, or operation name is interpolated into C++."""
    if type(plan) is not Plan:
        raise InvalidIR("expected an RV64 plan")
    unit = bytearray(b'#include "device.hpp"\nusing namespace aigpu;\n')
    if any(stage.operation.kind in PACKED or (stage.norm and stage.norm.problem.output.packed)
           for stage in plan.stages):
        unit += b'#include "lowp.hpp"\n'
    if any(stage.mx is not None for stage in plan.stages):
        unit += b'#include "mx.hpp"\n'
    if any(stage.dxa is not None for stage in plan.stages):
        unit += DXA_PREAMBLE
    for stage in plan.stages:
        kernel = Kernel(plan, stage)
        if stage.dxa is not None:
            emit_dxa(kernel)
        elif stage.maps is not None:
            emit_map(kernel)
        elif stage.fold is not None:
            emit_fold(kernel)
        elif stage.scan is not None:
            emit_scan(kernel)
        elif stage.norm is not None:
            emit_norm(kernel)
        elif stage.moe is not None:
            emit_moe(kernel)
        elif stage.sparse is not None:
            emit_sparse(kernel)
        elif stage.flash is not None:
            emit_attention(kernel)
        elif stage.mx is not None:
            emit_mx(kernel)
        elif stage.wgmma is not None:
            emit_group(kernel)
        elif stage.warp_program is not None:
            emit_matrix(kernel)
        elif stage.tile is not None:
            emit_tile(kernel)
        else:
            with kernel.entry():
                _body(kernel)
        unit += b"\n" + kernel.source().encode("ascii")
        if len(unit) > MAX_SOURCE:
            raise InvalidIR(f"kernel source budget exceeded at {stage.operation.name}")
    return bytes(unit)
