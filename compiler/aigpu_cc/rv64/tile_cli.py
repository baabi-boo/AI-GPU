# SPDX-License-Identifier: Apache-2.0
"""Command-line policy construction and diagnostics for checked CTA matrix programs."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import re
import sys

from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments
from ..conv import Order as ConvOrder, Policy as ConvPolicy
from ..flash import Policy as FlashPolicy
from ..ir import InvalidIR
from ..ir.codec import encode_json
from ..moe import Policy as ExpertPolicy
from ..norm import Algorithm, Cache as RowCache, Policy as RowPolicy
from ..reference import evaluate, evaluate_node
from ..simt import Rectangle, Staging, WarpPolicy
from ..tile import Order, Policy, Shape, TilePolicy, Traversal
from ..tile.interpreter import ReplayLimits, replay
from ..tile.locality import CacheModel, analyze, compare_orders
from ..tile.routes import ThreadItem, TileRoutes, explain
from ..tile.trace import Addresses, Range, requests
from ..wgmma import Policy as GroupPolicy, Source
from .compare import Tolerance, compare_tensor
from .plan import Plan, Stage, lower


def add_policy(parser):
    group = parser.add_argument_group("cooperative kernels")
    group.add_argument("--moe", action="store_true", help="fuse routed expert projections")
    group.add_argument("--hidden-tile", action=_Once, type=int, help="expert intermediate elements per band")
    group.add_argument("--expert-columns", action=_Once, type=int, help="expert output columns per thread")
    group.add_argument("--token-cache", choices=("stream", "local"), action=_Once)
    group.add_argument("--external-routes", action="store_true", help="retain top-k and softmax as separate stages")
    group.add_argument("--separate-skip", action="store_true", help="keep expert residual outside the contraction")
    group.add_argument("--norm", action="store_true", help="schedule fused row normalization")
    group.add_argument("--row-warps", type=int, action=_Once, help="warps per normalization row")
    group.add_argument("--norm-order", choices=[a.value for a in Algorithm], action=_Once,
                       help="accumulation order and precision")
    group.add_argument("--norm-cache", choices=[c.value for c in RowCache], action=_Once,
                       help="inputs or normalized outputs retained in LMEM")
    group.add_argument("--no-residual-fusion", action="store_true", help="keep adds before normalization")
    group.add_argument("--no-quant-fusion", action="store_true", help="keep separate output quantizers")
    group.add_argument("--shared", action="store_true", help="lower live products to cooperative CTA loops")
    group.add_argument("--wmma", action="store_true", help="use dense eight-lane Vortex WMMA")
    group.add_argument("--wgmma", action="store_true", help="use Vortex WGMMA and local descriptors")
    group.add_argument("--flash", action="store_true", help="stream grouped-query attention in LMEM")
    group.add_argument("--kv-tile", type=int, action=_Once, help="keys per streamed attention panel")
    group.add_argument("--value-registers", type=int, action=_Once, help="output channels per lane")
    group.add_argument("--query-heads", type=int, action=_Once, help="parallel query heads per CTA")
    group.add_argument("--no-flash-fusion", action="store_true",
                       help="only lower explicit attention operations")
    group.add_argument("--acc-registers", type=int, choices=(8, 16, 32), action=_Once,
                       help="WGMMA accumulator FPRs per lane")
    group.add_argument("--a-source", choices=[s.value for s in Source], action=_Once,
                       help="WGMMA A descriptor layout or register operand")
    group.add_argument("--b-layout", choices=("block", "linear"), action=_Once,
                       help="WGMMA B descriptor layout")
    group.add_argument("--fixed-fprs", type=int, action=_Once, help="maximum FPRs bound at WGMMA")
    group.add_argument("--mx", action="store_true", help="use TFR WMMA with two metadata loads per dot_scaled")
    group.add_argument("--sparse", action="store_true", help="schedule two-of-four WMMA for dot_sparse")
    group.add_argument("--conv", action="store_true", help="schedule WMMA for implicit NCHW convolution")
    group.add_argument("--conv-order", choices=[s.value for s in ConvOrder], action=_Once,
                       help="fastest coordinate in the convolution reduction")
    group.add_argument("--warp-shape", action=_Once, metavar="WYxWX", help="CTA dimensions in WMMA warps")
    group.add_argument("--producer-warps", type=int, action=_Once, help="dedicated panel copy warps")
    group.add_argument("--staging", action=_Once, choices=[s.value for s in Staging],
                       help="WMMA operands to pack in CTA-local storage")
    group.add_argument("--tile", action=_Once, metavar="WYxWXxRYxRXxK",
                       help="warp rows, warp columns, register rows, register columns, reduction depth")
    group.add_argument("--tile-order", choices=[o.value for o in Order], action=_Once)
    group.add_argument("--group-rows", type=int, action=_Once, help="rows per group for grouped traversal")
    group.add_argument("--layout-policy", choices=[p.value for p in Policy], action=_Once)
    group.add_argument("--slots", type=int, choices=(1, 2, 3, 4), action=_Once,
                       help="panel ring slots (up to 3 for attention and 4 for WGMMA)")
    group.add_argument("--shared-limit", type=int, action=_Once, help="maximum CTA-local bytes")
    group.add_argument("--min-resident", type=int, action=_Once, help="minimum CTA resource bound per core")
    group.add_argument("--shortlist", type=int, action=_Once, help="maximum layouts to cost in detail")


def policy_options(args) -> dict:
    if sum((args.shared, args.wmma, args.mx, args.wgmma, args.flash, args.norm,
            args.moe, args.sparse, args.conv)) > 1:
        raise InvalidIR("select one of --shared, --wmma, --mx, --wgmma, --flash, --norm, "
                        "--moe, --sparse or --conv")
    if not args.conv and args.conv_order is not None:
        raise InvalidIR("convolution order requires --conv")
    expert = {"hidden_tile": args.hidden_tile, "columns": args.expert_columns}
    if args.token_cache is not None:
        expert["cache_tokens"] = args.token_cache == "local"
    if not args.moe and (args.external_routes or args.separate_skip
                         or any(v is not None for v in expert.values())):
        raise InvalidIR("routed expert options require --moe")
    normalization = {"algorithm": args.norm_order, "cache": args.norm_cache, "warps": args.row_warps}
    if not args.norm and (args.no_residual_fusion or args.no_quant_fusion
                          or any(x is not None for x in normalization.values())):
        raise InvalidIR("row scheduling and normalization options require --norm")
    attention = {"keys": args.kv_tile, "registers": args.value_registers, "heads": args.query_heads}
    if not args.flash and (args.no_flash_fusion or any(x is not None for x in attention.values())):
        raise InvalidIR("attention options require --flash")
    uses_warp = args.wmma or args.mx or args.sparse or args.conv
    if not uses_warp and any(x is not None for x in (args.warp_shape, args.staging)):
        raise InvalidIR("warp shape and staging require --wmma or --mx or --sparse or --conv")
    if args.producer_warps is not None and not (uses_warp or args.wgmma or args.flash):
        raise InvalidIR("producer warps require --wmma, --mx, --wgmma, --sparse, --conv or --flash")
    group = {
        "left": args.a_source,
        "right": args.b_layout,
        "accumulators": args.acc_registers,
        "max_fixed_fprs": args.fixed_fprs,
    }
    if not args.wgmma and any(x is not None for x in group.values()):
        raise InvalidIR("descriptor and register choices require --wgmma")
    options = {
        key: getattr(args, key) for key in ("slots", "shared_limit", "min_resident", "shortlist")
        if getattr(args, key) is not None
    }
    if args.tile_order is not None or args.group_rows is not None:
        rows = 1 if args.group_rows is None else args.group_rows
        if args.group_rows is not None and args.tile_order != "grouped":
            raise InvalidIR("--group-rows requires --tile-order grouped")
        options["traversal"] = Traversal(args.tile_order, rows)
    if args.layout_policy is not None:
        options["layout"] = Policy(args.layout_policy)
    if args.moe:
        if args.tile is not None or set(options)-{"shared_limit", "min_resident"}:
            raise InvalidIR("matrix tile options do not apply to routed experts")
        options.update({k: v for k, v in expert.items() if v is not None})
        return {"moe": ExpertPolicy(**options, fuse_router=not args.external_routes,
                                    fuse_residual=not args.separate_skip)}
    if args.norm:
        if args.tile is not None or set(options)-{"shared_limit", "min_resident"}:
            raise InvalidIR("matrix tile options do not apply to row normalization")
        options.update({k: v for k, v in normalization.items() if v is not None})
        return {"norm": RowPolicy(**options, residual=not args.no_residual_fusion,
                                  quantization=not args.no_quant_fusion)}
    launch = {}
    if uses_warp or args.wgmma or args.flash:
        if args.producer_warps is not None:
            options["producers"] = args.producer_warps
        if args.tile is not None or args.shortlist is not None or args.layout_policy is not None:
            raise InvalidIR("--tile, --shortlist and --layout-policy apply only to --shared")
        if args.wgmma:
            options.update({k: v for k, v in group.items() if v is not None})
            return {"wgmma": GroupPolicy(**options)}
        if args.flash:
            return {"flash": FlashPolicy(**attention, fusion=not args.no_flash_fusion, **options)}
        if args.warp_shape is not None:
            if not re.fullmatch("[0-9]{1,2}x[0-9]{1,2}", args.warp_shape):
                raise InvalidIR("expected --warp-shape WYxWX")
            rectangle = Rectangle(*(int(i) for i in args.warp_shape.split("x")))
            options["rectangle"] = rectangle
            if args.block is None:
                launch["block"] = rectangle.threads + 8 * options.get("producers", 0)
        if args.staging is not None:
            if (args.staging == "direct" and not args.sparse
                    and (args.slots is not None or args.shared_limit is not None)):
                raise InvalidIR("direct WMMA does not use --slots or --shared-limit")
            options["staging"] = args.staging
        if args.conv:
            return {**launch, "conv": ConvPolicy(WarpPolicy(**options), args.conv_order or ConvOrder.SPATIAL)}
        backend = "mx" if args.mx else "sparse" if args.sparse else "wmma"
        return {**launch, backend: WarpPolicy(**options)}
    if args.tile is not None:
        if not re.fullmatch("[0-9]{1,3}(x[0-9]{1,3}){4}", args.tile):
            raise InvalidIR("expected --tile WYxWXxRYxRXxK")
        shape = Shape(*(int(i) for i in args.tile.split("x")))
        options["shape"] = shape
        if args.block is None:
            launch["block"] = shape.threads
        if args.shortlist is not None:
            raise InvalidIR("an explicit --tile disables search, omit --shortlist")
    if args.shared or getattr(args, "cooperative_default", False):
        launch["tiling"] = TilePolicy(**options)
    elif options:
        raise InvalidIR("cooperative options require --shared, --wmma, --mx, --wgmma, --flash, "
                        "--sparse, --norm, --moe or --conv")
    return launch


def _select(plan: Plan, node: str | None) -> Stage:
    products = [stage for stage in plan.stages if stage.tile is not None]
    if node is None:
        if len(products) == 1:
            return products[0]
        names = ", ".join(s.operation.name for s in products)
        raise InvalidIR(f"choose a scheduled --node from {names}")
    for stage in products:
        if stage.operation.name == node:
            return stage
    raise InvalidIR(f"{node!r} is not a scheduled matrix kernel")


def assembly(plan: Plan) -> str:
    text = [stage.tile.assembly() for stage in plan.stages if stage.tile is not None]
    if not text:
        raise InvalidIR("module contains no cooperative matrix kernels")
    return "\n\n".join(text)


def _bases(plan: Plan, stage: Stage) -> Addresses:
    slots = plan.scheduled.plan.storage
    names = (*stage.operation.inputs, stage.operation.name)
    return Addresses.bind(stage.tile, {name: slots[name].offset for name in names})


def _cache(args) -> CacheModel:
    return CacheModel(sets=args.sets, ways=args.ways, line_bytes=args.line_bytes,
                      write_allocate=args.write_allocate)


def _route(stage: Stage, args):
    variables = stage.tile.product.domain.variables[:-1]
    fields = args.point.split(",")
    if len(fields) != len(variables) or any(not t.isascii() or not t.isdecimal() for t in fields):
        raise InvalidIR("expected comma-separated output coordinates for " + ", ".join(variables))
    point = dict(zip(variables, map(int, fields)))
    route = explain(stage.tile, point, start=args.k_start, count=args.k_count)
    _print({"node": stage.operation.name, "point": point, **route.describe()})


def _orders(plan: Plan, stage: Stage, args):
    choices = [Traversal(order) for order in (Order.ROW, Order.COLUMN, Order.SNAKE)]
    for size in args.groups if args.groups is not None else (2, 4, 8):
        choices.append(Traversal(Order.GROUPED, size))
    reports = compare_orders(stage.tile, tuple(choices), model=_cache(args),
                             bases=_bases(plan, stage), max_requests=args.request_limit)
    _print({
        "node": stage.operation.name,
        "ranked_by": ["estimated_read_misses", "line_requests"],
        "candidates": [r.describe() for r in reports],
    })


def _traffic(plan: Plan, stage: Stage, args):
    scope = Range(first=args.first, count=args.count, limit=args.request_limit)
    addresses = _bases(plan, stage)
    if args.analysis == "locality":
        report = analyze(stage.tile, bases=addresses, scope=scope, model=_cache(args),
                         local=not args.global_only)
        _print({"node": stage.operation.name, **report.describe()})
    else:
        stream = requests(stage.tile, bases=addresses, scope=scope, local=not args.global_only)
        for request in stream:
            sys.stdout.buffer.write(encode_json(request.describe()).rstrip(b"\n") + b"\n")


def _replay(plan: Plan, stage: Stage, args):
    """Execute the scheduled operand slice and tile program explicitly on the host."""
    values = _read_arguments(plan.source, args)
    sources = tuple(dict.fromkeys(stage.operation.inputs))
    program = plan.graph.slice(sources)
    operands = evaluate(program, {v.name: values[v.name] for v in program.inputs})
    limits = ReplayLimits(max_work=args.replay_work, max_steps=args.replay_steps,
                          max_outputs=args.replay_outputs)
    actual = replay(stage.tile, operands, limits=limits)
    reference = evaluate_node(stage.operation, tuple(operands[n] for n in stage.operation.inputs))
    comparison = compare_tensor(stage.operation.name, reference, actual.values,
                                Tolerance(args.rtol, args.atol, args.equal_nan))
    result = comparison.describe()
    result["replay_sha256"] = result.pop("device_sha256")
    _print({"execution": "cpu-tile-replay", "traffic": asdict(actual.stats), "comparison": result})
    if not comparison.passed:
        raise ArithmeticError("TileIR CPU replay differs from TensorIR")


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    if args.analysis == "ir":
        print(assembly(plan))
        return
    stage = _select(plan, args.node)
    if args.analysis == "search":
        _print(stage.tile.selection.describe(detailed=True))
    elif args.analysis == "window":
        _print(TileRoutes(stage.tile, args.ordinal).describe(args.step))
    elif args.analysis == "route":
        _route(stage, args)
    elif args.analysis == "item":
        _print(ThreadItem.decode(stage.tile, args.index).describe())
    elif args.analysis == "orders":
        _orders(plan, stage, args)
    elif args.analysis in ("requests", "locality"):
        _traffic(plan, stage, args)
    elif args.analysis == "replay":
        _replay(plan, stage, args)
    else:
        raise InvalidIR("unknown tile diagnostic")


def _memory_options(parser):
    parser.add_argument("--sets", type=int, default=CacheModel().sets)
    parser.add_argument("--ways", type=int, default=CacheModel().ways)
    parser.add_argument("--line-bytes", type=int, default=CacheModel().line_bytes)
    parser.add_argument("--write-allocate", action="store_true")


def add_diagnostics(parser, source_options, options):
    commands = parser.add_subparsers(dest="analysis", required=True)

    def add(name, description):
        cmd = commands.add_parser(name, help=description, allow_abbrev=False)
        source_options(cmd)
        cmd.set_defaults(shared=True, func=_run, make_options=options)
        if name != "ir":
            cmd.add_argument("--node", action=_Once, help="scheduled matrix operation name")
        return cmd

    add("ir", "print checked tile regions for every live matrix product")
    add("search", "show all considered fragments, estimates and rejection reasons")
    window = add("window", "display the clipped iteration domain and byte intervals")
    window.add_argument("--ordinal", type=int, required=True, action=_Once)
    window.add_argument("--step", type=int, default=0)
    route = add("route", "trace an output coordinate to its author and both operand writers")
    route.add_argument("--point", required=True, action=_Once, metavar="BATCH,...,M,N")
    route.add_argument("--k-start", type=int, default=0)
    route.add_argument("--k-count", type=int, action=_Once)
    item = add("item", "list the stores owned by one logical completion item")
    item.add_argument("--index", type=int, required=True, action=_Once)
    for mode, description in (
        ("requests", "stream logical warp requests in JSON Lines format"),
        ("locality", "estimate global line reuse and local bank conflicts"),
        ("orders", "rank traversals with an initially empty analytic cache"),
    ):
        cmd = add(mode, description)
        cmd.add_argument("--request-limit", type=int, default=Range().limit)
        if mode != "requests":
            _memory_options(cmd)
        if mode == "orders":
            cmd.add_argument("--groups", type=int, nargs="+", action=_Once,
                             help="group sizes compared with row, column and snake")
        else:
            cmd.add_argument("--global-only", action="store_true")
            cmd.add_argument("--first", type=int, default=0)
            cmd.add_argument("--count", type=int, action=_Once)
    host = add("replay", "execute a scheduled matrix product on the CPU and compare with TensorIR")
    _input_options(host, bundle=False)
    host.add_argument("--replay-work", type=int, default=ReplayLimits().max_work)
    host.add_argument("--replay-steps", type=int, default=ReplayLimits().max_steps)
    host.add_argument("--replay-outputs", type=int, default=ReplayLimits().max_outputs)
    host.add_argument("--rtol", type=float, default=0.0)
    host.add_argument("--atol", type=float, default=0.0)
    host.add_argument("--equal-nan", action="store_true")
