# SPDX-License-Identifier: Apache-2.0
"""Trace virtual convolution panels back to spatial tensors and physical registers."""

from __future__ import annotations

from dataclasses import asdict
import sys

from .. import conv
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments
from ..ir import InvalidIR
from ..ir.codec import encode_json
from ..passes import CapacityError
from ..reference import Limits
from ..rv64x import Role
from ..simt.replay import ReplayLimits
from ..tile.trace import Range
from .flash_verify import replay_scheduled
from .mx_cli import add_limits
from .mx_verify import _execute
from .plan import Plan, lower
from .tile_cli import _cache, _memory_options


def assembly(plan: Plan):
    listings = [stage.conv.text() for stage in plan.stages if stage.conv]
    if not listings:
        raise InvalidIR("module contains no implicit convolutions")
    return "\n\n".join(listings)


def _node(stages, name):
    if name is None and len(stages) == 1:
        return next(iter(stages.values()))
    if name not in stages:
        raise InvalidIR("choose a scheduled convolution --node from "+", ".join(stages))
    return stages[name]


def _traffic(args, plan, stage):
    program = stage.conv
    slots = plan.scheduled.plan.storage
    names = (*stage.operation.inputs, stage.operation.name)
    bases = conv.Addresses.bind(program, {n: slots[n].offset for n in names})
    scope = Range(args.first, args.count, args.request_limit)
    params = dict(scope=scope, bases=bases, local=not args.global_only)
    if args.analysis == "locality":
        info = conv.analyze(program, model=_cache(args), **params)
        _print({"node": stage.operation.name, **info.describe()})
    else:
        for request in conv.requests(program, **params):
            sys.stdout.buffer.write(encode_json(request.describe()).rstrip(b"\n")+b"\n")


def _replay(args, plan, stage=None):
    if plan.scheduled.plan.nbytes > args.arena_limit:
        raise CapacityError("convolution replay arena exceeds the host limit")
    limits = ReplayLimits(args.matrix_limit, args.output_limit)
    inputs = _read_arguments(plan.source, args)
    prefix = replay_scheduled(plan, inputs, matrix_limits=limits, operands=stage)
    if stage is None:
        _print(prefix.describe())
        return
    program = stage.conv
    prefix.reserve(limits, instructions=(args.step+1)*program.grid.rectangle.warps, outputs=0)
    result = conv.capture(program, prefix.outputs, tile=args.ordinal, warp=args.warp,
                          step=args.step, limits=limits)
    _print({"instruction": program.instruction.describe(), **result.describe(lane=args.lane)})


def _point(args):
    fields = args.point.split(",")
    if len(fields) != 4 or any(len(t) > 10 or not t.isascii() or not t.isdecimal() for t in fields):
        raise InvalidIR("expected four comma-separated unsigned spatial indices")
    return tuple(map(int, fields))


def _edge(args, stages, stage):
    names = (stage.operation.name, *args.link)
    programs = tuple(_node(stages, name).conv for name in names)
    term = stage.conv.mapping.term(_point(args), args.k)
    edge = conv.Edge.recover(stage.conv.problem.direction, term)
    if edge is None:
        raise InvalidIR("a padding zero has no adjoint edge")
    _print({"edge": asdict(edge), "stages": conv.cross_reference(programs, edge)})


def _duality(plan, args):
    """Keep intermediate tensors live on the host only for this bounded audit."""
    triplet = conv.Triplet.find(plan.graph, forward=args.node, dx=args.dx, dw=args.dw)
    limits = conv.AuditLimits(args.element_limit, args.product_limit, args.group_limit)
    triplet.admit(limits)
    if plan.scheduled.plan.nbytes > args.arena_limit:
        raise CapacityError("duality audit arena exceeds the host limit")
    active = plan.graph.slice(triplet.names, keep_inputs=True)
    inputs = _read_arguments(plan.source, args)
    replay = _execute(plan, active, inputs, Limits(), ReplayLimits(args.matrix_limit, args.output_limit))
    report = triplet.audit(replay.outputs, limits=limits)
    passed = report.within(rtol=args.rtol, atol=args.atol)
    _print({"audit": report.describe(), "passed": passed, "atol": args.atol, "rtol": args.rtol,
            "limits": asdict(limits), "replay": replay.describe()})
    if not passed:
        raise InvalidIR("at least one group exceeds the requested adjoint error budget")


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    stages = {s.operation.name: s for s in plan.stages if s.conv}
    action = args.analysis
    if action == "ir":
        print(assembly(plan))
        return
    if action == "simulate":
        _replay(args, plan)
        return
    if action == "duality":
        _duality(plan, args)
        return
    stage = _node(stages, args.node)
    program = stage.conv
    if action == "search":
        choices = conv.search(program.problem, stage.block, plan.options.conv,
                              max_blocks=plan.options.max_blocks, max_work=plan.options.max_work)
        _print({"selected": program.describe(), "isolated_candidates": [c.describe() for c in choices]})
    elif action == "item":
        _print(program.task(args.index).describe())
    elif action == "route":
        point = _point(args)
        route = conv.explain(program, point, start=args.k_start, count=args.k_count)
        _print({"valid_depth": conv.output_terms(program, point), **route.describe()})
    elif action == "edge":
        _edge(args, stages, stage)
    elif action == "input":
        _print(conv.packed_input(program, args.ordinal, args.step, args.warp, args.lane,
                                 args.register, args.slot, Role(args.operand)))
    elif action == "capture":
        _replay(args, plan, stage)
    elif action == "destination":
        owner, dest = program.owner(_point(args))
        slot = plan.scheduled.plan.storage[stage.operation.name]
        _print({"task": owner.describe(), "destination": asdict(dest),
                "arena_byte": slot.offset+dest.output_byte})
    elif action in ("requests", "locality"):
        _traffic(args, plan, stage)
    else:
        raise InvalidIR("unknown implicit convolution diagnostic")


def add_diagnostics(root, source_options, options):
    commands = root.add_subparsers(dest="analysis", required=True)

    def add(key, text):
        cmd = commands.add_parser(key, allow_abbrev=False, help=text)
        source_options(cmd)
        cmd.set_defaults(conv=True, make_options=options, func=_run)
        if key not in ("simulate", "ir"):
            cmd.add_argument("--node", action=_Once, help="convolution stage result name")
        if key in ("destination", "route", "edge"):
            cmd.add_argument("--point", required=True, action=_Once, metavar="D0,D1,D2,D3")
        if key in ("simulate", "capture", "duality"):
            _input_options(cmd, bundle=False)
            add_limits(cmd)
        if key in ("input", "capture"):
            cmd.add_argument("--ordinal", type=int, default=0, help="logical tile ordinal")
            cmd.add_argument("--step", type=int, default=0)
            cmd.add_argument("--warp", type=int, default=0)
            cmd.add_argument("--lane", type=int, required=key == "input", action=_Once)
        return cmd

    add("ir", "display spatial mapping and virtual SIMT instructions")
    add("search", "inspect spatial candidates and estimated gather costs")
    add("destination", "find the writer of an NCHW or OIHW output")
    add("item", "list stores assigned to a completion item").add_argument("--index", type=int, required=True)
    route = add("route", "explain packed and broadcast sources of a spatial output")
    route.add_argument("--k-start", type=int, default=0)
    route.add_argument("--k-count", type=int, action=_Once)
    edge = add("edge", "follow an unpadded contribution into a related operation")
    edge.add_argument("--k", type=int, required=True, action=_Once)
    edge.add_argument("--link", required=True, action="append", help="another convolution stage")
    source = add("input", "look up the image or weight in an individual register slot")
    source.add_argument("--operand", choices=("left", "right"), required=True)
    source.add_argument("--register", type=int, required=True, help="physical floating register number")
    source.add_argument("--slot", type=int, required=True)
    add("simulate", "replay grouped convolutions with physical TFR rounding")
    add("capture", "record active operand and accumulator registers around one WMMA")
    dual = add("duality", "check forward and adjoint pairings against exact triple products")
    dual.add_argument("--dx", action=_Once, help="input adjoint stage name")
    dual.add_argument("--dw", action=_Once, help="filter adjoint stage name")
    dual.add_argument("--atol", type=float, default=0.)
    dual.add_argument("--rtol", type=float, default=0., help="scale by the sum of absolute products")
    dual.add_argument("--element-limit", type=int, default=conv.AuditLimits().max_elements)
    dual.add_argument("--product-limit", type=int, default=conv.AuditLimits().max_products)
    dual.add_argument("--group-limit", type=int, default=conv.AuditLimits().max_groups)
    for name in ("requests", "locality"):
        cmd = add(name, "model global lines, spatial reuse and local bank activity")
        cmd.add_argument("--first", type=int, default=0)
        cmd.add_argument("--count", type=int, action=_Once)
        cmd.add_argument("--global-only", action="store_true")
        cmd.add_argument("--request-limit", type=int, default=Range().limit)
        if name == "locality":
            _memory_options(cmd)
