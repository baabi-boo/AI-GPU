# SPDX-License-Identifier: Apache-2.0
"""Inspect attention fusion, warp ownership, online updates and numerical sensitivity."""

from __future__ import annotations

import sys

from .. import flash
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments, _source_options
from ..ir import InvalidIR, to_record
from ..ir.codec import encode_json
from ..ir.types import integer
from ..passes import optimize
from ..reference import evaluate_node
from ..tile.trace import Range
from .compare import Tolerance, compare_tensor
from .flash_verify import flash_operands, replay_flash
from .plan import Plan, Stage, lower
from .tile_cli import _cache, _memory_options


def assembly(plan: Plan):
    text = [flash.listing(stage.flash) for stage in plan.stages if stage.flash]
    if not text:
        raise InvalidIR("module contains no online attention stages")
    return "\n\n".join(text)


def add_limits(parser):
    parser.add_argument("--attention-work", type=int, default=flash.ReplayLimits().max_work,
                        help="combined padded online attention replay work limit")
    parser.add_argument("--attention-elements", type=int, default=flash.ReplayLimits().max_elements,
                        help="combined online attention replay output limit")


def limits(args):
    return flash.ReplayLimits(args.attention_work, args.attention_elements)


def _fusion(args):
    source = _load_graph(args)
    graph = source if args.raw else optimize(source).graph
    result = flash.fuse(graph)
    reduced = flash.compact(result.graph)
    _print(to_record(reduced.graph) if args.graph_only else {
        **result.describe(), "compaction": reduced.describe(),
    })


def _stage(plan: Plan, name: str | None):
    stages = [stage for stage in plan.stages if stage.flash is not None]
    if name is None and len(stages) == 1:
        return stages[0]
    for stage in stages:
        if stage.operation.name == name:
            return stage
    raise InvalidIR("choose an attention --node from " + ", ".join(s.operation.name for s in stages))


def _point(args):
    fields = args.point.split(",")
    if len(fields) != 4 or any(not x.isascii() or not x.isdecimal() or len(x) > 10 for x in fields):
        raise InvalidIR("expected batch,head,query,channel coordinates")
    batch, head, query, channel = map(int, fields)
    return flash.Row(batch, head, query), channel


def _traffic(plan: Plan, stage: Stage, args):
    slots = plan.scheduled.plan.storage
    bases = flash.Addresses.bind(stage.flash, {key: value.offset for key, value in slots.items()})
    scope = Range(args.first, args.count, args.request_limit)
    if args.analysis == "locality":
        result = flash.analyze(stage.flash, bases=bases, scope=scope, local=not args.global_only,
                               model=_cache(args))
        _print(result.describe())
        return
    for request in flash.requests(stage.flash, bases=bases, scope=scope, local=not args.global_only):
        sys.stdout.buffer.write(encode_json(request.describe()).rstrip(b"\n")+b"\n")


def _search(plan: Plan, stage: Stage, args):
    budget = plan.options.max_work-sum(s.work for s in plan.stages if s.ordinal < stage.ordinal)
    result = flash.search(stage.flash.problem, stage.block, plan.options.flash,
                          max_blocks=plan.options.max_blocks, max_work=budget)
    if result.best != stage.flash.candidate:
        raise InvalidIR("attention search differs from compiled schedule")
    _print({"node": stage.operation.name, **result.describe(args.limit)})


def _window(program: flash.Program, args):
    g = program.grid
    tile = g.tile(args.ordinal)
    p = program.problem
    start = g.keys.start(args.step)
    stop = start+g.keys.valid(args.step)
    readers = []
    for warp in range(g.shape.consumers):
        row = g.row(tile, warp)
        if row is None:
            readers.append({"warp": warp, "active": False})
        else:
            interval = p.interval(row.query)
            active = max(0, min(interval.stop, stop)-max(interval.start, start))
            readers.append({
                "warp": warp, "active": True, "head": row.head, "query": row.query,
                "window": interval.describe(), "structurally_active_keys": active,
            })
    _print({
        "tile": tile.describe(),
        "keys": (start, stop),
        "slot": args.step%program.storage.slots,
        "readers": readers,
        "write_epoch": program.pipeline.writer(args.step),
        "read_epoch": program.pipeline.reader(args.step),
    })


def _events(program: flash.Program, args):
    integer(args.count, "attention epoch count", 1, 1024)
    pipeline = program.pipeline
    integer(args.first, "first attention epoch", 0, pipeline.fences-args.count)
    _print({
        "pipeline": pipeline.describe(),
        "epochs": [
            {"epoch": i, "events": [op.describe() for op in pipeline.issue(i)]}
            for i in range(args.first, args.first+args.count)
        ],
    })


def _replay(plan: Plan, args):
    if plan.scheduled.plan.nbytes > args.arena_limit:
        raise InvalidIR("compiled arena exceeds the requested host limit")
    inputs = _read_arguments(plan.source, args)
    online_limits = limits(args)
    if args.analysis == "simulate":
        _print(replay_flash(plan, inputs, online_limits=online_limits).describe())
        return
    stage = _stage(plan, args.node)
    node = stage.operation
    prior = flash_operands(plan, inputs, stage, online_limits=online_limits)
    if args.analysis == "sensitivity":
        row, channel = _point(args)
        budget = flash.SensitivityLimits(args.key_limit, args.term_limit, args.top)
        study = flash.sensitivity(stage.flash.problem, prior.outputs, row, channel, limits=budget)
        _print({"node": node.name, **study.describe()})
        return
    watched = None
    if args.analysis == "watch":
        watched = flash.Watch(*_point(args), args.first, args.count)
    producer_names = {item.name for item in prior.attention}
    stages = [s for s in plan.stages if s.operation.name in producer_names or s == stage]
    online_limits.check(sum(s.work for s in stages), sum(s.operation.type.numel for s in stages))
    result = flash.replay(stage.flash, prior.outputs, limits=online_limits, watch=watched)
    if args.analysis == "watch":
        _print({"node": node.name, **result.describe()})
        return
    expected = evaluate_node(node, tuple(prior.outputs[key] for key in node.inputs))
    comparison = compare_tensor(node.name, expected, result.output, Tolerance(args.rtol, args.atol, args.equal_nan))
    record = comparison.describe()
    record["replay_sha256"] = record.pop("device_sha256")
    _print({"node": node.name, **result.describe(), "comparison": record})
    if not comparison.passed:
        raise ArithmeticError("online attention differs from TensorIR beyond tolerance")


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    if args.analysis == "ir":
        print(assembly(plan))
        return
    if args.analysis in ("watch", "sensitivity", "replay", "simulate"):
        _replay(plan, args)
        return
    stage = _stage(plan, args.node)
    program = stage.flash
    if args.analysis == "search":
        _search(plan, stage, args)
    elif args.analysis == "balance":
        _print({"node": stage.operation.name, **flash.balance(program).describe()})
    elif args.analysis == "item":
        _print(program.grid.task(args.index).describe())
    elif args.analysis == "route":
        _print(flash.explain(program, *_point(args), args.key).describe())
    elif args.analysis == "local":
        _print(flash.producer(program, args.ordinal, args.step, args.byte).describe())
    elif args.analysis == "events":
        _events(program, args)
    elif args.analysis == "window":
        _window(program, args)
    elif args.analysis in ("requests", "locality"):
        _traffic(plan, stage, args)
    else:
        raise InvalidIR("unknown attention diagnostic")


def add_diagnostics(root, source_options, options):
    commands = root.add_subparsers(dest="analysis", required=True)
    fuse = commands.add_parser("fuse", allow_abbrev=False, help="explain private score expression rewrites")
    _source_options(fuse)
    fuse.add_argument("--raw", action="store_true", help="skip ordinary graph canonicalization")
    fuse.add_argument("--graph-only", action="store_true", help="print transformed TensorIR")
    fuse.set_defaults(func=_fusion)

    def add(name, help_text):
        command = commands.add_parser(name, allow_abbrev=False, help=help_text)
        source_options(command)
        command.set_defaults(flash=True, func=_run, make_options=options)
        if name not in ("ir", "simulate"):
            command.add_argument("--node", action=_Once, help="scheduled attention result")
        if name in ("watch", "replay", "sensitivity", "simulate"):
            _input_options(command, bundle=False)
            add_limits(command)
        if name in ("route", "watch", "sensitivity"):
            command.add_argument("--point", required=True, action=_Once, metavar="B,H,Q,V")
        if name in ("window", "local"):
            command.add_argument("--ordinal", type=int, default=0, help="logical tile index")
            command.add_argument("--step", type=int, default=0, help="key panel index")
        if name in ("events", "watch"):
            command.add_argument("--first", type=int, default=0)
            command.add_argument("--count", type=int, default=1)
        return command

    add("ir", "print scheduled attention assembly")
    add("search", "show feasible shapes and resource rejections").add_argument("--limit", type=int, default=8)
    add("balance", "explain warp utilization and structural visibility")
    add("item", "decode a logical completion item").add_argument("--index", type=int, required=True, action=_Once)
    add("route", "trace a key contribution").add_argument("--key", type=int, required=True, action=_Once)
    add("events", "decode a bounded range of CTA barrier epochs")
    add("window", "show per-reader mask windows within a key panel")
    add("local", "invert a scratch byte to its writer").add_argument("--byte", type=int, required=True, action=_Once)
    add("watch", "capture online mass and value updates for one output")
    add("simulate", "execute a bounded CPU replay of the scheduled graph")
    sensitivity = add("sensitivity", "attribute one channel's score and normalization error")
    sensitivity.add_argument("--top", type=int, default=flash.SensitivityLimits().report)
    sensitivity.add_argument("--term-limit", type=int, default=flash.SensitivityLimits().terms)
    sensitivity.add_argument("--key-limit", type=int, default=flash.SensitivityLimits().keys)
    replay = add("replay", "compare a scheduled replay against TensorIR attention")
    replay.add_argument("--rtol", type=float, default=0)
    replay.add_argument("--atol", type=float, default=0)
    replay.add_argument("--equal-nan", action="store_true")
    for name, help_text in (
        ("requests", "stream warp requests as JSON lines"),
        ("locality", "model cache line reuse and bank arbitration"),
    ):
        command = add(name, help_text)
        command.add_argument("--first", type=int, default=0)
        command.add_argument("--count", type=int, action=_Once)
        command.add_argument("--request-limit", type=int, default=Range().limit)
        command.add_argument("--global-only", action="store_true")
        if name == "locality":
            _memory_options(command)
