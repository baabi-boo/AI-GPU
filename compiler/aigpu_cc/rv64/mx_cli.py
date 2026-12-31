# SPDX-License-Identifier: Apache-2.0
"""Inspect TFR packing, instruction bundles, localized arithmetic and replay evidence."""

from __future__ import annotations

from dataclasses import asdict
import re
import sys

from .. import mx
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments
from ..ir import InvalidIR
from ..ir.codec import encode_json
from ..ir.types import integer
from ..reference import evaluate_node
from ..rv64x.matrix import Role
from ..simt.replay import ReplayLimits
from ..tile.trace import Range
from .compare import Tolerance, compare_tensor
from .mx_verify import mx_operands, replay_mx
from .plan import Plan, Stage, lower
from .tile_cli import _cache, _memory_options


def assembly(plan: Plan):
    products = [mx.listing(stage.mx) for stage in plan.stages if stage.mx is not None]
    if not products:
        raise InvalidIR("module contains no MX WMMA kernels")
    return "\n\n".join(products)


def _word(value):
    if not re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,8}", value):
        raise InvalidIR("expected at most eight hexadecimal digits")
    return int(value, 16)


def _decode(args):
    if args.format:
        words = (mx.Instruction(args.format).word,)
    else:
        words = tuple(map(_word, args.words))
    _print(mx.decode(words, expansion=args.expand))


def _arithmetic(args):
    instruction = mx.Instruction(args.format)
    left = tuple(map(_word, args.left))
    right = tuple(map(_word, args.right))
    scales = tuple(map(_word, args.scales))
    previous = _word(args.prior)
    reduction = mx.fedp(instruction, left, right, *scales, accumulator=previous)
    _print({
        "execution": "cpu-tfr-micro-op",
        "instruction": instruction.describe(),
        "left": left,
        "right": right,
        "scales": scales,
        "prior": previous,
        "reduction": reduction.describe(),
    })


def _stage(plan: Plan, name: str | None):
    stages = [item for item in plan.stages if item.mx is not None]
    if name is None and len(stages) == 1:
        return stages[0]
    for stage in stages:
        if stage.operation.name == name:
            return stage
    raise InvalidIR("choose an MX --node from " + ", ".join(item.operation.name for item in stages))


def _index(stage: Stage, args):
    fields = args.point.split(",")
    problem = stage.mx.product
    if len(fields) != len(problem.batch)+2 or any(not re.fullmatch("[0-9]{1,10}", part) for part in fields):
        expected = ",".join((*problem.batch_axes, "m", "n"))
        raise InvalidIR(f"expected complete MX output coordinates {expected}")
    return tuple(map(int, fields))


def _traffic(plan: Plan, stage: Stage, args):
    program = stage.mx
    positions = {name: slot.offset for name, slot in plan.scheduled.plan.storage.items()}
    bases = mx.Addresses.bind(program, positions)
    scope = Range(first=args.first, count=args.count, limit=args.request_limit)
    if args.analysis == "locality":
        record = mx.analyze(program, bases=bases, scope=scope, local=not args.global_only, model=_cache(args))
        _print({"node": stage.operation.name, **record.describe()})
        return
    for request in mx.requests(program, bases=bases, scope=scope, local=not args.global_only):
        sys.stdout.buffer.write(encode_json(request.describe()).rstrip(b"\n") + b"\n")


def _window(stage: Stage, args):
    program = stage.mx
    window = mx.Window(program, args.ordinal, args.step)
    if args.analysis == "local":
        transfer = window.local(args.byte)
        _print(asdict(transfer))
    elif args.analysis == "source":
        value = window.register(Role(args.role), args.warp, args.lane, args.fpr)
        _print(asdict(value))
    elif args.analysis == "pack":
        value = window.copy(Role(args.role), args.word)
        _print(asdict(value))
    else:
        storage = program.storage
        groups = []
        for warp in storage.workers.consumers.warps:
            groups.append({
                "warp": warp,
                "region": asdict(program.grid.warp(window.tile, warp)),
                "a_scale_base": storage.metadata(Role.A, window.step, warp),
                "b_scale_base": storage.metadata(Role.B, window.step, warp),
            })
        _print({
            "node": stage.operation.name,
            "tile": asdict(window.area),
            "batch": window.batch,
            "step": window.step,
            "slot": window.step % storage.slots,
            "k_base": program.grid.depth.start(window.step),
            "active_k": program.grid.depth.valid(window.step),
            "consumers": groups,
            "assignment": storage.assignment.describe(),
        })


def _prefix(plan: Plan, stage: Stage, args, limits: ReplayLimits):
    inputs = _read_arguments(plan.source, args)
    prior = mx_operands(plan, inputs, stage, replay_limits=limits)
    grid = stage.mx.grid
    if args.analysis == "registers":
        integer(args.step, "MX K step", 0, grid.depth.count-1)
        integer(args.warp, "MX consumer warp", 0, grid.rectangle.warps-1)
        prior.reserve(limits, instructions=args.step*grid.rectangle.warps + args.warp + 1, outputs=0)
    elif args.analysis == "dot":
        owner = grid.owner(_index(stage, args))
        count = (grid.depth.count-1) * grid.rectangle.warps + owner.warp + 1
        prior.reserve(limits, instructions=count, outputs=0)
    elif args.analysis == "replay":
        prior.reserve(limits, instructions=grid.issued, outputs=stage.mx.cost.outputs)
    return prior


def _replay(plan: Plan, stage: Stage, args):
    program = stage.mx
    limits = ReplayLimits(max_matrix=args.matrix_limit, max_outputs=args.output_limit)
    prior = _prefix(plan, stage, args, limits)
    if args.analysis == "preflight":
        report = mx.preflight(program, prior.outputs)
        if args.require_valid:
            report.require()
        _print({"node": stage.operation.name, "execution": "cpu-mx-input-scan",
                "producer_matrices": prior.issued, **report.describe()})
        return
    result = {
        "node": stage.operation.name,
        "execution": "cpu-mx-schedule-replay",
        "producer_matrices": prior.issued,
        "producer_mx_elements": prior.stored,
    }
    if args.analysis == "registers":
        snapshot = mx.capture(program, prior.outputs, tile=args.ordinal, step=args.step, warp=args.warp, limits=limits)
        _print({**result, **snapshot.describe(args.lane)})
        return
    if args.analysis == "dot":
        accumulation = mx.inspect_dot(program, prior.outputs, _index(stage, args), limit=args.term_limit, limits=limits)
        _print({**result, **accumulation.describe(detailed=args.terms)})
        return
    physical = mx.replay(program, prior.outputs, limits=limits)
    reference = evaluate_node(stage.operation, tuple(prior.outputs[name] for name in stage.operation.inputs))
    comparison = compare_tensor(stage.operation.name, reference, physical.output, Tolerance(args.rtol, args.atol))
    fields = comparison.describe()
    fields["replay_sha256"] = fields.pop("device_sha256")
    _print({**result, "reference": "scalar-fp32-same-operands", "comparison": fields,
            "traffic": physical.receipt.describe()})
    if not comparison.passed:
        raise ArithmeticError("MX TFR replay differs from scalar FP32 beyond tolerance")


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    if args.analysis == "ir":
        print(assembly(plan))
        return
    if args.analysis in ("simulate", "dot", "registers", "replay", "preflight"):
        if plan.scheduled.plan.nbytes > args.arena_limit:
            raise InvalidIR("compiled arena exceeds the requested host limit")
        if args.analysis == "simulate":
            limits = ReplayLimits(args.matrix_limit, args.output_limit)
            operands = _read_arguments(plan.source, args)
            _print(replay_mx(plan, operands, replay_limits=limits).describe())
            return
    stage = _stage(plan, args.node)
    program = stage.mx
    if args.analysis == "search":
        _print({"node": stage.operation.name, "cost": program.cost.describe(),
                "trials": [asdict(trial) for trial in program.trials],
                "selected": program.grid.describe(), "storage": program.storage.describe()})
    elif args.analysis == "balance":
        _print({"node": stage.operation.name, **mx.balance(program).describe()})
    elif args.analysis == "item":
        _print(mx.Task.decode(program, args.index).describe())
    elif args.analysis == "events":
        integer(args.count, "MX diagnostic step count", 1, 1024)
        events = program.pipeline.events(args.step, args.count)
        _print({"pipeline": program.pipeline.describe(), "events": [event.describe() for event in events]})
    elif args.analysis == "route":
        _print(mx.explain(program, _index(stage, args), args.k).describe())
    elif args.analysis in ("locality", "requests"):
        _traffic(plan, stage, args)
    elif args.analysis in ("pack", "window", "source", "local"):
        _window(stage, args)
    elif args.analysis in ("registers", "dot", "replay", "preflight"):
        _replay(plan, stage, args)
    else:
        raise InvalidIR("unknown MX inspection mode")


def _position(parser):
    parser.add_argument("--ordinal", type=int, default=0, help="logical output tile")
    parser.add_argument("--step", type=int, default=0, help="K tile ordinal")


def add_limits(parser):
    parser.add_argument("--matrix-limit", type=int, default=ReplayLimits().max_matrix,
                        help="aggregate replay instruction cap including ancestors")
    parser.add_argument("--output-limit", type=int, default=ReplayLimits().max_outputs,
                        help="maximum elements in replayed TFR result tensors")


def add_diagnostics(root, source_options, options):
    commands = root.add_subparsers(dest="analysis", required=True)
    formats = tuple(mx.Instruction.from_code(code).format.value for code in range(8, 12))
    decode = commands.add_parser("decode", allow_abbrev=False, help="decode an MX instruction or linked bundle")
    decode.set_defaults(func=_decode)
    select = decode.add_mutually_exclusive_group(required=True)
    select.add_argument("--words", nargs="+", action=_Once, help="one word or three in execution order, hex")
    select.add_argument("--format", choices=formats, action=_Once)
    decode.add_argument("--expand", action="store_true", help="include all micro-op lane sources")
    micro = commands.add_parser("fedp", allow_abbrev=False, help="trace one raw TFR reduction, all words hex")
    micro.set_defaults(func=_arithmetic)
    micro.add_argument("--format", choices=formats, required=True, action=_Once)
    for key in ("left", "right", "scales"):
        micro.add_argument(f"--{key}", nargs=2, required=True, action=_Once)
    micro.add_argument("--prior", default="0", help="raw FP32 accumulator word")

    def add(name, help_text):
        cmd = commands.add_parser(name, help=help_text, allow_abbrev=False)
        source_options(cmd)
        cmd.set_defaults(mx=True, func=_run, make_options=options)
        if name not in ("ir", "simulate"):
            cmd.add_argument("--node", action=_Once, help="scheduled scaled product")
        return cmd

    add("ir", "list the scaled warp program")
    add("search", "inspect trial scores, rejection reasons and the selected layout")
    add("balance", "compute per-warp traffic over the full grid")
    add("item", "resolve a completion item").add_argument("--index", type=int, required=True, action=_Once)
    events = add("events", "expand a bounded interval of pipeline iterations")
    events.add_argument("--step", type=int, default=0)
    events.add_argument("--count", type=int, default=1)
    route = add("route", "trace an output and K coordinate through metadata and FPRs")
    route.add_argument("--point", required=True, action=_Once, metavar="BATCH,...,M,N")
    route.add_argument("--k", type=int, required=True, action=_Once)

    _position(add("window", "show tile masks, active K and scale addresses"))
    local = add("local", "find the pack responsible for a CTA-local byte")
    _position(local)
    local.add_argument("--byte", type=int, required=True, action=_Once)
    for name, message in (
        ("pack", "inspect a cooperative copy ordinal"),
        ("source", "trace one register to its source word and scale"),
    ):
        command = add(name, message)
        _position(command)
        command.add_argument("--role", choices=("left", "right"), required=True, action=_Once)
        if name == "pack":
            command.add_argument("--word", type=int, required=True, action=_Once)
        else:
            command.add_argument("--warp", type=int, default=0)
            command.add_argument("--lane", type=int, required=True, action=_Once)
            command.add_argument("--fpr", type=int, required=True, action=_Once)

    for name, message in (
        ("locality", "estimate line reuse and local bank grants"),
        ("requests", "stream logical warp requests including scale reads"),
    ):
        command = add(name, message)
        command.add_argument("--first", type=int, default=0)
        command.add_argument("--count", type=int, action=_Once)
        command.add_argument("--request-limit", type=int, default=Range().limit)
        command.add_argument("--global-only", action="store_true")
        if name == "locality":
            _memory_options(command)
    for name, message in (
        ("simulate", "replay all scheduled MX stages and report digests"),
        ("preflight", "scan packed inputs and locate unsupported codes"),
        ("registers", "capture input FPRs, metadata and accumulators on the host"),
        ("replay", "compare an MX replay and scalar FP32 at the same inputs"),
        ("dot", "decompose errors at every accumulator boundary"),
    ):
        command = add(name, message)
        _input_options(command, bundle=False)
        add_limits(command)
        if name == "preflight":
            command.add_argument("--require-valid", action="store_true", help="reject malformed sources")
        elif name == "dot":
            command.add_argument("--point", required=True, action=_Once, metavar="BATCH,...,M,N")
            command.add_argument("--term-limit", type=int, default=4096)
            command.add_argument("--terms", action="store_true", help="include each rounding boundary")
        elif name == "registers":
            _position(command)
            command.add_argument("--warp", type=int, default=0)
            command.add_argument("--lane", type=int, action=_Once)
        elif name == "replay":
            command.add_argument("--rtol", type=float, default=0)
            command.add_argument("--atol", type=float, default=0)
