# SPDX-License-Identifier: Apache-2.0
"""Inspect routed expert fusion, guarded bank compaction and scheduled arithmetic."""

from __future__ import annotations

from pathlib import Path
import sys

from .. import moe
from ..artifacts import read_inputs
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments, _source_options
from ..ir import InvalidIR, to_record
from ..ir.codec import encode_json
from ..passes import CapacityError, optimize
from ..tile.trace import Range
from .flash_verify import replay_scheduled
from .moe_select import ExpertPolicy, select_experts, verify_experts
from .plan import Plan, lower
from .tile_cli import _cache, _memory_options


def assembly(plan: Plan):
    lines = [s.moe.text() for s in plan.stages if s.moe]
    if not lines:
        raise InvalidIR("module contains no routed expert layer")
    return "\n\n".join(lines)


def _fusion(args):
    graph = _load_graph(args)
    if not args.raw:
        graph = optimize(graph).graph
    policy = moe.Policy(fuse_router=not args.external_routes, fuse_residual=not args.separate_skip)
    result = moe.fuse(graph, policy)
    _print(to_record(result.graph) if args.graph_only else result.describe())


def _stage(plan, name):
    stages = {s.operation.name: s for s in plan.stages if s.moe}
    if name is None and len(stages) == 1:
        return next(iter(stages.values()))
    if name not in stages:
        raise InvalidIR("choose a routed expert --node from "+", ".join(stages))
    return stages[name]


def _compact(plan, stage, args):
    placement = None
    if args.analysis == "place":
        placement = moe.PlacementPolicy(_cache(args), args.candidate_limit, args.trace_limit,
                                        args.address_limit, args.slot_limit)
    policy = ExpertPolicy(args.constant_bytes, input_bytes=args.arena_limit,
                          max_routes=args.max_routes, placement=placement)
    policy.preflight(plan, stage, 1+len(args.extra_inputs))
    feeds = [_read_arguments(plan.source, args)]
    feeds.extend(read_inputs(plan.source, path, limit=args.arena_limit) for path in args.extra_inputs)
    if args.sha256 is None:
        result = select_experts(plan, stage, tuple(feeds), policy=policy)
    else:
        result = verify_experts(plan, stage, tuple(feeds), policy=policy, expected_sha256=args.sha256)
    if args.graph_only:
        _print(to_record(result.graph))
    else:
        _print({"selection_sha256": result.digest(), **result.describe()})


def _inspect(plan, stage, args):
    program = stage.moe
    p = program.problem
    scope = None
    if args.analysis in ("counts", "requests", "locality"):
        scope = Range(args.first, args.count, args.request_limit)
        volume = moe.counts(program, scope=scope)
        if args.analysis == "counts":
            _print(volume.describe())
            return
        if volume.total > scope.limit:
            raise CapacityError(f"expert trace requires {volume.total} requests, limit is {scope.limit}")
    if plan.scheduled.plan.nbytes > args.arena_limit:
        raise CapacityError("expert arena exceeds the host limit")
    if args.analysis in ("compact", "place"):
        _compact(plan, stage, args)
        return
    data = _read_arguments(plan.source, args)
    inputs = replay_scheduled(plan, data, operands=stage)
    values = tuple(inputs.outputs[n] for n in stage.operation.inputs)
    if args.analysis == "route":
        _print(moe.Routes(p, values).at(args.token).describe())
    elif args.analysis == "balance":
        _print(moe.balance(moe.Routes(p, values), max_routes=args.max_routes).describe())
    elif args.analysis == "value":
        result = moe.explain(p, values, args.token, args.column,
                             feature=args.feature, max_products=args.product_limit)
        _print({**result, "item": program.grid.item(args.token, args.column)})
    else:
        slots = plan.scheduled.plan.storage
        bases = moe.Addresses.bind(program, {key: slot.offset for key, slot in slots.items()})
        if args.analysis == "locality":
            _print(moe.analyze(program, values, bases=bases, scope=scope, model=_cache(args)).describe())
        else:
            for request in moe.requests(program, values, bases=bases, scope=scope):
                sys.stdout.buffer.write(encode_json(request.describe()).rstrip(b"\n")+b"\n")


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    if args.analysis == "ir":
        print(assembly(plan))
        return
    if args.analysis == "simulate":
        if plan.scheduled.plan.nbytes > args.arena_limit:
            raise CapacityError("expert arena exceeds the host limit")
        _print(replay_scheduled(plan, _read_arguments(plan.source, args)).describe())
        return
    stage = _stage(plan, args.node)
    program = stage.moe
    if args.analysis == "search":
        variants = moe.search(program.problem, stage.block, plan.options.moe)
        _print({"selected": program.describe(), "candidates": [v.describe() for v in variants]})
    elif args.analysis == "item":
        task = program.grid.task(args.index)
        _print({"block": task.tile % stage.grid, "thread": args.index % stage.threads, **task.describe()})
    elif args.analysis == "local":
        _print({"cell": program.storage.lookup(args.byte), "storage": program.storage.describe()})
    elif args.analysis == "destination":
        g = program.grid
        item = g.item(args.token, args.column)
        slot = plan.scheduled.plan.storage[stage.operation.name]
        offset = stage.operation.type.byte_offset((args.token, args.column))
        _print({"arena_byte": slot.offset+offset, "owner": g.task(item).describe()})
    else:
        _inspect(plan, stage, args)


def add_diagnostics(root, source_options, options):
    commands = root.add_subparsers(dest="analysis", required=True)
    fuse = commands.add_parser("fuse", allow_abbrev=False, help="find private gather-matmul expert chains")
    _source_options(fuse)
    fuse.add_argument("--graph-only", action="store_true")
    fuse.add_argument("--raw", action="store_true", help="skip ordinary graph canonicalization")
    fuse.add_argument("--external-routes", action="store_true")
    fuse.add_argument("--separate-skip", action="store_true")
    fuse.set_defaults(func=_fusion)

    def add(name, usage):
        parser = commands.add_parser(name, allow_abbrev=False, help=usage)
        source_options(parser)
        parser.set_defaults(moe=True, make_options=options, func=_run)
        if name not in ("ir", "simulate"):
            parser.add_argument("--node", action=_Once, help="scheduled expert result")
        if name in ("route", "value", "balance", "compact", "place", "simulate", "requests", "locality"):
            _input_options(parser, bundle=False)
        if name in ("route", "value", "destination"):
            parser.add_argument("--token", type=int, default=0)
        if name in ("value", "destination"):
            parser.add_argument("--column", type=int, required=True, action=_Once)
        if name in ("balance", "compact", "place"):
            parser.add_argument("--max-routes", type=int, default=1 << 20)
        if name in ("counts", "requests", "locality"):
            parser.add_argument("--first", type=int, default=0)
            parser.add_argument("--count", type=int)
            if name == "counts":
                parser.set_defaults(request_limit=Range().limit)
            else:
                parser.add_argument("--request-limit", type=int, default=Range().limit)
        return parser

    add("ir", "list expert schedule phases")
    add("simulate", "execute bounded host replay of expert tiles")
    add("search", "inspect cache and resource decisions")
    add("item", "decode an expert completion").add_argument("--index", type=int, required=True)
    add("local", "identify a CTA-local byte").add_argument("--byte", type=int, required=True)
    add("destination", "locate an output in the arena and identify its owner")
    add("counts", "compute trace request counts without reading operands")
    add("requests", "stream data-dependent warp addresses as JSON lines")
    _memory_options(add("locality", "estimate cache reuse and bank conflicts"))
    add("route", "explain expert choices, cutoff margin and selected weights")
    add("balance", "count selected experts, zero weights and ties")
    value = add("value", "explain projection and mixing arithmetic for one output")
    value.add_argument("--feature", type=int, default=0)
    value.add_argument("--product-limit", type=int, default=1 << 18)
    compact = add("compact", "calibrate a guarded resident bank and confirm exact scheduled outputs")
    place = add("place", "compact and place physical rows against a bounded LRU cache model")
    for mode in compact, place:
        mode.add_argument("--constant-bytes", type=int, required=True, action=_Once)
        mode.add_argument("--extra-inputs", type=Path, action="append", default=[])
        mode.add_argument("--graph-only", action="store_true")
        mode.add_argument("--sha256", action=_Once, help="verify the complete calibration selection digest")
    defaults = moe.PlacementPolicy()
    _memory_options(place)
    place.add_argument("--candidate-limit", type=int, default=defaults.candidates)
    place.add_argument("--trace-limit", type=int, default=defaults.requests)
    place.add_argument("--address-limit", type=int, default=defaults.visits)
    place.add_argument("--slot-limit", type=int, default=defaults.residents)
