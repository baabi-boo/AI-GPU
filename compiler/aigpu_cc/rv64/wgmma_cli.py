# SPDX-License-Identifier: Apache-2.0
"""Inspect WGMMA register use, LMEM descriptors, schedules and bounded arithmetic traces."""

from __future__ import annotations

from dataclasses import asdict
import sys

from .. import wgmma
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments
from ..ir import InvalidIR
from ..ir.codec import encode_json
from ..ir.types import integer
from ..reference import evaluate_node
from ..rv64x import MatrixType, Role, dot
from ..tile.trace import Addresses, Range
from .compare import Tolerance, compare_tensor
from .issue_cli import add_commands as issue_commands, add_export, record_capture
from .mx_cli import _position, _word, add_limits
from .mx_verify import replay_tfr, tfr_operands
from .plan import Plan, Stage, lower
from .tile_cli import _cache, _memory_options


def assembly(plan: Plan):
    text = [wgmma.listing(stage.wgmma) for stage in plan.stages if stage.wgmma is not None]
    if not text:
        raise InvalidIR("module contains no WGMMA stages")
    return "\n\n".join(text)


def _decode(args):
    if args.word is not None:
        if args.acc_registers is not None or args.rs:
            raise InvalidIR("register count and --rs apply only to --format")
        word = _word(args.word)
    else:
        instruction = wgmma.Instruction(MatrixType(args.format), args.acc_registers or 8, args.rs)
        word = instruction.word
    _print(wgmma.disassemble(word, expansion=args.expand))


def _descriptor(args):
    if args.word is not None:
        if args.pitch is not None:
            raise InvalidIR("--pitch requires --offset")
        desc = wgmma.Descriptor.decode(_word(args.word))
    else:
        desc = wgmma.Descriptor(args.offset, 0 if args.pitch is None else args.pitch)
    if args.byte is not None:
        line, group, part = desc.locate(args.byte, args.lines)
        _print({**desc.describe(), "line": line, "group": group, "byte_in_word": part})
    else:
        table = [[desc.address(line, i, args.lines) for i in range(4)] for line in range(args.lines)]
        _print({**desc.describe(), "line_word_addresses": table})


def _fedp(args):
    result = dot(MatrixType(args.format), tuple(map(_word, args.left)),
                 tuple(map(_word, args.right)), _word(args.prior))
    _print({"execution": "cpu-tfr-micro-op", **result.describe()})


def _stage(plan: Plan, node: str | None):
    stages = [stage for stage in plan.stages if stage.wgmma]
    if node is None and len(stages) == 1:
        return stages[0]
    for stage in stages:
        if stage.operation.name == node:
            return stage
    raise InvalidIR("choose a WGMMA --node from " + ", ".join(s.operation.name for s in stages))


def _point(stage: Stage, args):
    axes = stage.wgmma.product.domain.variables[:-1]
    fields = args.point.split(",")
    if len(fields) != len(axes) or any(not x.isascii() or not x.isdecimal() for x in fields):
        raise InvalidIR("expected WGMMA output coordinates " + ",".join(axes))
    return dict(zip(axes, map(int, fields), strict=True))


def _window(program: wgmma.Program, args):
    grid = program.grid
    window = grid.window(args.ordinal)
    if args.analysis == "window":
        depth = grid.depth.start(args.step)
        domain = grid.product.window(window.batch, window.row, window.column, depth,
                                     window.height, window.width, grid.depth.valid(args.step))
        _print({
            "tile": asdict(window), "step": args.step, "domain": domain.describe(),
            "stripes": [asdict(grid.stripe(window.ordinal, w)) for w in range(grid.consumers)],
            "footprint": asdict(program.product.footprint(domain)),
            "addresses": {k: asdict(v) for k, v in program.product.address_envelopes(domain).items()},
            "slot": args.step % program.storage.slots,
        })
    else:
        index = integer(args.micro_op, "WGMMA micro-op", 0, 2*grid.width-1)
        op = program.instruction.micro_ops()[index]
        word = wgmma.source(program, Role(args.role), args.ordinal, args.step, args.warp, op,
                            args.lane, args.word)
        _print({"micro_op": op.describe(), **word.describe()})


def _traffic(plan: Plan, stage: Stage, args):
    positions = plan.scheduled.plan.storage
    bases = Addresses.bind(stage.wgmma, {n: slot.offset for n, slot in positions.items()})
    scope = Range(args.first, args.count, args.request_limit)
    if args.analysis == "locality":
        analysis = wgmma.analyze(stage.wgmma, scope=scope, bases=bases, model=_cache(args),
                                 local=not args.global_only)
        _print(analysis.describe())
    else:
        stream = wgmma.requests(stage.wgmma, scope=scope, bases=bases, local=not args.global_only)
        for request in stream:
            sys.stdout.buffer.write(encode_json(request.describe()).rstrip(b"\n") + b"\n")


def _replay(plan: Plan, args):
    if plan.scheduled.plan.nbytes > args.arena_limit:
        raise InvalidIR("compiled arena exceeds the requested host limit")
    inputs = _read_arguments(plan.source, args)
    limits = wgmma.ReplayLimits(args.matrix_limit, args.output_limit)
    if args.analysis == "simulate":
        _print(replay_tfr(plan, inputs, replay_limits=limits).describe())
        return
    stage = _stage(plan, args.node)
    program = stage.wgmma
    grid = program.grid
    prior = tfr_operands(plan, inputs, stage, replay_limits=limits)
    base = {
        "node": stage.operation.name,
        "execution": "cpu-wgmma-tfr-replay",
        "producer_instructions": prior.issued,
        "producer_elements": prior.stored,
    }
    if args.analysis == "registers":
        step = integer(args.step, "WGMMA step", 0, grid.depth.count-1)
        warp = integer(args.warp, "WGMMA consumer", 0, grid.consumers-1)
        prior.reserve(limits, instructions=step*grid.consumers+warp+1, outputs=0)
        capture = wgmma.capture(program, prior.outputs, tile=args.ordinal, step=step, warp=warp, limits=limits)
        _print({**base, **record_capture(args, capture)})
        return
    if args.analysis == "dot":
        point = _point(stage, args)
        owner = grid.owner(point)
        count = (grid.depth.count-1)*grid.consumers + owner.warp+1
        prior.reserve(limits, instructions=count, outputs=0)
        result = wgmma.inspect_dot(program, prior.outputs, point, limit=args.term_limit, limits=limits)
        _print({**base, **result.describe(detailed=args.terms)})
        return
    prior.reserve(limits, instructions=grid.issues, outputs=stage.operation.type.numel)
    result = wgmma.replay(program, prior.outputs, limits=limits)
    expected = evaluate_node(stage.operation, tuple(prior.outputs[key] for key in stage.operation.inputs))
    comparison = compare_tensor(stage.operation.name, expected, result.output,
                                Tolerance(args.rtol, args.atol, args.equal_nan))
    fields = comparison.describe()
    fields["replay_sha256"] = fields.pop("device_sha256")
    _print({**base, "comparison": fields, "traffic": asdict(result.traffic)})
    if not comparison.passed:
        raise ArithmeticError("WGMMA replay differs from TensorIR beyond tolerance")


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    if args.analysis == "ir":
        print(assembly(plan))
        return
    if args.analysis in ("simulate", "registers", "dot", "replay"):
        _replay(plan, args)
        return
    stage = _stage(plan, args.node)
    program = stage.wgmma
    if args.analysis == "search":
        _print(program.describe())
    elif args.analysis == "balance":
        _print({"node": stage.operation.name, **wgmma.balance(program).describe()})
    elif args.analysis == "item":
        _print(program.grid.task(args.index).describe())
    elif args.analysis == "events":
        integer(args.count, "WGMMA event iteration count", 1, 1024)
        events = program.pipeline.events(args.step, args.count)
        _print({"pipeline": program.pipeline.describe(), "events": [event.describe() for event in events]})
    elif args.analysis == "route":
        _print(wgmma.explain(program, _point(stage, args), start=args.k_start,
                             count=args.k_count, limit=args.term_limit).describe())
    elif args.analysis == "local":
        _print(wgmma.local(program, args.byte).describe())
    elif args.analysis == "refills":
        stream = wgmma.Fetch(program.storage, args.step, args.warp, args.local_origin)
        stream.verify()
        _print({"refills": [item.describe() for item in stream.stream()]})
    elif args.analysis in ("requests", "locality"):
        _traffic(plan, stage, args)
    elif args.analysis in ("window", "source"):
        _window(program, args)
    else:
        raise InvalidIR("unknown WGMMA inspection mode")


def _raw(commands):
    types = [kind.value for kind in MatrixType]
    decode = commands.add_parser("decode", allow_abbrev=False, help="encode or inspect a WGMMA instruction")
    decode.set_defaults(func=_decode)
    either = decode.add_mutually_exclusive_group(required=True)
    either.add_argument("--word", action=_Once, help="32-bit hexadecimal WGMMA word")
    either.add_argument("--format", choices=types, action=_Once)
    decode.add_argument("--acc-registers", action=_Once, type=int, choices=(8, 16, 32))
    decode.add_argument("--rs", action="store_true", help="register A operand")
    decode.add_argument("--expand", action="store_true", help="include lane destinations and A selectors")
    descriptor = commands.add_parser("descriptor", allow_abbrev=False, help="decode an LMEM descriptor")
    descriptor.set_defaults(func=_descriptor)
    fields = descriptor.add_mutually_exclusive_group(required=True)
    fields.add_argument("--offset", type=int, action=_Once, help="LMEM byte origin")
    fields.add_argument("--word", action=_Once, help="32-bit hexadecimal descriptor")
    descriptor.add_argument("--pitch", type=int, action=_Once, help="stride in bytes, zero for block-major")
    descriptor.add_argument("--lines", type=int, choices=(8, 16, 32), default=8)
    descriptor.add_argument("--byte", type=int, action=_Once, help="invert a byte address")
    micro = commands.add_parser("fedp", allow_abbrev=False, help="inspect a dense raw reduction")
    micro.set_defaults(func=_fedp)
    micro.add_argument("--format", required=True, choices=types, action=_Once)
    for key in ("left", "right"):
        micro.add_argument(f"--{key}", required=True, nargs=2, action=_Once, help="two hexadecimal words")
    micro.add_argument("--prior", default="0", help="hexadecimal accumulator")


def add_diagnostics(root, source_options, options):
    commands = root.add_subparsers(dest="analysis", required=True)
    _raw(commands)
    issue_commands(commands)

    def add(name, help_text):
        command = commands.add_parser(name, allow_abbrev=False, help=help_text)
        source_options(command)
        command.set_defaults(wgmma=True, func=_run, make_options=options)
        if name not in ("ir", "simulate"):
            command.add_argument("--node", action=_Once, help="scheduled WGMMA product")
        return command

    add("ir", "display the descriptor and register schedule")
    add("search", "inspect accepted and rejected candidates")
    add("balance", "measure static per-warp work and masking")
    add("item", "decode a completion item").add_argument("--index", required=True, type=int, action=_Once)
    add("local", "invert a CTA-local byte").add_argument("--byte", required=True, type=int, action=_Once)
    events = add("events", "list prologue, ring and drain actions")
    events.add_argument("--step", type=int, default=0)
    events.add_argument("--count", type=int, default=1)
    refills = add("refills", "trace descriptor traffic to the local tile buffer")
    refills.add_argument("--step", type=int, default=0)
    refills.add_argument("--warp", type=int, default=0)
    refills.add_argument("--local-origin", type=int, default=0, help="CTA origin within core-local memory")
    _position(add("window", "inspect CTA masks and address envelopes"))
    source = add("source", "trace an input word from a micro-op to its writer")
    _position(source)
    source.add_argument("--warp", type=int, default=0)
    source.add_argument("--micro-op", type=int, required=True, action=_Once)
    source.add_argument("--lane", type=int, required=True, action=_Once)
    source.add_argument("--role", choices=("left", "right"), required=True, action=_Once)
    source.add_argument("--word", type=int, choices=(0, 1), default=0)
    route = add("route", "inspect an output coordinate and its reduction interval")
    route.add_argument("--point", required=True, action=_Once, metavar="BATCH,...,M,N")
    route.add_argument("--k-start", type=int, default=0)
    route.add_argument("--k-count", type=int, action=_Once)
    route.add_argument("--term-limit", type=int, default=128)
    for name, help_text in (
        ("requests", "stream logical lane-based accesses as JSON lines"),
        ("locality", "estimate cache line reuse, local writes and descriptor reads"),
    ):
        command = add(name, help_text)
        command.add_argument("--first", type=int, default=0)
        command.add_argument("--count", type=int, action=_Once)
        command.add_argument("--request-limit", type=int, default=Range().limit)
        command.add_argument("--global-only", action="store_true", help="omit local lane writes")
        if name == "locality":
            _memory_options(command)
    for name, help_text in (
        ("simulate", "replay the entire scheduled graph on the CPU"),
        ("registers", "capture FPRs and tile-buffer contents before and after an issue"),
        ("dot", "compare TFR, scalar and exact sums through one register"),
        ("replay", "check one TFR product against TensorIR on the same inputs"),
    ):
        command = add(name, help_text)
        _input_options(command, bundle=False)
        add_limits(command)
        if name == "registers":
            _position(command)
            add_export(command)
            command.add_argument("--warp", type=int, default=0)
            command.add_argument("--lane", type=int, action=_Once)
        elif name == "dot":
            command.add_argument("--point", required=True, action=_Once, metavar="BATCH,...,M,N")
            command.add_argument("--term-limit", type=int, default=512)
            command.add_argument("--terms", action="store_true")
        elif name == "replay":
            command.add_argument("--rtol", type=float, default=0)
            command.add_argument("--atol", type=float, default=0)
            command.add_argument("--equal-nan", action="store_true")
