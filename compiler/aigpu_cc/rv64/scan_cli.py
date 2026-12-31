# SPDX-License-Identifier: Apache-2.0
"""Inspect, trace and select prefix schedules in a TensorIR graph."""

from __future__ import annotations

from dataclasses import asdict

from .. import scan
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments
from ..ir import InvalidIR
from ..ir.codec import encode_json
from ..passes import CapacityError
from ..reference import Limits
from ..tile.trace import Range
from .flash_verify import replay_scheduled
from .plan import lower
from .tile_cli import _cache, _memory_options


def add_policy(parser):
    group = parser.add_argument_group("cooperative prefix scans")
    group.add_argument("--scan", action="store_true", help="schedule lane prefix networks")
    group.add_argument("--scan-chunk", type=int, action=_Once, help="serial samples per lane")
    group.add_argument("--scan-wide", action="store_true", help="preserve FP64 carries between packets")
    group.add_argument("--scan-min-width", type=int, action=_Once, help="exclude shorter rows")


def policy(args):
    options = {"chunk": args.scan_chunk, "min_width": args.scan_min_width}
    chosen = {k: v for k, v in options.items() if v is not None}
    if not args.scan:
        if args.scan_wide or chosen:
            raise InvalidIR("prefix scheduling controls require --scan")
        return None
    return scan.Policy(wide=args.scan_wide, **chosen)


def _listing(stage):
    s, p = stage.scan, stage.scan.problem
    g = s.grid
    direction = "reverse" if p.reverse else "forward"
    output = "exclusive" if p.exclusive else "inclusive"
    yield f"scan @{p.operation.name}({', '.join(p.operation.inputs)}) {s.precision} {direction} {output}"
    yield f"  block={g.block_size} grid={g.blocks} tiles={g.tiles} rows={p.rows} row_warps=1"
    initial = "load.seed" if p.seeded else "zero"
    yield f"  carry = {initial} free_shape={p.batch}"
    yield f"  wave count={g.waves} axis={p.axis} extent={p.width} stride={g.stride}"
    yield f"    packet chunk={g.chunk} resets={p.segmented}"
    for d in scan.DISTANCES:
        yield f"    prefix.join shift_up={d} words={s.words+int(p.segmented)}"
    yield f"    packet.replay predecessor=shift_up:1 merge=carry store={output}"
    yield f"    carry = shuffle_index last_live_lane final={g.producer(g.waves-1)}"
    yield f"  lane_exchanges={s.cost.shifts+s.cost.broadcasts} work={s.cost.work}"


def assembly(plan):
    parts = ["\n".join(_listing(s)) for s in plan.stages if s.scan]
    if not parts:
        raise InvalidIR("no cooperative prefix scans")
    return "\n\n".join(parts)


def _stage(args, plan):
    choices = {s.operation.name: s for s in plan.stages if s.scan}
    if args.node is None and len(choices) == 1:
        return next(iter(choices.values()))
    if args.node not in choices:
        raise InvalidIR("choose a scan --node from "+", ".join(choices))
    return choices[args.node]


def _inputs(args, plan):
    if plan.scheduled.plan.nbytes > args.arena_limit:
        raise CapacityError("scan replay exceeds the requested arena limit")
    return _read_arguments(plan.source, args)


def _traffic(args, plan, stage):
    slots = plan.scheduled.plan.storage
    node = stage.operation
    positions = [slots[n].offset for n in node.inputs]
    bases = scan.Addresses(positions[0], slots[node.name].offset, *positions[1:])
    bounds = Range(args.first, args.count, args.request_limit)
    if args.analysis == "requests":
        for item in scan.requests(stage.scan, bases=bases, scope=bounds):
            print(encode_json(item.describe()).decode("ascii").rstrip())
    else:
        report = scan.analyze(stage.scan, bases=bases, scope=bounds, model=_cache(args))
        _print({"node": node.name, **report.describe()})


def _study(args, plan, stage):
    prog = stage.scan
    p = prog.problem
    prefix = replay_scheduled(plan, _inputs(args, plan), operands=stage)
    values = tuple(prefix.outputs[k] for k in p.operation.inputs)
    data = {"prefix": prefix.describe(), "node": stage.operation.name}
    if args.analysis == "capture":
        watch = scan.Watch(args.row, args.wave)
        result = scan.replay(prog, values, watch=watch, packet_cells=args.packet_cells)
        _print({**data, "receipt": asdict(result.receipt), "wave": result.trace.describe()})
    elif args.analysis == "exact":
        exact = scan.exact_prefix(p, values, args.row, args.step, max_elements=args.element_limit)
        _print({**data, "exact": asdict(exact)})
    else:
        targets = scan.Targets(args.ulps, args.signed_zero, not args.allow_infinity)
        if args.analysis == "compare":
            output = scan.replay(prog, values).output
            check = scan.compare(p, values, output, targets=targets, max_elements=args.element_limit)
            _print({**data, "targets": asdict(targets), "output_sha256": output.digest(), **check.describe()})
            return
        if args.chunks is not None and args.scan_chunk is not None:
            raise InvalidIR("choose either --chunks or --scan-chunk")
        if args.precision is not None and args.scan_wide:
            raise InvalidIR("choose either --precision or --scan-wide")
        chunks = (args.scan_chunk,) if args.scan_chunk is not None else tuple(args.chunks or (1, 2, 4, 8))
        precision = "fp64" if args.scan_wide else args.precision or "both"
        limits = Limits(max_elements=args.element_limit, max_work=args.study_work)
        remaining = plan.options.max_work-plan.work+stage.work
        result = scan.calibrate(prog, values, chunks=chunks, precision=precision, targets=targets,
                                limits=limits, max_device_work=remaining)
        _print({**data, **result.describe()})


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    if args.analysis == "ir":
        print(assembly(plan))
        return
    if args.analysis == "simulate":
        _print(replay_scheduled(plan, _inputs(args, plan)).describe())
        return
    stage = _stage(args, plan)
    program = stage.scan
    if args.analysis == "plan":
        _print(program.describe())
    elif args.analysis == "route":
        _print(program.grid.route(tuple(args.index)).describe())
    elif args.analysis == "task":
        _print(program.grid.task(args.item).describe())
    elif args.analysis in ("requests", "locality"):
        _traffic(args, plan, stage)
    else:
        _study(args, plan, stage)


def add_diagnostics(parser, source_options, options):
    commands = parser.add_subparsers(dest="analysis", required=True)

    def add(name, description):
        cmd = commands.add_parser(name, allow_abbrev=False, help=description)
        source_options(cmd)
        cmd.set_defaults(scan=True, make_options=options, func=_run)
        if name not in ("ir", "simulate"):
            cmd.add_argument("--node", action=_Once, help="select a scheduled scan")
        if name in ("simulate", "capture", "exact", "compare", "calibrate"):
            _input_options(cmd, bundle=False)
        return cmd

    add("ir", "print scheduled prefix networks")
    add("plan", "inspect waves, precision and work")
    add("simulate", "replay the whole scheduled graph")
    route = add("route", "locate one sample within a wave and the physical operands")
    route.add_argument("--index", type=int, nargs="+", required=True, action=_Once)
    task = add("task", "expand a worker completion item")
    task.add_argument("--item", type=int, required=True, action=_Once)
    for name in ("requests", "locality"):
        command = add(name, "analyze warp memory traffic before instruction selection")
        command.add_argument("--first", type=int, default=0)
        command.add_argument("--count", type=int, action=_Once)
        command.add_argument("--request-limit", type=int, default=Range().limit)
        if name == "locality":
            _memory_options(command)
    case = add("capture", "observe packet state and exchanges within one wave")
    case.add_argument("--row", type=int, action=_Once, required=True)
    case.add_argument("--wave", type=int, default=0, help="zero-based wave")
    case.add_argument("--packet-cells", type=int, default=65536)
    exact = add("exact", "derive one exact finite sum before rounding")
    exact.add_argument("--row", type=int, action=_Once, required=True)
    exact.add_argument("--step", type=int, action=_Once, required=True)
    compare = add("compare", "check every scheduled result against exact prefix rounding")
    study = add("calibrate", "find an eligible scan schedule on one operand snapshot")
    for cmd in (exact, compare, study):
        cmd.add_argument("--element-limit", type=int, default=1 << 20)
    for cmd in (compare, study):
        cmd.add_argument("--ulps", type=int, default=0)
        cmd.add_argument("--signed-zero", action="store_true")
        cmd.add_argument("--allow-infinity", action="store_true")
    study.add_argument("--chunks", type=int, nargs="+", action=_Once)
    study.add_argument("--precision", choices=("fp32", "fp64", "both"), action=_Once)
    study.add_argument("--study-work", type=int, default=100_000_000)
