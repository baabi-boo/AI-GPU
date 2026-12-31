# SPDX-License-Identifier: Apache-2.0
"""Inspect, trace, replay and numerically calibrate cooperative reductions."""

from __future__ import annotations

from pathlib import Path

from .. import fold
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments
from ..ir import InvalidIR
from ..ir.codec import encode_json
from ..passes import CapacityError
from ..reference import Limits
from ..simt.replay import ReplayLimits
from ..tile.trace import Range
from .flash_cli import add_limits as add_online, limits as attention_limits
from .flash_verify import replay_scheduled
from .fold_assess import assess_folds
from .mx_cli import add_limits as add_matrix
from .plan import lower
from .tile_cli import _cache, _memory_options


def add_policy(parser):
    group = parser.add_argument_group("cooperative row reductions")
    group.add_argument("--fold", action="store_true", help="reduce eligible rows with lane butterflies")
    group.add_argument("--fold-warps", action=_Once, type=int, help="whole warps per row")
    group.add_argument("--fold-chunk", action=_Once, type=int, help="adjacent input positions per packet")
    group.add_argument("--fold-wide", action="store_true", help="FP64 for floating sum, mean and variance")
    group.add_argument("--fold-min-width", action=_Once, type=int, help="exclude shorter reductions")
    group.add_argument("--fold-local-bytes", action=_Once, type=int, help="CTA exchange byte limit")


def policy(args):
    options = {"warps": args.fold_warps, "chunk": args.fold_chunk, "min_width": args.fold_min_width,
               "local_bytes": args.fold_local_bytes}
    fields = {key: item for key, item in options.items() if item is not None}
    if not args.fold:
        if args.fold_wide or fields:
            raise InvalidIR("reduction schedule switches require --fold")
        return None
    return fold.Policy(wide=args.fold_wide, **fields)


def _listing(stage):
    prog = stage.fold
    p, g = prog.problem, prog.grid
    name = stage.operation.name
    yield f"fold @{name}({p.operation.inputs[0]}) op={p.kind} precision={prog.precision}"
    yield f"  block={g.block_size} tiles={g.tiles} blocks={g.blocks} teams={g.teams} warps={g.warps}"
    yield f"  axes={p.axes} rows={p.rows} width={p.width} passes={p.passes} columns={p.columns}"
    yield f"  lane.packet count={g.chunk} stride={g.stride} waves={g.waves}"
    if p.kind in fold.SELECTION:
        order = "descending" if p.largest else "ascending"
        tie = "first" if p.stable_first else "last"
        yield f"  compare order={order} ties={tie} nan={'fault' if p.kind == 'topk_indices' else 'first'}"
    yield "  warp.xor 4 2 1"
    if prog.exchange.slots:
        yield f"  lmem.publish slots={prog.exchange.slots} bytes={prog.exchange.local_bytes}"
        yield "  sync"
        yield "  lmem.read lane%" + str(g.warps)
        yield "  team.xor " + " ".join(map(str, g.distances))
        yield "  sync"
    if p.kind == "variance":
        yield f"  center divisor={p.width} normalize divisor={p.width-p.adjustment}"
    yield f"  leader.store row stride={g.workers} work={prog.cost.work} replay={prog.replay_work}"


def assembly(plan):
    rows = ["\n".join(_listing(s)) for s in plan.stages if s.fold]
    if not rows:
        raise InvalidIR("no cooperative reductions")
    return "\n\n".join(rows)


def _stage(args, plan):
    stages = {s.operation.name: s for s in plan.stages if s.fold}
    if args.node is None and len(stages) == 1:
        return next(iter(stages.values()))
    if args.node not in stages:
        raise InvalidIR("select a reduction --node from "+", ".join(stages))
    return stages[args.node]


def _data(args, plan):
    if plan.scheduled.plan.nbytes > args.arena_limit:
        raise CapacityError("reduction replay arena exceeds the host limit")
    return _read_arguments(plan.source, args)


def _prefix(args, plan, stage):
    values = _data(args, plan)
    result = replay_scheduled(plan, values, operands=stage)
    return result, result.outputs[stage.operation.inputs[0]]


def _traffic(args, plan, stage):
    p = stage.fold.problem
    slots = plan.scheduled.plan.storage
    bases = fold.Addresses(slots[p.operation.inputs[0]].offset, slots[p.operation.name].offset)
    scope = Range(args.first, args.count, args.request_limit)
    source = None
    if p.kind in fold.EXTREMA:
        if args.inputs is None and args.checkpoint is None:
            raise InvalidIR("min/max require --inputs or --checkpoint to compute winner addresses")
        if args.arena_limit is None:
            args.arena_limit = 256 << 20
        _, source = _prefix(args, plan, stage)
    elif args.inputs is not None or args.checkpoint is not None or args.arena_limit is not None:
        raise InvalidIR("only min/max traces require an operand snapshot")
    options = dict(scope=scope, bases=bases, local=not args.global_only, source=source)
    if args.analysis == "locality":
        record = fold.analyze(stage.fold, model=_cache(args), **options).describe()
        _print({"node": stage.operation.name, **record})
    else:
        for request in fold.requests(stage.fold, **options):
            print(encode_json(request.describe()).decode("ascii").rstrip())


def _numerics(args, plan, stage):
    p = stage.fold.problem
    if not p.floating_sum:
        raise InvalidIR("numerical calibration requires a floating sum, mean or variance")
    if args.analysis == "exact":
        _, source = _prefix(args, plan, stage)
        result = fold.exact_row(p, source, args.row, max_elements=args.element_limit)
        _print({"node": p.operation.name, "sample_sha256": source.digest(), **result.describe()})
        return
    if args.fold_chunk is not None and args.chunks is not None:
        raise InvalidIR("choose --fold-chunk or --chunks")
    if args.fold_wide and args.precision is not None:
        raise InvalidIR("choose --fold-wide or --precision")
    chunks = (args.fold_chunk,) if args.fold_chunk is not None else tuple(args.chunks or fold.Sampling().chunks)
    precision = "fp64" if args.fold_wide else args.precision or "both"
    sampling = fold.Sampling(chunks, precision, args.element_limit, args.study_work)
    targets = fold.Targets(args.ulps, args.signed_zero, not args.allow_infinity)
    prefix, source = _prefix(args, plan, stage)
    remaining = plan.options.max_work-sum(other.work for other in plan.stages if other != stage)
    study = fold.calibrate(stage.fold, (source,), sampling=sampling, targets=targets, max_device_work=remaining)
    _print({"node": p.operation.name, "prefix": prefix.describe(), **study.describe()})


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    if args.analysis == "ir":
        print(assembly(plan))
        return
    if args.analysis in ("simulate", "assess"):
        data = _data(args, plan)
        limits = Limits(args.max_elements, args.replay_work, args.max_attention_scores)
        common = dict(limits=limits, online_limits=attention_limits(args),
                      matrix_limits=ReplayLimits(args.matrix_limit, args.output_limit))
        if args.analysis == "assess":
            targets = fold.Targets(args.ulps, args.signed_zero, not args.allow_infinity)
            result = assess_folds(plan, data, targets=targets, max_elements=args.element_limit,
                                  max_work=args.study_work, **common)
        else:
            result = replay_scheduled(plan, data, **common)
        _print(result.describe())
        return
    stage = _stage(args, plan)
    program = stage.fold
    if args.analysis == "plan":
        _print(program.describe())
    elif args.analysis == "route":
        if args.index is not None:
            if args.row is not None or args.position is not None:
                raise InvalidIR("choose --index or --row and --position")
            row, position = program.problem.locate(tuple(args.index))
        elif args.row is not None and args.position is not None:
            row, position = args.row, args.position
        else:
            raise InvalidIR("provide --index or both --row and --position")
        route = program.grid.route(row, position)
        _print({"reader": route.describe(), "writer": program.grid.writer(row).describe()})
    elif args.analysis == "task":
        _print(program.grid.task(args.item).describe())
    elif args.analysis == "capture":
        watch = fold.Watch(args.row, args.iteration)
        watch.check(program.problem)
        prefix, source = _prefix(args, plan, stage)
        result = fold.replay(program, source, watch=watch, packet_cells=args.packet_cells)
        _print({"node": stage.operation.name, "prefix": prefix.describe(), **result.describe()})
    elif args.analysis in ("requests", "locality"):
        _traffic(args, plan, stage)
    elif args.analysis in ("exact", "calibrate"):
        _numerics(args, plan, stage)
    else:
        raise InvalidIR("unknown fold diagnostic")


def add_diagnostics(root, source_options, options):
    commands = root.add_subparsers(dest="analysis", required=True)

    def add(name, text):
        cmd = commands.add_parser(name, allow_abbrev=False, help=text)
        source_options(cmd)
        cmd.set_defaults(fold=True, make_options=options, func=_run)
        if name not in ("ir", "simulate", "assess"):
            cmd.add_argument("--node", action=_Once, help="scheduled reduction name")
        if name in ("capture", "exact", "simulate", "assess", "calibrate"):
            _input_options(cmd, bundle=False)
        return cmd

    add("ir", "print cooperative row programs and arithmetic orders")
    add("plan", "show resource accounting and rejected alternatives")
    route = add("route", "map an input coordinate to a reader, visit and writer")
    route.add_argument("--row", type=int, action=_Once)
    route.add_argument("--position", type=int, action=_Once)
    route.add_argument("--index", type=int, action=_Once, nargs="+")
    task = add("task", "decode a completion ordinal, including idle participants")
    task.add_argument("--item", type=int, required=True, action=_Once)
    capture = add("capture", "capture one reduction tree and its stage input producers")
    capture.add_argument("--row", type=int, required=True, action=_Once)
    capture.add_argument("--iteration", type=int, default=0, help="zero-based pass")
    capture.add_argument("--packet-cells", type=int, default=65536, help="replay packet cap")
    simulation = add("simulate", "replay the entire scheduled graph")
    assessment = add("assess", "check all floating sums, means and variances on scheduled operands")
    for full in (simulation, assessment):
        add_matrix(full)
        add_online(full)
        full.add_argument("--max-elements", type=int, default=Limits().max_elements)
        full.add_argument("--replay-work", type=int, default=Limits().max_work)
        full.add_argument("--max-attention-scores", type=int, default=Limits().max_attention_scores)
    for name in ("requests", "locality"):
        cmd = add(name, "model warp memory requests in tile and pass order")
        data = cmd.add_mutually_exclusive_group()
        data.add_argument("--inputs", type=Path, action=_Once, help="input directory for min/max")
        data.add_argument("--checkpoint", type=Path, action=_Once, help="checkpoint for min/max")
        cmd.add_argument("--arena-limit", type=int, action=_Once, help="arena cap for min/max replay")
        cmd.add_argument("--first", type=int, default=0, help="first CTA tile")
        cmd.add_argument("--count", type=int, action=_Once, help="CTA tile count")
        cmd.add_argument("--global-only", action="store_true")
        cmd.add_argument("--request-limit", type=int, default=Range().limit)
        if name == "locality":
            _memory_options(cmd)
    exact = add("exact", "evaluate an exact rational and FP32 rounding for one row")
    exact.add_argument("--row", type=int, required=True, action=_Once)
    study = add("calibrate", "check packet, warp and precision choices against all rows")
    for command in (exact, study, assessment):
        command.add_argument("--element-limit", type=int, default=fold.Sampling().max_elements)
    for checks in (study, assessment):
        checks.add_argument("--ulps", type=int, default=0, help="allowed FP32 representable steps")
        checks.add_argument("--signed-zero", action="store_true")
        checks.add_argument("--allow-infinity", action="store_true", help="accept correctly rounded infinity")
        checks.add_argument("--study-work", type=int, default=fold.Sampling().max_work)
    study.add_argument("--precision", choices=("fp32", "fp64", "both"), action=_Once)
    study.add_argument("--chunks", nargs="+", type=int, action=_Once, help="candidate lane packet widths")
