# SPDX-License-Identifier: Apache-2.0
"""Static RV64 tile launch planning and simulator resource admission."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from enum import Enum
import hashlib
import math
import struct

from .. import scalar as pointwise
from .. import conv as spatial
from .. import flash as online
from .. import fold as folds
from .. import scan as scans
from .. import moe as experts
from .. import norm as rows
from .. import sparse as structured
from ..ir import Graph, InvalidIR, Node, TensorType, fingerprint
from ..ir.codec import encode_json
from ..ir.types import integer
from ..mx import Problem as ScaledProduct, Program as ScaledProgram, lower as lower_mx
from ..passes import CapacityError, Optimization, Optimized, Scheduled, StoragePolicy, optimize, schedule
from ..reference import element_work
from ..simt import Program as MatrixProgram, WarpPolicy, lower as lower_matrix
from ..tile.contraction import Contraction
from ..tile.ir import Program as TileProgram, lower as lower_tiles
from ..tile.pipeline import schedule as schedule_pipeline
from ..tile.planner import TilePolicy
from ..wgmma import Policy as GroupPolicy, Program as GroupProgram, lower as lower_group
from .dxa import Issue, schedule_issues


TARGET = "simx-rv64"
PROFILE = "aigpu-b2-tile"
MAGIC = 0x32434341
VERSION = 1
MAX_ARENA = 256 << 20
MAX_COMPLETIONS = 1 << 20
MAX_STAGES = 256
MAX_OPERANDS = 64
MAX_GRID = 1024
MAX_WORK = (1 << 63) - 1
LANES = 8
WARPS = 8
CORES = 4
ISSUE_WIDTH = 2
LOCAL_BYTES = 16 << 10
CP_RING_ENTRIES = (64 << 10) // 64


class Mode(str, Enum):
    """Submit one command list, or fence and query the counters after each launch."""

    GROUPED = "grouped"
    SERIAL = "serial"


@dataclass(frozen=True, slots=True)
class Options:
    optimization: Optimization = Optimization()
    storage: StoragePolicy = StoragePolicy(max_bytes=MAX_ARENA)
    mode: Mode = Mode.GROUPED
    block: int = 16
    max_blocks: int = 32
    max_work: int = 100_000_000
    schedules: tuple[str, ...] = ("source", "depth_first", "greedy")
    tiling: TilePolicy | None = None
    wmma: WarpPolicy | None = None
    mx: WarpPolicy | None = None
    wgmma: GroupPolicy | None = None
    flash: online.Policy | None = None
    norm: rows.Policy | None = None
    moe: experts.Policy | None = None
    sparse: WarpPolicy | None = None
    conv: spatial.Policy | None = None
    maps: pointwise.Policy | None = None
    fold: folds.Policy | None = None
    scan: scans.Policy | None = None

    def __post_init__(self):
        if type(self.optimization) is not Optimization or type(self.storage) is not StoragePolicy:
            raise InvalidIR("expected optimization and storage options")
        if self.storage.max_bytes > MAX_ARENA:
            raise InvalidIR(f"{TARGET} supports at most {MAX_ARENA} arena bytes")
        try:
            object.__setattr__(self, "mode", Mode(self.mode))
        except (ValueError, TypeError) as exc:
            raise InvalidIR("select grouped or serial launch mode") from exc
        integer(self.block, "CTA width", LANES, LANES * WARPS)
        if self.block % LANES:
            raise InvalidIR("CTA width must be a whole number of warps")
        integer(self.max_blocks, "grid limit", 1, MAX_GRID)
        integer(self.max_work, "scalar work budget", 1, MAX_WORK)
        if self.tiling is not None:
            if type(self.tiling) is not TilePolicy:
                raise InvalidIR("expected a checked cooperative tile policy")
            if self.tiling.shape is not None and self.tiling.shape.threads != self.block:
                raise InvalidIR("cooperative tile shape does not match CTA width")
        if self.wmma is not None:
            if type(self.wmma) is not WarpPolicy:
                raise InvalidIR("expected a checked warp matrix policy")
            if self.tiling is not None:
                raise InvalidIR("select either cooperative scalar tiling or WMMA")
            self.wmma.rectangles(self.block)
        if self.mx is not None:
            if type(self.mx) is not WarpPolicy:
                raise InvalidIR("expected a checked MX warp policy")
            self.mx.rectangles(self.block)
        if self.wgmma is not None:
            if type(self.wgmma) is not GroupPolicy:
                raise InvalidIR("expected a checked WGMMA policy")
            if self.tiling is not None or self.wmma is not None:
                raise InvalidIR("WGMMA cannot share dense products with another backend")
            self.wgmma.consumers(self.block)
        if self.flash is not None:
            if type(self.flash) is not online.Policy:
                raise InvalidIR("expected a checked online attention policy")
            self.flash.consumers(self.block)
        if self.norm is not None:
            if type(self.norm) is not rows.Policy:
                raise InvalidIR("expected a checked row normalization policy")
            self.norm.teams(self.block)
        if self.moe is not None and type(self.moe) is not experts.Policy:
            raise InvalidIR("expected a checked expert policy")
        if self.sparse is not None:
            if type(self.sparse) is not WarpPolicy:
                raise InvalidIR("expected a checked sparse warp policy")
            self.sparse.rectangles(self.block)
        if self.conv is not None:
            if type(self.conv) is not spatial.Policy:
                raise InvalidIR("expected an implicit convolution policy")
            self.conv.warp.rectangles(self.block)
        if self.maps is not None and type(self.maps) is not pointwise.Policy:
            raise InvalidIR("expected a checked scalar map policy")
        if self.fold is not None:
            if type(self.fold) is not folds.Policy:
                raise InvalidIR("expected a cooperative reduction policy")
            self.fold.choices(self.block)
        if self.scan is not None and type(self.scan) is not scans.Policy:
            raise InvalidIR("expected a cooperative prefix policy")
        if (type(self.schedules) is not tuple or not self.schedules
                or any(type(s) is not str or s not in ("source", "greedy", "depth_first")
                       for s in self.schedules)
                or len(set(self.schedules)) != len(self.schedules)):
            raise InvalidIR("expected nonempty distinct schedule choices")

    @classmethod
    def parse(cls, record: dict) -> Options:
        def checked(kind, data):
            if type(data) is not dict or set(data) != {f.name for f in fields(kind)}:
                raise InvalidIR(f"invalid {kind.__name__} record")
            return data

        if type(record) is dict:
            record = {"tiling": None, "wmma": None, "mx": None, "wgmma": None,
                      "flash": None, "norm": None, "moe": None, "sparse": None, "conv": None,
                      "maps": None, "fold": None, "scan": None, **record}
        data = dict(checked(cls, record))
        if type(data["schedules"]) is not list:
            raise InvalidIR("expected a schedule array")
        data["schedules"] = tuple(data["schedules"])
        for key, kind in (("optimization", Optimization), ("storage", StoragePolicy)):
            data[key] = kind(**checked(kind, data[key]))
        if data["tiling"] is not None:
            data["tiling"] = TilePolicy.parse(data["tiling"])
        if data["wmma"] is not None:
            data["wmma"] = WarpPolicy.parse(data["wmma"])
        if data["mx"] is not None:
            data["mx"] = WarpPolicy.parse(data["mx"])
        if data["wgmma"] is not None:
            data["wgmma"] = GroupPolicy.parse(data["wgmma"])
        if data["flash"] is not None:
            data["flash"] = online.Policy.parse(data["flash"])
        if data["norm"] is not None:
            data["norm"] = rows.Policy.parse(data["norm"])
        if data["moe"] is not None:
            data["moe"] = experts.Policy.parse(data["moe"])
        if data["sparse"] is not None:
            data["sparse"] = WarpPolicy.parse(data["sparse"])
        if data["conv"] is not None:
            data["conv"] = spatial.Policy.parse(data["conv"])
        if data["maps"] is not None:
            data["maps"] = pointwise.Policy.parse(data["maps"])
        if data["fold"] is not None:
            data["fold"] = folds.Policy.parse(data["fold"])
        if data["scan"] is not None:
            data["scan"] = scans.Policy.parse(data["scan"])
        return cls(**data)

    def describe(self) -> dict:
        record = asdict(self)
        if self.tiling is None:
            del record["tiling"]
        if self.wmma is None:
            del record["wmma"]
        if self.mx is None:
            del record["mx"]
        if self.wgmma is None:
            del record["wgmma"]
        if self.flash is None:
            del record["flash"]
        if self.norm is None:
            del record["norm"]
        if self.moe is None:
            del record["moe"]
        if self.sparse is None:
            del record["sparse"]
        if self.conv is None:
            del record["conv"]
        if self.maps is None:
            del record["maps"]
        if self.fold is None:
            del record["fold"]
        if self.scan is None:
            del record["scan"]
        return record


def _tasks(node: Node, inputs: tuple[TensorType, ...]) -> tuple[int, int]:
    """Count independent serial fragments and estimate work of the emitted loops."""
    size = node.type.numel
    kind = node.kind
    opts = node.options
    if kind in ("layer_norm", "rms_norm"):
        groups = math.prod(node.type.shape[:opts["axis"]])
        return groups, size * (9 if kind == "layer_norm" else 7)
    if kind in ("softmax", "log_softmax", "cumsum", "segmented_sum", "topk_indices"):
        width = node.type.shape[opts["axis"]]
        if kind == "topk_indices":
            return size // width, size * inputs[0].shape[opts["axis"]] * 3
        if kind in ("cumsum", "segmented_sum"):
            return size // width, element_work(node, inputs)
        return size // width, size * 8
    if kind == "attention":
        # The scalar baseline streams the dot products three times, requiring
        # no score matrix and no per-head register array.
        return size, size * inputs[1].shape[2] * (6 * inputs[0].shape[3] + 14)
    if kind == "scatter_add":
        return size, size * (inputs[1].shape[opts["axis"]] + 1)
    if kind in ("concat", "stack"):
        return size, size * len(inputs)
    if kind in ("variance", "logsumexp"):
        return size, inputs[0].numel * 5
    return size, element_work(node, inputs)


@dataclass(frozen=True, slots=True)
class Stage:
    ordinal: int
    operation: Node
    block: int
    grid: int
    items: int
    work: int
    first_completion: int
    local_bytes: int = 0
    tile: TileProgram | None = None
    wmma: MatrixProgram | None = None
    dxa: Issue | None = None
    mx: ScaledProgram | None = None
    wgmma: GroupProgram | None = None
    flash: online.Program | None = None
    norm: rows.Program | None = None
    moe: experts.Program | None = None
    sparse: structured.Program | None = None
    conv: spatial.Program | None = None
    maps: pointwise.Program | None = None
    fold: folds.Program | None = None
    scan: scans.Program | None = None

    def __post_init__(self):
        integer(self.ordinal, "kernel ordinal", 1, MAX_STAGES)
        if type(self.operation) is not Node:
            raise InvalidIR("expected a kernel operation")
        integer(self.grid, "blocks", 1, MAX_GRID)
        integer(self.block, "threads", LANES, LANES * WARPS)
        if self.block % LANES != 0:
            raise InvalidIR("launching a partial warp is not supported")
        integer(self.items, "logical items", 1, MAX_ARENA)
        integer(self.work, "kernel element work", 1, MAX_WORK)
        integer(self.first_completion, "receipt offset", 0, MAX_COMPLETIONS - self.threads)
        integer(self.local_bytes, "local memory", 0, LOCAL_BYTES)
        programs = (self.dxa, self.tile, self.wmma, self.mx, self.wgmma, self.flash,
                    self.norm, self.moe, self.sparse, self.conv, self.maps, self.fold, self.scan)
        if sum(p is not None for p in programs) > 1:
            raise InvalidIR("stage carries multiple specialized programs")
        if self.dxa is not None or self.operation.kind == "block_load":
            if type(self.dxa) is not Issue or self.dxa.operation != self.operation:
                raise InvalidIR("expected a single DXA load program")
            if (self.items != self.block * self.dxa.programs or self.grid > self.dxa.programs
                    or self.local_bytes != self.dxa.local_bytes or self.work != self.dxa.estimated_work):
                raise InvalidIR("DXA load differs from its launch descriptor")
        elif self.maps is not None or self.operation.kind == "scalar_map":
            if type(self.maps) is not pointwise.Program:
                raise InvalidIR("expected a scalar register program")
            if (self.maps.operation != self.operation or self.block != self.maps.block
                    or self.items != self.maps.items or self.grid > (self.items+self.block-1)//self.block
                    or self.local_bytes != self.maps.local_bytes or self.work != self.maps.work):
                raise InvalidIR("scalar register program differs from its launch descriptor")
        elif self.fold is not None:
            if type(self.fold) is not folds.Program:
                raise InvalidIR("expected a cooperative reduction program")
            grid = self.fold.grid
            if (self.operation != grid.problem.operation or self.grid != grid.blocks
                    or self.block != grid.block_size or self.items != grid.items
                    or self.local_bytes != self.fold.exchange.local_bytes or self.work != self.fold.cost.work):
                raise InvalidIR("cooperative reduction differs from its launch descriptor")
        elif self.scan is not None:
            if type(self.scan) is not scans.Program:
                raise InvalidIR("expected a cooperative prefix program")
            grid = self.scan.grid
            if (self.operation != grid.problem.operation or self.grid != grid.blocks
                    or self.block != grid.block_size or self.items != grid.items
                    or self.local_bytes or self.work != self.scan.cost.work):
                raise InvalidIR("cooperative scan differs from its launch descriptor")
        elif self.sparse is not None or self.operation.kind == "dot_sparse":
            if type(self.sparse) is not structured.Program:
                raise InvalidIR("expected a sparse matrix program")
            grid = self.sparse.grid
            if (self.operation != grid.product.operation or self.grid != grid.blocks
                    or self.block != grid.block_size or self.items != grid.items
                    or self.local_bytes != self.sparse.storage.local_bytes or self.work != self.sparse.cost.work):
                raise InvalidIR("sparse matrix program differs from its launch descriptor")
        elif self.conv is not None:
            if type(self.conv) is not spatial.Program:
                raise InvalidIR("expected an implicit convolution program")
            grid = self.conv.grid
            if (self.operation != self.conv.problem.operation or self.grid != grid.blocks
                    or self.block != grid.block_size or self.items != grid.items
                    or self.local_bytes != self.conv.cost.local_bytes or self.work != self.conv.cost.work):
                raise InvalidIR("convolution program differs from its launch descriptor")
        elif self.moe is not None or self.operation.kind == "expert_mlp":
            if type(self.moe) is not experts.Program:
                raise InvalidIR("expected a routed expert program")
            grid = self.moe.grid
            if (self.operation != grid.problem.operation or self.grid > grid.tiles
                    or self.block != grid.block or self.items != grid.items
                    or self.local_bytes != self.moe.local_bytes or self.work != self.moe.cost.work):
                raise InvalidIR("expert program differs from its launch descriptor")
        elif self.norm is not None or self.operation.kind == "normalize_apply":
            if type(self.norm) is not rows.Program:
                raise InvalidIR("expected a row normalization program")
            grid = self.norm.grid
            if (self.operation != grid.problem.operation or self.grid != grid.blocks
                    or self.block != grid.block or self.items != grid.items
                    or self.local_bytes != self.norm.storage.local_bytes or self.work != self.norm.cost.work):
                raise InvalidIR("normalization program differs from its launch descriptor")
        elif self.flash is not None:
            if type(self.flash) is not online.Program:
                raise InvalidIR("expected a single online attention program")
            grid = self.flash.grid
            if (self.operation != self.flash.problem.operation or self.grid != grid.blocks
                    or self.block != grid.block_size or self.items != grid.items
                    or self.local_bytes != self.flash.storage.local_bytes or self.work != self.flash.cost.work):
                raise InvalidIR("online attention program differs from its launch descriptor")
        elif self.mx is not None or self.wgmma is not None:
            if self.mx is not None:
                matrix, expected, name = self.mx, ScaledProgram, "MX"
            else:
                matrix, expected, name = self.wgmma, GroupProgram, "WGMMA"
            if type(matrix) is not expected:
                raise InvalidIR(f"expected a single {name} matrix program")
            grid = matrix.grid
            if (self.operation != grid.product.operation or self.grid != grid.blocks
                    or self.block != grid.block_size or self.items != grid.items
                    or self.local_bytes != matrix.storage.local_bytes or self.work != matrix.cost.work):
                raise InvalidIR(f"{name} matrix program differs from its launch descriptor")
        elif self.wmma is not None:
            if type(self.wmma) is not MatrixProgram:
                raise InvalidIR("expected a single WMMA program")
            grid = self.wmma.grid
            cost = self.wmma.selection.best.geometry.estimated_work
            if (self.operation != grid.product.operation or self.grid != grid.blocks
                    or self.block != grid.block_size or self.items != grid.items
                    or self.local_bytes != self.wmma.allocation.local_bytes or self.work != cost):
                raise InvalidIR("WMMA matrix program differs from its launch descriptor")
        elif self.tile is not None:
            if type(self.tile) is not TileProgram or self.tile.product.operation != self.operation:
                raise InvalidIR("tiled kernel differs from the scheduled operation")
            candidate = self.tile.candidate
            geometry = candidate.geometry
            if (self.items != candidate.grid.thread_items or self.block != self.tile.shape.threads
                    or self.grid != geometry.grid_size or self.work != geometry.estimated_work
                    or self.local_bytes != candidate.shared.bytes):
                raise InvalidIR("cooperative tile differs from the launch descriptor")
        elif self.local_bytes:
            raise InvalidIR("scalar stage requested local memory")

    @property
    def symbol(self) -> str:
        return f"aigpu_stage_{self.ordinal}"

    @property
    def threads(self) -> int:
        return self.block * self.grid

    @property
    def warp_program(self):
        """Physical dense-WMMA pipeline, including implicit spatial operands."""
        return self.conv.warp if self.conv else self.wmma

    def thread_work(self, thread: int) -> int:
        integer(thread, "logical thread", 0, self.threads - 1)
        return 1 + (self.items - thread - 1) // self.threads

    def launch_record(self) -> bytes:
        return struct.pack("<5I", self.ordinal, self.grid, self.block, self.items, self.local_bytes)

    def describe(self) -> dict:
        record = {
            "symbol": self.symbol,
            "ordinal": self.ordinal,
            "node": self.operation.name,
            "op": self.operation.kind,
            "grid": self.grid,
            "block": self.block,
            "local_bytes": self.local_bytes,
            "items": self.items,
            "estimated_work": self.work,
            "completion_offset": self.first_completion,
        }
        if self.tile is not None:
            record["tile_ir"] = self.tile.describe()
            record["pipeline"] = schedule_pipeline(self.tile).describe()
        if self.wmma is not None:
            record["simt_ir"] = self.wmma.describe()
        if self.mx is not None:
            record["mx_ir"] = self.mx.describe()
        if self.wgmma is not None:
            record["wgmma_ir"] = self.wgmma.describe()
        if self.flash is not None:
            record["flash_ir"] = self.flash.describe()
        if self.norm is not None:
            record["norm_ir"] = self.norm.describe()
        if self.moe is not None:
            record["expert_ir"] = self.moe.describe()
        if self.sparse is not None:
            record["sparse_ir"] = self.sparse.describe()
        if self.conv is not None:
            record["conv_ir"] = self.conv.describe()
        if self.maps is not None:
            record["map_ir"] = self.maps.describe()
        if self.fold is not None:
            record["fold_ir"] = self.fold.describe()
        if self.scan is not None:
            record["scan_ir"] = self.scan.describe()
        if self.dxa is not None:
            record["dxa"] = self.dxa.describe()
        return record


def _launches(scheduled: Scheduled, options: Options) -> tuple[Stage, ...]:
    plan = scheduled.plan
    graph = plan.graph
    cursor = work = 0
    stages = []
    issues = schedule_issues(plan)
    for node in graph.nodes:
        slot = plan.storage[node.name]
        if not slot.lifetime.owns_storage:
            continue
        if len(stages) == MAX_STAGES:
            raise CapacityError(f"{node.name}: exceeds the {MAX_STAGES}-kernel module limit")
        if len(node.inputs) > MAX_OPERANDS:
            raise CapacityError(f"{node.name}: exceeds the {MAX_OPERANDS}-operand kernel limit")
        args = tuple(graph.types[source] for source in node.inputs)
        tile = None
        wmma = None
        wgmma = None
        flash = None
        norm = None
        moe = None
        sparse = None
        conv = None
        maps = None
        fold = None
        scan = None
        mx = None
        local = 0
        dxa = issues.get(node.name)
        if dxa is not None:
            items, cost = options.block * dxa.programs, dxa.estimated_work
            grid, local = min(options.max_blocks, dxa.programs), dxa.local_bytes
        elif node.kind == "scalar_map":
            maps = pointwise.Program(node, args, options.block, options.maps or pointwise.Policy())
            items, cost = maps.items, maps.work
            local = maps.local_bytes
            grid = min(options.max_blocks, (items + options.block - 1) // options.block)
        elif options.fold is not None and node.kind in folds.SUPPORTED and options.fold.applies(node, args[0]):
            problem = folds.Problem(node, args[0])
            fold = folds.Program(problem, options.block, options.fold, max_blocks=options.max_blocks,
                                 max_work=options.max_work-work)
            items, cost = fold.grid.items, fold.cost.work
            grid, local = fold.grid.blocks, fold.exchange.local_bytes
        elif options.scan is not None and options.scan.applies(node):
            scan = scans.Program(scans.Problem(node, args), options.block, options.scan,
                                 max_blocks=options.max_blocks, max_work=options.max_work-work)
            items, cost, grid = scan.grid.items, scan.cost.work, scan.grid.blocks
        elif node.kind == "dot_sparse":
            problem = structured.Problem(node, args)
            sparse = structured.lower(problem, options.block, options.sparse or WarpPolicy(),
                                      max_blocks=options.max_blocks, max_work=options.max_work-work)
            items, cost = sparse.grid.items, sparse.cost.work
            grid, local = sparse.grid.blocks, sparse.storage.local_bytes
        elif options.conv is not None and node.kind in ("conv2d", "conv2d_dx", "conv2d_dw"):
            problem = spatial.Problem(node, args)
            conv = spatial.lower(problem, options.block, options.conv, max_blocks=options.max_blocks,
                                 max_work=options.max_work-work)
            items, cost = conv.grid.items, conv.cost.work
            grid, local = conv.grid.blocks, conv.cost.local_bytes
        elif node.kind == "expert_mlp":
            problem = experts.Problem(node, args)
            moe = experts.lower(problem, options.block, options.moe or experts.Policy())
            items, cost = moe.items, moe.cost.work
            grid, local = min(options.max_blocks, moe.grid.tiles), moe.local_bytes
            if items > MAX_ARENA:
                raise CapacityError(f"{node.name}: expert layer exceeds the logical item limit")
        elif node.kind == "normalize_apply":
            problem = rows.Problem(node, args)
            norm = rows.lower(problem, options.block, options.norm, max_blocks=options.max_blocks,
                              max_work=options.max_work-work)
            items, cost = norm.grid.items, norm.cost.work
            grid, local = norm.grid.blocks, norm.storage.local_bytes
            if items > MAX_ARENA:
                raise CapacityError(f"{node.name}: normalization exceeds the logical item limit")
        elif options.flash is not None and node.kind == "attention":
            problem = online.Problem(node, args)
            flash = online.lower(problem, options.block, options.flash, max_blocks=options.max_blocks,
                                 max_work=options.max_work - work)
            items, cost = flash.grid.items, flash.cost.work
            grid, local = flash.grid.blocks, flash.storage.local_bytes
        elif options.mx is not None and node.kind == "dot_scaled":
            product = ScaledProduct(node, args)
            mx = lower_mx(product, options.block, options.mx, max_blocks=options.max_blocks,
                          max_work=options.max_work - work)
            items, cost = mx.grid.items, mx.cost.work
            grid, local = mx.grid.blocks, mx.storage.local_bytes
        elif options.wgmma is not None and node.kind == "matmul":
            product = Contraction(node, args)
            wgmma = lower_group(product, options.block, options.wgmma,
                                max_blocks=options.max_blocks, max_work=options.max_work - work)
            items, cost = wgmma.grid.items, wgmma.cost.work
            grid, local = wgmma.grid.blocks, wgmma.storage.local_bytes
        elif options.wmma is not None and node.kind == "matmul":
            product = Contraction(node, args)
            wmma = lower_matrix(product, options.block, options.wmma,
                                max_blocks=options.max_blocks, max_work=options.max_work - work)
            items, cost = wmma.grid.items, wmma.selection.best.geometry.estimated_work
            grid, local = wmma.grid.blocks, wmma.allocation.local_bytes
        elif options.tiling is not None and node.kind == "matmul":
            product = Contraction(node, args)
            tile = lower_tiles(product, options.block, options.tiling,
                               max_blocks=options.max_blocks, max_work=options.max_work - work)
            geometry = tile.candidate.geometry
            items, cost = tile.candidate.grid.thread_items, geometry.estimated_work
            grid, local = geometry.grid_size, geometry.local_bytes
        else:
            items, cost = _tasks(node, args)
            grid = min(options.max_blocks, (items + options.block - 1) // options.block)
        work += cost
        if work > options.max_work:
            raise CapacityError(f"{node.name}: estimated scalar work {work} exceeds budget")
        if cursor + grid * options.block > MAX_COMPLETIONS:
            raise CapacityError(f"{node.name}: launch receipts exceed the module limit")
        stages.append(Stage(len(stages) + 1, node, options.block, grid, items, cost,
                            cursor, local, tile, wmma, dxa, mx, wgmma, flash, norm, moe, sparse, conv, maps,
                            fold, scan))
        cursor += stages[-1].threads
    if not stages:
        raise InvalidIR(f"{TARGET} requires at least one materialized kernel after optimization")
    if options.tiling and not any(stage.tile for stage in stages):
        raise InvalidIR("cooperative tiling requires a live matrix product")
    if options.wmma and not any(stage.wmma for stage in stages):
        raise InvalidIR("WMMA requires a live matrix product")
    if options.wgmma and not any(stage.wgmma for stage in stages):
        raise InvalidIR("WGMMA requires a live matrix product")
    if options.mx and not any(stage.mx for stage in stages):
        raise InvalidIR("MX WMMA requires a live scaled product")
    if options.flash and not any(stage.flash for stage in stages):
        raise InvalidIR("online attention requires a live attention operation or fusible score chain")
    if options.norm and not any(stage.norm for stage in stages):
        raise InvalidIR("row normalization requires a live layer or RMS normalization")
    if options.moe and not any(stage.moe for stage in stages):
        raise InvalidIR("routed expert policy requires a live expert layer or fusible expert chain")
    if options.sparse and not any(stage.sparse for stage in stages):
        raise InvalidIR("sparse WMMA requires a live structured product")
    if options.conv and not any(stage.conv for stage in stages):
        raise InvalidIR("implicit convolution requires a live convolution or adjoint")
    if options.maps and not any(stage.maps for stage in stages):
        raise InvalidIR("scalar map policy requires a live map or fusible FP32 region")
    if options.fold and not any(stage.fold for stage in stages):
        raise InvalidIR("cooperative reduction requires a live eligible reduction")
    if options.fold and options.fold.wide and not any(stage.fold and stage.fold.wide for stage in stages):
        raise InvalidIR("FP64 fold precision requires an eligible floating sum, mean or variance")
    if options.scan and not any(stage.scan for stage in stages):
        raise InvalidIR("cooperative scan requires a live eligible prefix sum")
    if options.scan and options.scan.wide and not any(s.scan and s.scan.precision == "fp64" for s in stages):
        raise InvalidIR("FP64 scan precision requires a floating prefix sum")
    return tuple(stages)


@dataclass(frozen=True, slots=True)
class Plan:
    source: Graph
    options: Options
    optimized: Optimized
    scheduled: Scheduled
    stages: tuple[Stage, ...]

    def __post_init__(self):
        # The emulation CP executes one CMD_LAUNCH_QMD per launch. Its
        # runtime commits the tail once per batch, after writing every
        # DCR command and up to one automatic cache flush per launch.
        for batch in self.batches:
            entries = 2 * len(batch) + sum(len(s.dxa.words) for s in batch if s.dxa)
            if entries > CP_RING_ENTRIES:
                raise CapacityError(f"grouped batch needs up to {entries} CP ring entries, "
                                    f"limit is {CP_RING_ENTRIES}, use serial mode")

    @property
    def graph(self) -> Graph:
        return self.scheduled.plan.graph

    @property
    def completions(self) -> int:
        return sum(stage.threads for stage in self.stages)

    @property
    def work(self) -> int:
        return sum(stage.work for stage in self.stages)

    @property
    def batches(self) -> tuple[tuple[Stage, ...], ...]:
        if self.options.mode is Mode.SERIAL:
            return tuple((stage,) for stage in self.stages)
        return (self.stages,)

    def descriptor(self) -> bytes:
        mode = int(self.options.mode is Mode.SERIAL)
        issues = [stage.dxa.record(stage.ordinal) for stage in self.stages if stage.dxa is not None]
        extension = b""
        if issues:
            mode |= 2
            extension = struct.pack("<I", len(issues)) + b"".join(issues)
        header = struct.pack("<6I", MAGIC, VERSION, self.scheduled.plan.nbytes, self.completions,
                             len(self.stages), mode)
        return header + b"".join(stage.launch_record() for stage in self.stages) + extension

    def describe(self) -> dict:
        backend = "shared-matmul" if self.options.tiling else "wmma" if self.options.wmma else "scalar"
        if self.options.wgmma:
            backend = "wgmma"
        if self.options.mx:
            backend = "mx" if backend == "scalar" else backend + "+mx"
        if self.options.flash:
            backend = "flash" if backend == "scalar" else backend + "+flash"
        if any(stage.norm for stage in self.stages):
            backend = "norm" if backend == "scalar" else backend + "+norm"
        if any(stage.moe for stage in self.stages):
            backend = "moe" if backend == "scalar" else backend + "+moe"
        if any(stage.sparse for stage in self.stages):
            backend = "sparse" if backend == "scalar" else backend + "+sparse"
        if self.options.conv:
            backend = "conv" if backend == "scalar" else backend + "+conv"
        if any(stage.maps for stage in self.stages):
            backend = "map" if backend == "scalar" else backend + "+map"
        if any(stage.fold for stage in self.stages):
            backend = "fold" if backend == "scalar" else backend + "+fold"
        if any(stage.scan for stage in self.stages):
            backend = "scan" if backend == "scalar" else backend + "+scan"
        return {
            "target": TARGET,
            "profile": PROFILE,
            "backend": backend,
            "version": VERSION,
            "options": self.options.describe(),
            "source_sha256": fingerprint(self.source),
            "scheduled_sha256": fingerprint(self.graph),
            "launch_sha256": hashlib.sha256(self.descriptor()).hexdigest(),
            "changes": [asdict(change) for change in self.optimized.changes],
            "selected": self.scheduled.strategy,
            "candidates": [asdict(t) for t in self.scheduled.trials],
            "arena": self.scheduled.plan.describe(),
            "estimated_work": self.work,
            "completions": self.completions,
            "stages": [stage.describe() for stage in self.stages],
        }

    def digest(self) -> str:
        return hashlib.sha256(encode_json(self.describe())).hexdigest()


def lower(source: Graph, options: Options = Options()) -> Plan:
    if type(source) is not Graph or type(options) is not Options:
        raise InvalidIR("lower expects a checked TensorIR graph and RV64 options")
    optimized = optimize(source, options.optimization)
    if options.flash and options.flash.fusion:
        optimized = online.optimize(optimized)
    if options.norm:
        optimized = rows.optimize(optimized, options.norm, options.storage.alignment)
    if options.moe:
        optimized = experts.optimize(optimized, options.moe)
    if options.maps:
        optimized = pointwise.optimize(optimized, options.maps)
    scheduled = schedule(optimized.graph, options.storage, strategies=options.schedules)
    return Plan(source, options, optimized, scheduled, _launches(scheduled, options))
