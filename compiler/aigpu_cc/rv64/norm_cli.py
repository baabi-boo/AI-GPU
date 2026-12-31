# SPDX-License-Identifier: Apache-2.0
"""Inspect fused normalization schedules, plane ownership, precision and memory traffic."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sys

from .. import norm
from ..artifacts import read_inputs
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments, _source_options
from ..ir import InvalidIR, to_record
from ..ir.codec import encode_json
from ..passes import optimize
from ..tile.trace import Range
from .compare import Tolerance
from .flash_verify import replay_scheduled
from .norm_select import SelectionPolicy, select_norm, verify_selection
from .plan import Plan, Stage, lower
from .tile_cli import _cache, _memory_options


def _listing(program: norm.Program):
    grid = program.grid
    p = program.problem
    s = program.storage
    precision = "f64" if p.algorithm is norm.Algorithm.WIDE else "f32"
    yield f"norm @{p.operation.name} {p.mode} rows={p.rows} features={p.width} axis={p.axis}"
    yield f"  grid {grid.blocks}x{grid.block} teams={grid.teams} warps={p.warps} tiles={grid.tiles}"
    yield f"  algorithm {p.algorithm.value}.{precision} epsilon={p.epsilon}"
    yield f"  local {s.local_bytes} exchange={s.exchange_bytes} cache={s.cache.value} stride={s.stride}"
    for name, role, spec in zip(p.operation.inputs, norm.roles(p), p.inputs):
        yield f"  bind {role.value} %{name} : {spec}"
    if p.residual:
        yield f"  residual.add.f32 round={p.source.dtype.value}"
    for step in program.candidate.events:
        op = f"{step.phase.value}.{step.stage}"
        area = f" area={step.area}" if step.area else ""
        count = f" repeat={step.repetitions}" if step.repetitions > 1 else ""
        shuffles = ",".join(map(str, step.shuffles))
        suffix = f" xor=[{shuffles}]" if shuffles else ""
        yield f"  {op}{area}{count}{suffix}"
    if p.blocks:
        b = p.blocks
        yield f"  pack.{b.format.value} lines={p.lines} groups={b.groups} bytes={b.width} tail=0x{b.tail_mask:02x}"
        if p.bundle:
            yield f"  scales.start {p.bundle.scale_offset} pad_zero={p.bundle.padding}"
    yield f"  return.{p.output.value} {p.operation.type}"


def assembly(plan: Plan):
    text = ["\n".join(_listing(s.norm)) for s in plan.stages if s.norm]
    if not text:
        raise InvalidIR("module contains no scheduled normalization")
    return "\n\n".join(text)


def _fusion(args):
    source = _load_graph(args)
    graph = source if args.raw else optimize(source).graph
    policy = norm.Policy(args.norm_order, args.row_warps, residual=not args.no_residual_fusion,
                         quantization=not args.no_quant_fusion)
    result = norm.fuse(graph, policy, alignment=args.alignment)
    _print(to_record(result.graph) if args.graph_only else result.describe())


def _select(plan: Plan, name: str | None):
    stages = [s for s in plan.stages if s.norm]
    if name is None and len(stages) == 1:
        return stages[0]
    for stage in stages:
        if stage.operation.name == name:
            return stage
    choices = ", ".join(s.operation.name for s in stages)
    raise InvalidIR("choose a normalization --node from "+choices)


def _replay(plan: Plan, args):
    if plan.scheduled.plan.nbytes > args.arena_limit:
        raise InvalidIR("compiled arena exceeds the requested host limit")
    inputs = _read_arguments(plan.source, args)
    if args.analysis == "simulate":
        _print(replay_scheduled(plan, inputs).describe())
        return
    stage = _select(plan, args.node)
    prior = replay_scheduled(plan, inputs, operands=stage)
    values = tuple(prior.outputs[k] for k in stage.operation.inputs)
    example = norm.isolate(stage.norm.problem, values, args.row, max_width=args.width_limit)
    if args.analysis == "moments":
        stats = norm.moments(example.problem, example.args, 0)
        data = replace(stats, row=args.row).describe()
    else:
        choices = None
        if args.all_teams:
            choices = tuple((a, w) for w in (1, 2, 4, 8) for a in norm.Algorithm)
        data = norm.study(example, feature=args.feature, choices=choices).describe()
    _print({"node": stage.operation.name, **data})


def _selection(plan: Plan, args):
    stage = _select(plan, args.node)
    if plan.scheduled.plan.nbytes > args.arena_limit:
        raise InvalidIR("compiled arena exceeds the requested host limit")
    bounds = norm.Thresholds(args.code_changes, args.scale_changes,
                             args.max_normalized, args.rms_normalized,
                             args.max_reconstructed, args.rms_reconstructed)
    limits = norm.ScreeningLimits(rows=args.row_limit, width=args.width_limit,
                                   operand_bytes=args.operand_limit, lane_evaluations=args.lane_limit)
    policy = SelectionPolicy(bounds, limits, Tolerance(args.rtol, args.atol),
                             candidates=args.candidate_limit, confirmations=args.confirmation_limit,
                             input_bytes=args.arena_limit)
    policy.preflight(plan, stage, 1+len(args.extra_inputs))
    sources = [_read_arguments(plan.source, args)]
    sources.extend(read_inputs(plan.source, path, limit=args.arena_limit) for path in args.extra_inputs)
    if args.sha256 is None:
        result = select_norm(plan, stage, tuple(sources), policy=policy)
    else:
        result = verify_selection(plan, stage, tuple(sources), policy=policy, expected_sha256=args.sha256)
    if args.graph_only:
        _print(to_record(result.graph))
    else:
        _print({"selection_sha256": result.digest(), **result.describe()})


def _selection_options(command):
    defaults = SelectionPolicy()
    limits = defaults.screening
    command.add_argument("--extra-inputs", action="append", type=Path, default=[],
                         help="additional complete binary case directory, repeat in calibration order")
    command.add_argument("--sha256", action=_Once, help="check the recomputed selection digest")
    command.add_argument("--graph-only", action="store_true", help="emit only the confirmed TensorIR graph")
    command.add_argument("--row-limit", type=int, default=limits.rows)
    command.add_argument("--width-limit", type=int, default=limits.width)
    command.add_argument("--operand-limit", type=int, default=limits.operand_bytes)
    command.add_argument("--lane-limit", type=int, default=limits.lane_evaluations)
    command.add_argument("--candidate-limit", type=int, default=defaults.candidates)
    command.add_argument("--confirmation-limit", type=int, default=defaults.confirmations)
    command.add_argument("--code-changes", type=int, default=0,
                         help="maximum total changed logical encodings versus the typed FP64 target")
    command.add_argument("--scale-changes", type=int, default=0,
                         help="maximum total changed dynamic scale codes")
    for feature in ("normalized", "reconstructed"):
        command.add_argument("--max-"+feature, type=float, help="peak absolute "+feature+" error")
        command.add_argument("--rms-"+feature, type=float, help="root mean squared "+feature+" error")
    command.add_argument("--rtol", type=float, default=0, help="full source graph relative tolerance")
    command.add_argument("--atol", type=float, default=0, help="full source graph absolute tolerance")


def _memory(plan: Plan, stage: Stage, args):
    p = stage.norm
    if args.analysis == "local":
        location = p.storage.lookup(args.byte)
        _print({"cell": location.describe() if location else None, "storage": p.storage.describe()})
        return
    if args.analysis == "destination":
        _print(norm.destination(p, args.byte).describe())
        return
    slots = plan.scheduled.plan.storage
    bases = norm.Addresses.bind(p, {name: slot.offset for name, slot in slots.items()})
    if args.analysis == "route":
        route = norm.explain(p, args.row, args.feature, bases=None if args.relative else bases)
        _print({"addresses": "relative" if args.relative else "arena", **route.describe()})
        return
    scope = Range(args.first, args.count, args.request_limit)
    if args.analysis == "counts":
        _print(norm.counts(p, scope=scope).describe())
        return
    if args.analysis == "locality":
        _print(norm.analyze(p, bases=bases, scope=scope, model=_cache(args)).describe())
        return
    for request in norm.requests(p, bases=bases, scope=scope):
        sys.stdout.buffer.write(encode_json(request.describe()).rstrip(b"\n")+b"\n")


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    if args.analysis == "ir":
        print(assembly(plan))
        return
    if args.analysis == "select":
        _selection(plan, args)
        return
    if args.analysis in ("simulate", "moments", "study"):
        _replay(plan, args)
        return
    stage = _select(plan, args.node)
    program = stage.norm
    g = program.grid
    if args.analysis == "item":
        _print(g.task(args.index).describe())
    elif args.analysis == "group":
        _print(g.group(args.row, args.index).describe())
    elif args.analysis == "search":
        budget = plan.options.max_work-sum(s.work for s in plan.stages if s.ordinal < stage.ordinal)
        result = norm.search(program.problem, stage.block, plan.options.norm,
                             max_blocks=plan.options.max_blocks, max_work=budget)
        if result.best != program.candidate:
            raise InvalidIR("normalization search differs from compiled plan")
        _print({"node": stage.operation.name, **result.describe()})
    else:
        _memory(plan, stage, args)


def add_diagnostics(root, source_options, options):
    commands = root.add_subparsers(dest="analysis", required=True)
    fuse = commands.add_parser("fuse", allow_abbrev=False, help="explain private normalization rewrites")
    _source_options(fuse)
    fuse.add_argument("--raw", action="store_true", help="skip ordinary graph canonicalization")
    fuse.add_argument("--graph-only", action="store_true", help="print transformed TensorIR")
    fuse.add_argument("--alignment", type=int, default=64)
    fuse.add_argument("--norm-order", choices=[a.value for a in norm.Algorithm], default="ordered")
    fuse.add_argument("--row-warps", type=int, default=1)
    fuse.add_argument("--no-residual-fusion", action="store_true")
    fuse.add_argument("--no-quant-fusion", action="store_true")
    fuse.set_defaults(func=_fusion)

    def add(name, help_text):
        command = commands.add_parser(name, allow_abbrev=False, help=help_text)
        source_options(command)
        command.set_defaults(norm=True, func=_run, make_options=options)
        command.add_argument("--authored", action="store_false", dest="norm",
                             help="use existing normalize_apply operations without automatic fusion")
        if name not in ("ir", "simulate"):
            command.add_argument("--node", action=_Once, help="scheduled normalization result")
        if name in ("study", "moments", "simulate", "select"):
            _input_options(command, bundle=False)
        if name in ("study", "moments"):
            command.add_argument("--width-limit", type=int, default=65536)
        if name in ("study", "moments", "group", "route"):
            command.add_argument("--row", type=int, default=0)
        if name in ("item", "group"):
            command.add_argument("--index", type=int, required=True, action=_Once)
        if name in ("local", "destination"):
            command.add_argument("--byte", type=int, required=True, action=_Once)
        if name in ("requests", "locality", "counts"):
            command.add_argument("--first", type=int, default=0)
            command.add_argument("--count", type=int)
            if name == "counts":
                command.set_defaults(request_limit=Range().limit)
            else:
                command.add_argument("--request-limit", type=int, default=Range().limit)
        return command

    add("ir", "print row schedules and barrier phases")
    add("search", "show cache placement and resource decisions")
    add("item", "map a completion record to a warp, row and feature interval")
    add("group", "decode a microscale group's owners and storage")
    route = add("route", "trace one logical feature from operands to individual stored bits")
    route.add_argument("--feature", type=int, required=True, action=_Once)
    route.add_argument("--relative", action="store_true", help="use offsets within each tensor")
    add("destination", "invert an output byte to the thread that writes it")
    add("local", "invert a CTA scratch byte")
    add("requests", "stream warp accesses as newline-delimited JSON")
    add("counts", "predict the number of warp accesses per phase without tracing the program")
    _memory_options(add("locality", "estimate cache activity and local bank conflicts"))
    add("simulate", "interpret the scheduled graph on the host")
    add("moments", "inspect lane and warp statistics for one row")
    _selection_options(add("select", "qualify reduction modes against complete calibration graphs"))
    study = add("study", "compare reduction orders to compensated binary64 and measure codec error")
    study.add_argument("--all-teams", action="store_true", help="evaluate all four warp counts on CPU")
    study.add_argument("--feature", type=int, action=_Once, help="include one value before and after encoding")
