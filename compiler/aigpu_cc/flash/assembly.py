# SPDX-License-Identifier: Apache-2.0
"""Readable assembly for the checked attention schedule before source lowering."""

from __future__ import annotations

import struct

from ..ir import InvalidIR
from ..tile.block import LANES
from .planner import Program
from .problem import Operand


def listing(program: Program):
    if type(program) is not Program:
        raise InvalidIR("expected an online attention program")
    p = program.problem
    g = program.grid
    s = g.shape
    schedule = program.pipeline
    lines = [
        f"attention @{p.operation.name} ({', '.join('%'+v for v in p.operation.inputs)})",
        f"  grid {g.blocks} cta {s.warps}x{LANES} persistent tiles={g.tiles} order={g.traversal.order.value}",
        f"  scores b={p.batch} h={p.heads} q={p.queries} k={p.keys} d={p.width} v={p.channels}",
        f"  reader warps=[0,{s.consumers}) heads={s.heads} queries={s.queries} kv_group={p.group}",
        f"  channels {s.channels} lane_slots={s.registers} passes={g.columns.count}",
    ]
    for operand in Operand:
        if operand is Operand.MASK and not p.mask:
            continue
        name = p.name(operand)
        lines.append(f"  bind %{name} {operand.value} {p.spec(operand).dtype.value} strides={p.strides(operand)}")
    storage = program.storage
    lines.append(f"  scratch bytes={storage.local_bytes} slots={storage.slots} stride={storage.stride}")
    for panel in storage.panels:
        team = storage.job(panel.operand).writers
        base = storage.base(panel.operand, 0)
        direction = "down" if panel.down else "across"
        lines.append(f"    {panel.operand.value} fp32[{panel.rows},{panel.columns}] bank=xor(row,col) "
                     f"byte={base} writers=[{team.first},{team.end}) {direction}")
    lines.append(f"  registers q={g.chunks}xf32 numerator={s.registers}xf64 peak=f32 mass=f64")
    if schedule.preload:
        lines.append(f"  prefill count={schedule.preload} zero_tail")
        lines.append("  sync.cta publish")
    lines.append(f"  stream panels={schedule.count} length={s.keys} final={g.keys.final}")
    if schedule.slots == 1:
        lines.append("    copy.kv current zero_tail")
        lines.append("    sync.cta publish")
    elif schedule.preload < schedule.count:
        lines.append(f"    copy.kv if_in_range current+{schedule.slots-1} zero_tail")
    scale = struct.unpack("<I", struct.pack("<f", p.scale))[0]
    lines.extend([
        "    for_each_key.live ascending",
        f"      dot.lane.f32 chunks={g.chunks} stride={LANES} no_contract",
        "      shuffle.xor.add.f32 4 2 1",
        f"      score scale=0x{scale:08x} mask={p.mask_kind}",
        f"      interval align={p.align} left={p.left} right={p.right}",
        "      online.rescale.f64 peak mass numerator",
        "    sync.cta retire",
        f"  normalize.f64 empty={'zero' if p.allow_empty else 'nan'}",
        f"  store.{p.dtype.value} %{p.operation.name} live_only",
    ])
    return "\n".join(lines)
