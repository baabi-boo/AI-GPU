# SPDX-License-Identifier: Apache-2.0
"""Inspect SIMT programs, machine encodings and explicitly requested host replays."""

from __future__ import annotations

from dataclasses import asdict
import re
import sys

from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments
from ..ir import InvalidIR
from ..ir.codec import encode_json
from ..reference import evaluate, evaluate_node
from ..rv64x import Fragment, MatrixInstruction, MatrixType, Role
from ..simt.assembly import disassemble, listing
from ..simt.balance import balance
from ..simt.dot import inspect_dot
from ..simt.replay import ReplayLimits, capture, replay
from ..simt.routes import explain, local_owner, source
from ..simt.trace import analyze, requests
from ..tile.trace import Addresses, Range
from .compare import Tolerance, compare_tensor
from .plan import Plan, Stage, lower
from .tile_cli import _cache, _memory_options


def assembly(plan: Plan) -> str:
    text = [listing(stage.wmma) for stage in plan.stages if stage.wmma is not None]
    if not text:
        raise InvalidIR("module contains no WMMA matrix kernels")
    return "\n\n".join(text)


def _select(plan: Plan, node: str | None) -> Stage:
    matches = [s for s in plan.stages if s.wmma is not None]
    if node is None and len(matches) == 1:
        return matches[0]
    for stage in matches:
        if stage.operation.name == node:
            return stage
    names = ", ".join(stage.operation.name for stage in matches)
    raise InvalidIR(f"choose a scheduled WMMA --node from {names}")


def _decode(args):
    if args.format is not None:
        word = MatrixInstruction(MatrixType(args.format)).word
    else:
        if not re.fullmatch("(?:0[xX])?[0-9a-fA-F]{1,8}", args.word):
            raise InvalidIR("expected an unsigned 32-bit hexadecimal instruction word")
        word = int(args.word, 16)
    _print(disassemble(word, expansion=args.expand))


def _fragment(args):
    fragment = Fragment(MatrixType(args.format), Role(args.role))
    fragment.verify()
    if args.point is not None:
        if not re.fullmatch("[0-9]{1,3},[0-9]{1,3}", args.point):
            raise InvalidIR("expected fragment coordinates ROW,COL")
        row, column = map(int, args.point.split(","))
        _print(asdict(fragment.locate(row, column)))
    else:
        _print(fragment.describe(detailed=args.pieces))


def _point(stage: Stage, args) -> dict[str, int]:
    program = stage.wmma
    names = program.product.domain.variables[:-1]
    fields = args.point.split(",")
    if len(fields) != len(names) or any(not x.isascii() or not x.isdecimal() for x in fields):
        raise InvalidIR("expected WMMA output coordinates " + ",".join(names))
    return dict(zip(names, map(int, fields)))


def _route(stage: Stage, args):
    point = _point(stage, args)
    route = explain(stage.wmma, point, start=args.k_start, count=args.k_count, limit=args.term_limit)
    _print({"node": stage.operation.name, "point": point, **route.describe()})


def _window(stage: Stage, args):
    grid = stage.wmma.grid
    current = grid.window(args.ordinal)
    axes = grid.product.window(current.batch, current.row, current.column,
                               grid.depth.start(args.step), current.height,
                               current.width, grid.depth.valid(args.step))
    envelopes = grid.product.address_envelopes(axes)
    _print({
        "node": stage.operation.name,
        "tile": asdict(current),
        "step": args.step,
        "warps": [asdict(grid.warp(current.ordinal, w)) for w in range(grid.rectangle.warps)],
        "assignment": stage.wmma.allocation.workers.describe(),
        "domain": axes.describe(),
        "addresses": {name: asdict(extent) for name, extent in envelopes.items()},
    })


def _requests(plan: Plan, stage: Stage, args):
    locations = plan.scheduled.plan.storage
    bases = Addresses.bind(stage.wmma, {n: record.offset for n, record in locations.items()})
    scope = Range(first=args.first, count=args.count, limit=args.request_limit)
    if args.analysis == "locality":
        report = analyze(stage.wmma, bases=bases, scope=scope, model=_cache(args),
                         local=not args.global_only)
        _print({"node": stage.operation.name, **report.describe()})
    else:
        stream = requests(stage.wmma, bases=bases, scope=scope, local=not args.global_only)
        for request in stream:
            sys.stdout.buffer.write(encode_json(request.describe()).rstrip(b"\n") + b"\n")


def _replay(plan: Plan, stage: Stage, args):
    tensors = _read_arguments(plan.source, args)
    subgraph = plan.graph.slice(tuple(dict.fromkeys(stage.operation.inputs)))
    operands = evaluate(subgraph, {v.name: tensors[v.name] for v in subgraph.inputs})
    if args.analysis == "dot":
        result = inspect_dot(stage.wmma, operands, _point(stage, args), limit=args.term_limit,
                             limits=ReplayLimits(max_matrix=args.matrix_limit))
        _print(result.describe(detailed=args.terms))
        return
    if args.analysis == "registers":
        images = capture(stage.wmma, operands, tile=args.ordinal, step=args.step, warp=args.warp,
                         limits=ReplayLimits(max_matrix=args.matrix_limit))
        _print({"execution": "cpu-wmma-replay", **images.describe(lane=args.lane)})
        return
    result = replay(stage.wmma, operands, limits=ReplayLimits(args.matrix_limit, args.output_limit))
    expected = evaluate_node(stage.operation, tuple(operands[key] for key in stage.operation.inputs))
    tolerance = Tolerance(args.rtol, args.atol, args.equal_nan)
    comparison = compare_tensor(stage.operation.name, expected, result.output, tolerance)
    record = comparison.describe()
    record["replay_sha256"] = record.pop("device_sha256")
    _print({
        "execution": "cpu-wmma-replay",
        "comparison": record,
        "traffic": asdict(result.traffic),
    })
    if not comparison.passed:
        raise ArithmeticError("WMMA register replay differs from TensorIR")


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    if args.analysis == "ir":
        print(assembly(plan))
        return
    stage = _select(plan, args.node)
    program = stage.wmma
    if args.analysis == "search":
        _print(program.selection.describe())
    elif args.analysis == "balance":
        _print({"node": stage.operation.name, **balance(program).describe()})
    elif args.analysis == "item":
        _print(program.grid.task(args.index).describe())
    elif args.analysis == "window":
        _window(stage, args)
    elif args.analysis == "route":
        _route(stage, args)
    elif args.analysis == "local":
        _print(local_owner(program, args.byte))
    elif args.analysis == "source":
        value = source(program, Role(args.role), args.ordinal, args.step, args.warp,
                       args.lane, args.fpr, args.slot)
        _print(value.describe())
    elif args.analysis in ("requests", "locality"):
        _requests(plan, stage, args)
    elif args.analysis in ("replay", "registers", "dot"):
        _replay(plan, stage, args)
    else:
        raise InvalidIR("unknown WMMA inspection mode")


def _coordinate(parser):
    parser.add_argument("--ordinal", type=int, default=0, help="logical output tile")
    parser.add_argument("--step", type=int, default=0, help="matrix reduction iteration")


def add_diagnostics(root, source_options, options):
    commands = root.add_subparsers(dest="analysis", required=True)

    def add(name, description):
        cmd = commands.add_parser(name, help=description, allow_abbrev=False)
        source_options(cmd)
        cmd.set_defaults(wmma=True, func=_run, make_options=options)
        if name != "ir":
            cmd.add_argument("--node", action=_Once, help="scheduled matrix operation")
        return cmd

    decode = commands.add_parser("decode", help="decode an RV64X dense WMMA word", allow_abbrev=False)
    decode.set_defaults(func=_decode)
    either = decode.add_mutually_exclusive_group(required=True)
    either.add_argument("--word", action=_Once, help="32-bit hexadecimal machine word")
    either.add_argument("--format", choices=[t.value for t in MatrixType], action=_Once)
    decode.add_argument("--expand", action="store_true", help="include micro-op register selectors")
    mapping = commands.add_parser("fragment", help="show the packed FPR mapping", allow_abbrev=False)
    mapping.set_defaults(func=_fragment)
    mapping.add_argument("--format", choices=[t.value for t in MatrixType], required=True, action=_Once)
    mapping.add_argument("--role", choices=[r.value for r in Role], required=True, action=_Once)
    detail = mapping.add_mutually_exclusive_group()
    detail.add_argument("--point", metavar="ROW,COL", action=_Once)
    detail.add_argument("--pieces", action="store_true", help="expand every packed scalar")

    add("ir", "print convergent SIMT matrix regions")
    add("search", "compare accepted and rejected matrix implementations")
    add("balance", "break down padded arithmetic and memory traffic by CTA warp")
    item = add("item", "inspect a completion item and masked destinations")
    item.add_argument("--index", type=int, required=True, action=_Once)
    window = add("window", "inspect one output tile and reduction slice")
    _coordinate(window)
    route = add("route", "explain the FPR broadcasts computing one result")
    route.add_argument("--point", metavar="BATCH,...,M,N", required=True, action=_Once)
    route.add_argument("--k-start", type=int, default=0)
    route.add_argument("--k-count", type=int, action=_Once)
    route.add_argument("--term-limit", type=int, default=512)
    local = add("local", "invert a packed local address into writers and readers")
    local.add_argument("--byte", type=int, required=True, action=_Once)
    lookup = add("source", "trace one packed register scalar to its memory fetch")
    _coordinate(lookup)
    lookup.add_argument("--warp", type=int, default=0)
    lookup.add_argument("--lane", type=int, required=True, action=_Once)
    lookup.add_argument("--role", choices=("left", "right"), required=True, action=_Once)
    lookup.add_argument("--fpr", type=int, required=True, action=_Once)
    lookup.add_argument("--slot", type=int, default=0)
    for name, message in (
        ("locality", "estimate global cache line reuse and local bank arbitration"),
        ("requests", "stream one JSON record per logical warp request"),
    ):
        traffic = add(name, message)
        traffic.add_argument("--first", type=int, default=0)
        traffic.add_argument("--count", type=int, action=_Once)
        traffic.add_argument("--request-limit", type=int, default=Range().limit)
        traffic.add_argument("--global-only", action="store_true")
        if name == "locality":
            _memory_options(traffic)
    for name, message in (
        ("registers", "replay the CPU register images at one collective"),
        ("replay", "check CPU register replay against a TensorIR evaluation"),
        ("dot", "inspect exact and K-ordered host sums for one output"),
    ):
        host = add(name, message)
        _input_options(host, bundle=False)
        host.add_argument("--matrix-limit", type=int, default=ReplayLimits().max_matrix)
        if name == "dot":
            host.add_argument("--point", metavar="BATCH,...,M,N", required=True, action=_Once)
            host.add_argument("--term-limit", type=int, default=512)
            host.add_argument("--terms", action="store_true", help="include every packed contribution")
        elif name == "registers":
            _coordinate(host)
            host.add_argument("--warp", type=int, default=0)
            host.add_argument("--lane", type=int, action=_Once)
        else:
            host.add_argument("--output-limit", type=int, default=ReplayLimits().max_outputs)
            host.add_argument("--rtol", type=float, default=0)
            host.add_argument("--atol", type=float, default=0)
            host.add_argument("--equal-nan", action="store_true")
