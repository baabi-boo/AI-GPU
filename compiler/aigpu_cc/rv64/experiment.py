# SPDX-License-Identifier: Apache-2.0
"""Prune cooperative matrix schedules under explicit budgets before any application build."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from itertools import product
from typing import Iterable

from ..conv import Order as ConvOrder
from ..ir import Graph, InvalidIR, fingerprint
from ..ir.codec import encode_json
from ..ir.types import integer
from ..norm import Cache as RowCache
from ..passes import CapacityError
from ..reference import Limits
from ..simt import Staging
from ..tile import Traversal
from ..wgmma import Source
from .build import sha256
from .compare import Tolerance
from .plan import Options, Plan, lower
from .source import emit_source


MAX_VARIANTS = 64
MAX_MEASUREMENTS = 256
MAX_COMPILE = 16


_BACKENDS = ("tiling", "wmma", "mx", "wgmma", "flash", "norm", "moe", "sparse", "conv", "fold", "scan")


def _backend(variant: Options) -> str:
    selected = tuple(name for name in _BACKENDS if getattr(variant, name) is not None)
    if len(selected) != 1:
        raise InvalidIR("a tuning design must use one matrix backend or one cooperative row backend")
    return selected[0]


@dataclass(frozen=True, slots=True)
class Budget:
    """Separate limits on actual compiles, invocations, arena storage and estimated work."""

    compile_count: int = 4
    repetitions: int = 1
    work: int = 200_000_000
    arena_bytes: int = 1 << 30

    def __post_init__(self):
        integer(self.compile_count, "maximum builds", 1, MAX_COMPILE)
        integer(self.repetitions, "repetition count", 1, 32)
        integer(self.work, "aggregate device work", 1, (1 << 63) - 1)
        integer(self.arena_bytes, "aggregate initial and returned bytes", 1, (1 << 48) - 1)
        if self.compile_count * self.repetitions > MAX_MEASUREMENTS:
            raise InvalidIR("measurement budget exceeds the invocation limit")


@dataclass(frozen=True, slots=True)
class Design:
    """One graph, admissible launch choices and a correctness contract shared by all choices."""

    graph: Graph
    variants: tuple[Options, ...]
    budget: Budget = Budget()
    tolerance: Tolerance = Tolerance()
    reference: Limits = Limits()

    def __post_init__(self):
        if type(self.graph) is not Graph or type(self.budget) is not Budget:
            raise InvalidIR("a tuning design requires a checked graph and budget")
        if type(self.tolerance) is not Tolerance or type(self.reference) is not Limits:
            raise InvalidIR("invalid tuning comparison contract")
        if (type(self.variants) is not tuple or not 1 <= len(self.variants) <= MAX_VARIANTS
                or any(type(v) is not Options or not any(getattr(v, k) for k in _BACKENDS)
                       for v in self.variants)):
            raise InvalidIR(f"expected one to {MAX_VARIANTS} cooperative variants")
        if len(set(self.variants)) != len(self.variants):
            raise InvalidIR("repeated tuning variant")
        first = self.variants[0]
        selected = _backend(first)
        for variant in self.variants[1:]:
            if _backend(variant) != selected:
                raise InvalidIR("a tuning design must use one matrix backend or one cooperative row backend")
            common = replace(variant, block=first.block, max_blocks=first.max_blocks,
                             tiling=first.tiling, wmma=first.wmma, mx=first.mx, wgmma=first.wgmma,
                             flash=first.flash, norm=first.norm, moe=first.moe,
                             sparse=first.sparse, conv=first.conv, fold=first.fold, scan=first.scan)
            if first.scan and first.scan.min_width != variant.scan.min_width:
                raise InvalidIR("prefix schedules must share the minimum scan extent")
            if first.fold and (first.fold.min_width != variant.fold.min_width
                               or first.fold.local_bytes != variant.fold.local_bytes):
                raise InvalidIR("reduction schedules must share width and LMEM admission criteria")
            if first.moe and (variant.moe.fuse_router != first.moe.fuse_router
                              or variant.moe.fuse_residual != first.moe.fuse_residual):
                raise InvalidIR("expert schedules must share routing and residual fusion choices")
            if first.norm and (variant.norm.algorithm != first.norm.algorithm
                               or variant.norm.residual != first.norm.residual
                               or variant.norm.quantization != first.norm.quantization):
                raise InvalidIR("normalization schedules must share arithmetic and fusion choices")
            if first.flash and first.flash.fusion != variant.flash.fusion:
                raise InvalidIR("all attention schedules must share a fusion policy")
            if common != first:
                raise InvalidIR("variants may change only block width, grid limit and tiling")
        self.reference.check(self.graph.slice(self.graph.outputs, keep_inputs=True))

    def describe(self) -> dict:
        return {
            "format": "aigpu.rv64.design.v1",
            "source_sha256": fingerprint(self.graph),
            "variants": [v.describe() for v in self.variants],
            "budget": asdict(self.budget),
            "tolerance": asdict(self.tolerance),
            "reference": asdict(self.reference),
        }

    def digest(self) -> str:
        return sha256(encode_json(self.describe()))


def _axis(choices: Iterable | None, default, name: str) -> tuple:
    if choices is None:
        return (default,)
    if type(choices) not in (list, tuple) or not 1 <= len(choices) <= MAX_VARIANTS:
        raise InvalidIR(f"expected a nonempty bounded {name} sequence")
    result = tuple(choices)
    if any(choice in result[:i] for i, choice in enumerate(result)):
        raise InvalidIR(f"repeated {name} choice")
    return result


def sweep(base: Options, *, widths: tuple[int, ...] | None = None,
          grids: tuple[int, ...] | None = None, slots: tuple[int, ...] | None = None,
          orders: tuple[Traversal, ...] | None = None,
          staging: tuple[Staging, ...] | None = None,
          producers: tuple[int, ...] | None = None,
          conv_orders: tuple[ConvOrder, ...] | None = None,
          accumulators: tuple[int, ...] | None = None,
          a_sources: tuple[Source, ...] | None = None,
          b_layouts: tuple[Source, ...] | None = None,
          key_tiles: tuple[int, ...] | None = None,
          value_registers: tuple[int, ...] | None = None,
          head_counts: tuple[int, ...] | None = None,
          hidden_tiles: tuple[int, ...] | None = None,
          expert_columns: tuple[int, ...] | None = None,
          cache_tokens: tuple[bool, ...] | None = None,
          fold_warps: tuple[int, ...] | None = None,
          chunks: tuple[int, ...] | None = None,
          wide: tuple[bool, ...] | None = None,
          scan_chunks: tuple[int, ...] | None = None,
          scan_wide: tuple[bool, ...] | None = None,
          row_warps: tuple[int, ...] | None = None,
          caches: tuple[RowCache, ...] | None = None) -> tuple[Options, ...]:
    """Cartesian grid of explicit choices. Unspecified axes use the supplied base policy."""
    if type(base) is not Options or not any(getattr(base, k) for k in _BACKENDS):
        raise InvalidIR("a tuning sweep requires a cooperative base policy")
    backend = _backend(base)
    matrix = base.conv.warp if base.conv else base.wmma or base.mx or base.sparse
    if conv_orders is not None and base.conv is None:
        raise InvalidIR("convolution order sweep requires a convolution policy")
    if staging is not None and matrix is None:
        raise InvalidIR("a staging sweep requires a WMMA policy")
    group = base.wgmma
    flash = base.flash
    if producers is not None and matrix is None and group is None and flash is None:
        raise InvalidIR("a producer sweep requires WMMA, WGMMA or online attention")
    if flash is None and any(v is not None for v in (key_tiles, value_registers, head_counts)):
        raise InvalidIR("attention dimensions require an online attention policy")
    if group is None and any(v is not None for v in (accumulators, a_sources, b_layouts)):
        raise InvalidIR("accumulator or descriptor sweep requires a WGMMA policy")
    policy = matrix or getattr(base, backend)
    if base.moe is None and any(v is not None for v in (hidden_tiles, expert_columns, cache_tokens)):
        raise InvalidIR("hidden tiles, expert columns and token caching require a routed expert policy")
    if base.fold is None and any(v is not None for v in (fold_warps, chunks, wide)):
        raise InvalidIR("reduction warps, packet widths and accumulator sweeps require a fold policy")
    if base.scan is None and (scan_chunks is not None or scan_wide is not None):
        raise InvalidIR("scan packet and precision sweeps require a scan policy")
    if base.norm:
        if slots is not None or orders is not None:
            raise InvalidIR("normalization uses neither a ring nor matrix traversal")
        axes = (_axis(widths, base.block, "width"), _axis(grids, base.max_blocks, "grid size"),
                _axis(row_warps, base.norm.warps, "warps per row"), _axis(caches, base.norm.cache, "row cache"))
        size = 1
        for axis in axes:
            size *= len(axis)
        if size > MAX_VARIANTS:
            raise InvalidIR(f"tuning grid of size {size} exceeds limit {MAX_VARIANTS}")
        return tuple(replace(base, block=w, max_blocks=b, norm=replace(policy, warps=r, cache=c))
                     for w, b, r, c in product(*axes))
    if row_warps is not None or caches is not None:
        raise InvalidIR("warps per row and row caching require a normalization policy")
    if base.scan:
        if slots is not None or orders is not None:
            raise InvalidIR("prefix scans use neither a ring nor matrix traversal")
        axes = (_axis(widths, base.block, "width"), _axis(grids, base.max_blocks, "grid size"),
                _axis(scan_chunks, policy.chunk, "scan packet"), _axis(scan_wide, policy.wide, "precision"))
        size = 1
        for axis in axes:
            size *= len(axis)
        if size > MAX_VARIANTS:
            raise InvalidIR(f"tuning grid of size {size} exceeds limit {MAX_VARIANTS}")
        return tuple(replace(base, block=w, max_blocks=b, scan=replace(policy, chunk=c, wide=promote))
                     for w, b, c, promote in product(*axes))
    if base.fold:
        if slots is not None or orders is not None:
            raise InvalidIR("reduction uses neither a ring nor matrix traversal")
        axes = (_axis(widths, base.block, "width"), _axis(grids, base.max_blocks, "grid size"),
                _axis(fold_warps, policy.warps, "warps per reduction"),
                _axis(chunks, policy.chunk, "packet width"), _axis(wide, policy.wide, "precision"))
        size = 1
        for axis in axes:
            size *= len(axis)
        if size > MAX_VARIANTS:
            raise InvalidIR(f"tuning grid of size {size} exceeds limit {MAX_VARIANTS}")
        return tuple(replace(base, block=w, max_blocks=b,
                             fold=replace(policy, warps=r, chunk=c, wide=promote))
                     for w, b, r, c, promote in product(*axes))
    if base.moe:
        if slots is not None or orders is not None:
            raise InvalidIR("expert scheduling uses neither a ring nor matrix traversal")
        axes = (_axis(widths, base.block, "width"), _axis(grids, base.max_blocks, "grid size"),
                _axis(hidden_tiles, policy.hidden_tile, "hidden tile"),
                _axis(expert_columns, policy.columns, "output columns"),
                _axis(cache_tokens, policy.cache_tokens, "token caching"))
        size = 1
        for axis in axes:
            size *= len(axis)
        if size > MAX_VARIANTS:
            raise InvalidIR(f"tuning grid of size {size} exceeds limit {MAX_VARIANTS}")
        return tuple(replace(base, block=w, max_blocks=b,
                             moe=replace(policy, hidden_tile=h, columns=c, cache_tokens=t))
                     for w, b, h, c, t in product(*axes))
    choices = (
        _axis(widths, base.block, "width"),
        _axis(grids, base.max_blocks, "grid size"),
        _axis(slots, policy.slots, "pipeline"),
        _axis(orders, policy.traversal, "order"),
        _axis(staging, matrix.staging if matrix else None, "staging"),
        _axis(producers, policy.producers if matrix or group or flash else None, "producer warps"),
        _axis(accumulators, group.accumulators if group else None, "accumulator counts"),
        _axis(a_sources, group.left if group else None, "WGMMA A sources"),
        _axis(b_layouts, group.right if group else None, "WGMMA B layouts"),
        _axis(key_tiles, flash.keys if flash else None, "streamed key tiles"),
        _axis(value_registers, flash.registers if flash else None, "attention value registers"),
        _axis(head_counts, flash.heads if flash else None, "query heads per CTA"),
        _axis(conv_orders, base.conv.order if base.conv else None, "convolution order"),
    )
    size = 1
    for axis in choices:
        size *= len(axis)
    if size > MAX_VARIANTS:
        raise InvalidIR(f"tuning grid of size {size} exceeds limit {MAX_VARIANTS}")
    variants = []
    for variant in product(*choices):
        width, grid, ring, order, mode, copies, count, left, right, keys, values, heads, conv_order = variant
        if matrix is not None:
            candidate = replace(policy, slots=ring, traversal=order, staging=mode, producers=copies)
            if base.conv:
                candidate = replace(base.conv, warp=candidate, order=conv_order)
        elif group is not None:
            candidate = replace(policy, slots=ring, traversal=order, producers=copies,
                                accumulators=count, left=left, right=right)
        elif flash is not None:
            candidate = replace(policy, slots=ring, traversal=order, producers=copies,
                                keys=keys, registers=values, heads=heads)
        else:
            candidate = replace(policy, slots=ring, traversal=order)
        variants.append(replace(base, block=width, max_blocks=grid, **{backend: candidate}))
    return tuple(variants)


@dataclass(frozen=True, slots=True)
class Prediction:
    """Static scheduling information retained for every legal launch."""

    index: int
    plan_sha256: str
    executable_key: str
    local_bytes: int
    arena_bytes: int
    work: int
    score: int
    kernels: int
    products: int

    @classmethod
    def from_plan(cls, index: int, plan: Plan) -> Prediction:
        tiles = [s.tile for s in plan.stages if s.tile is not None]
        matrices = [s.wmma for s in plan.stages if s.wmma is not None]
        scaled = [s.mx for s in plan.stages if s.mx is not None]
        compressed = [s.sparse for s in plan.stages if s.sparse is not None]
        implicit = [s.conv for s in plan.stages if s.conv is not None]
        groups = [s.wgmma for s in plan.stages if s.wgmma is not None]
        online = [s.flash for s in plan.stages if s.flash is not None]
        normalized = [s.norm for s in plan.stages if s.norm is not None]
        experts = [s.moe for s in plan.stages if s.moe is not None]
        reductions = [s.fold for s in plan.stages if s.fold is not None]
        scans = [s.scan for s in plan.stages if s.scan is not None]
        products = sum(map(len, (tiles, matrices, scaled, compressed, implicit, groups,
                                 online, normalized, experts, reductions, scans)))
        if not products:
            raise InvalidIR("launch has no cooperative stages")
        score = sum(t.candidate.cost.score for t in tiles)
        score += sum(m.selection.best.estimate.score for m in matrices)
        score += sum(m.cost.score for m in scaled)
        score += sum(m.cost.estimate for m in compressed)
        score += sum(c.cost.score for c in implicit)
        score += sum(m.cost.score for m in groups)
        score += sum(m.candidate.priority[0] for m in online)
        score += sum(n.cost.estimate for n in normalized)
        score += sum(e.cost.estimate for e in experts)
        score += sum(r.cost.serial_depth for r in reductions)
        score += sum(p.cost.serial_steps*((p.grid.tiles+p.grid.blocks-1)//p.grid.blocks) for p in scans)
        # The front-end and memory passes are invariant across a design. Identical
        # emitted code and launch arrays need only be measured once.
        key = {
            "device": sha256(emit_source(plan)),
            "commands": sha256(plan.descriptor()),
            "scheduled_graph": fingerprint(plan.graph),
            "storage": plan.scheduled.plan.describe(),
        }
        return cls(
            index=index,
            plan_sha256=plan.digest(),
            executable_key=sha256(encode_json(key)),
            local_bytes=max(s.local_bytes for s in plan.stages),
            arena_bytes=plan.scheduled.plan.nbytes,
            work=plan.work,
            score=score,
            kernels=len(plan.stages),
            products=products,
        )


@dataclass(frozen=True, slots=True)
class Discard:
    index: int
    reason: str


@dataclass(frozen=True, slots=True)
class Selection:
    design: Design
    predictions: tuple[Prediction, ...]
    measure: tuple[int, ...]
    rejected: tuple[Discard, ...]

    @property
    def invocations(self) -> int:
        return len(self.measure) * self.design.budget.repetitions

    def describe(self) -> dict:
        return {
            "design": self.design.describe(),
            "design_sha256": self.design.digest(),
            "predictions": [asdict(p) for p in self.predictions],
            "measure": self.measure,
            "invocations": self.invocations,
            "rejected": [asdict(r) for r in self.rejected],
        }


def _preference(p: Prediction):
    return p.score, p.local_bytes, p.index


def select(design: Design) -> Selection:
    """Prune illegal, equivalent and over-budget choices with inspectable reasons."""
    if type(design) is not Design:
        raise InvalidIR("select expects a tuning design")
    legal = []
    rejected = []
    for index, options in enumerate(design.variants):
        try:
            plan = lower(design.graph, options)
        except CapacityError as exc:
            rejected.append(Discard(index, f"capacity: {exc}"))
            continue
        legal.append(Prediction.from_plan(index, plan))
    budget = design.budget
    indices = []
    work = arena = 0
    keys = {}
    for candidate in sorted(legal, key=_preference):
        key = candidate.executable_key
        simulated = budget.repetitions * candidate.work
        stored = 2 * budget.repetitions * candidate.arena_bytes
        if key in keys:
            why = f"identical code and commands to variant {keys[key]}"
        elif len(indices) == budget.compile_count:
            why = "compile limit"
        elif work + simulated > budget.work:
            why = "aggregate work limit"
        elif arena + stored > budget.arena_bytes:
            why = "aggregate arena limit"
        else:
            work += simulated
            arena += stored
            keys[key] = candidate.index
            indices.append(candidate.index)
            continue
        rejected.append(Discard(candidate.index, why))
    return Selection(design, tuple(legal), tuple(indices), tuple(sorted(rejected, key=lambda r: r.index)))
