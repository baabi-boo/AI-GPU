# SPDX-License-Identifier: Apache-2.0
"""Inspect selected scalar kernels, register flow, spills and machine replay."""

from __future__ import annotations

from .. import scalar
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments
from ..ir import InvalidIR
from ..ir.codec import encode_json
from ..passes import CapacityError
from ..reference import Limits
from ..regalloc import ALLOCATORS, ORDERS
from ..simt.replay import ReplayLimits
from ..tile.trace import Range
from .flash_cli import add_limits as add_online, limits as attention_limits
from .flash_verify import replay_scheduled
from .mx_cli import add_limits as add_matrix
from .plan import lower
from .tile_cli import _cache, _memory_options


def add_policy(parser):
    group = parser.add_argument_group("scalar register selection")
    group.add_argument("--scalar-map", action="store_true", help="fuse supported pointwise FP32 operators")
    group.add_argument("--map-registers", type=int, action=_Once, help="available caller-saved FPRs per thread")
    group.add_argument("--map-allocator", choices=("auto", *ALLOCATORS), action=_Once)
    group.add_argument("--map-order", choices=("auto", *ORDERS), action=_Once)
    group.add_argument("--map-min-ops", action=_Once, type=int, help="minimum automatic region size")
    group.add_argument("--map-max-ops", action=_Once, type=int, help="map instruction limit before selection")
    group.add_argument("--map-max-inputs", action=_Once, type=int, help="limit map input pointers")
    group.add_argument("--map-local-bytes", action=_Once, type=int, help="per-CTA local spill capacity")
    group.add_argument("--no-map-peepholes", action="store_true", help="keep every source operation")
    group.add_argument("--explicit-maps", action="store_true", help="only use explicit scalar_map operations")


def policy(args):
    fields = {
        "registers": args.map_registers,
        "algorithm": args.map_allocator,
        "order": args.map_order,
        "min_ops": args.map_min_ops,
        "max_ops": args.map_max_ops,
        "max_inputs": args.map_max_inputs,
        "max_local_bytes": args.map_local_bytes,
    }
    specified = {k: v for k, v in fields.items() if v is not None}
    if not args.scalar_map:
        if specified or args.explicit_maps or args.no_map_peepholes:
            raise InvalidIR("scalar allocation switches require --scalar-map")
        return None
    if args.explicit_maps and args.map_min_ops is not None:
        raise InvalidIR("--map-min-ops only affects automatic scalar fusion")
    if args.map_max_ops == 1 and args.map_min_ops is None:
        specified["min_ops"] = 1
    return scalar.Policy(**specified, peephole=not args.no_map_peepholes, fusion=not args.explicit_maps)


def _listing(stage):
    program = stage.maps
    winner = program.search.candidates[program.search.selected]
    alloc = winner.allocation
    yield f"map @{stage.operation.name}({', '.join(stage.operation.inputs)})"
    yield (f"  order={winner.order} allocator={alloc.algorithm} peak={alloc.live.peak} "
           f"used={alloc.cost.registers_used} spill_slots={alloc.cost.slots}")
    for i, (action, word) in enumerate(zip(alloc.actions, program.words, strict=True)):
        yield f"  {i:03d}  {word.text:30}  # {action.kind} v{action.value}"


def assembly(plan):
    lines = ["\n".join(_listing(s)) for s in plan.stages if s.maps]
    if not lines:
        raise InvalidIR("no scalar register programs")
    return "\n\n".join(lines)


def _node(args, plan):
    stages = {s.operation.name: s for s in plan.stages if s.maps}
    if args.node is None and len(stages) == 1:
        return next(iter(stages.values()))
    if args.node not in stages:
        raise InvalidIR("choose a scheduled scalar --node from "+", ".join(stages))
    return stages[args.node]


def _traffic(args, plan, stage):
    node = stage.operation
    slots = plan.scheduled.plan.storage
    bases = scalar.Addresses.bind(stage.maps, {key: slots[key].offset for key in (*node.inputs, node.name)})
    scope = Range(args.first, args.count, args.request_limit)
    options = dict(bases=bases, scope=scope, local=not args.global_only)
    if args.analysis == "locality":
        record = scalar.analyze(stage.maps, model=_cache(args), **options).describe()
        _print({"node": node.name, **record})
        return
    for request in scalar.requests(stage.maps, **options):
        word = stage.maps.words[request.step]
        record = {**request.describe(), "base": word.address, "asm": word.text}
        print(encode_json(record).decode("ascii").rstrip())


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    if args.analysis == "ir":
        print(assembly(plan))
        return
    if args.analysis == "simulate":
        if plan.scheduled.plan.nbytes > args.arena_limit:
            raise CapacityError("scalar replay arena exceeds the host limit")
        data = _read_arguments(plan.source, args)
        limits = Limits(args.max_elements, args.replay_work, args.max_attention_scores)
        result = replay_scheduled(plan, data, limits=limits, online_limits=attention_limits(args),
                                  matrix_limits=ReplayLimits(args.matrix_limit, args.output_limit))
        _print(result.describe())
        return
    stage = _node(args, plan)
    program = stage.maps
    if args.analysis == "capture":
        if plan.scheduled.plan.nbytes > args.arena_limit:
            raise CapacityError("scalar replay arena exceeds the host limit")
        data = _read_arguments(plan.source, args)
        prefix = replay_scheduled(plan, data, operands=stage)
        inputs = tuple(prefix.outputs[s] for s in stage.operation.inputs)
        result = scalar.replay(program, inputs, watch=args.item)
        _print({"node": stage.operation.name, "prefix": prefix.describe(), "trace": result.trace.describe(),
                "output_sha256": result.output.digest(), "machine": result.receipt.describe()})
    elif args.analysis == "allocation":
        _print(program.describe(detail=True))
    elif args.analysis == "sweep":
        _print(scalar.sweep(program, args.counts).describe())
    elif args.analysis in ("requests", "locality"):
        _traffic(args, plan, stage)
    else:
        raise InvalidIR("unknown scalar diagnostic")


def add_diagnostics(root, source_options, options):
    commands = root.add_subparsers(dest="analysis", required=True)

    def add(name, text):
        cmd = commands.add_parser(name, allow_abbrev=False, help=text)
        source_options(cmd)
        cmd.set_defaults(scalar_map=True, make_options=options, func=_run)
        if name not in ("ir", "simulate"):
            cmd.add_argument("--node", action=_Once, help="scalar operation name in the scheduled graph")
        return cmd

    add("ir", "print symbolic assembler and virtual values for selected maps")
    add("allocation", "dump interference, allocation search, edits and selected encodings")
    sweep = add("sweep", "compare resource and transfer costs at several register ceilings")
    sweep.add_argument("--counts", nargs="+", type=int, action=_Once)
    capture = add("capture", "trace one item, using default replay limits for the prefix and the map")
    _input_options(capture, bundle=False)
    capture.add_argument("--item", type=int, required=True, action=_Once)
    replay = add("simulate", "replay a full scheduled graph with selected machine words")
    _input_options(replay, bundle=False)
    add_matrix(replay)
    add_online(replay)
    replay.add_argument("--max-elements", type=int, default=Limits().max_elements)
    replay.add_argument("--max-attention-scores", type=int, default=Limits().max_attention_scores)
    replay.add_argument("--replay-work", type=int, default=Limits().max_work)
    for name in ("requests", "locality"):
        cmd = add(name, "inspect global and local memory activity by logical warp ordinal")
        cmd.add_argument("--first", type=int, default=0, help="first group of eight items")
        cmd.add_argument("--count", type=int, action=_Once, help="number of groups")
        cmd.add_argument("--global-only", action="store_true")
        cmd.add_argument("--request-limit", type=int, default=Range().limit)
        if name == "locality":
            _memory_options(cmd)
