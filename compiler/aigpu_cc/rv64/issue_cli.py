# SPDX-License-Identifier: Apache-2.0
"""Raw WGMMA issue interchange, predicted result bytes and differential diagnostics."""

from __future__ import annotations

from pathlib import Path

from .. import wgmma as wg
from ..bundle import publish_new, read_file
from ..cli import _Once, _print
from ..ir import InvalidIR
from ..tile.shared import LOCAL_LIMIT
from ..wgmma.evidence import MAX_DOCUMENT
from .mx_cli import _word


def _describe(issue):
    return {
        "execution": "cpu-wgmma-single-issue",
        "issue_sha256": wg.digest(issue),
        **issue.describe(),
    }


def _pack(args):
    insn = wg.Instruction.decode(_word(args.word))
    local = wg.LocalImage(args.local_offset, read_file(args.local, limit=LOCAL_LIMIT))
    accumulators = read_file(args.prior, limit=32*insn.accumulators, exact=True)
    register_a = None if args.f24 is None else read_file(args.f24, limit=128, exact=True)
    x10 = _word(args.x10) if args.x10 is not None else None
    issue = wg.Boundary.from_dumps(insn.word, _word(args.x11), local, accumulators,
                                  x10=x10, f24=register_a)
    publish_new(args.output, wg.encode(issue))
    _print(_describe(issue))


def _read(path, expected):
    return wg.decode(read_file(path, limit=MAX_DOCUMENT), expected_sha256=expected)


def _destination(args):
    if (args.lane is None) != (args.fpr is None):
        raise InvalidIR("select both --lane and --fpr to trace a WGMMA register")
    if args.lane is not None:
        return wg.Destination(args.fpr, args.lane)
    return None


def _execute(args):
    dest = _destination(args)
    issue = _read(args.issue, args.sha256)
    response = _describe(issue)
    if dest is not None:
        response["trace"] = [step.describe() for step in issue.trace(dest.lane, dest.register)]
    exact = True
    if args.observed is not None:
        count = issue.instruction.accumulators
        observed = wg.register_bank(read_file(args.observed, limit=count*32, exact=True), count=count)
        checks = wg.verify(issue, observed)
        response["verification"] = checks.describe(limit=4 if args.limit is None else args.limit)
        result = checks.expected
        exact = checks.exact
    else:
        if args.limit is not None:
            raise InvalidIR("mismatch limit requires --observed")
        result = issue.execute()
    response["expected"] = result.describe()
    if exact and args.output is not None:
        publish_new(args.output, wg.register_bytes(result))
    _print(response)
    if not exact:
        raise ArithmeticError("WGMMA output registers disagree with single-issue replay")


def _difference(args):
    dest = _destination(args)
    expected = _read(args.expected, args.expected_sha256)
    actual = _read(args.actual, args.actual_sha256)
    diff = wg.compare(expected, actual)
    response = diff.describe(limit=args.limit)
    if dest is not None:
        response["destination"] = diff.explain(dest)
    _print(response)


def record_capture(args, capture):
    """Optional offline export from the scheduled register trace."""
    result = capture.describe(lane=args.lane)
    if args.issue_output is not None:
        issue = wg.Boundary.from_capture(capture, origin=args.local_origin or 0)
        result["issue_sha256"] = wg.digest(issue)
        result["issue_local"] = issue.local.describe()
        publish_new(args.issue_output, wg.encode(issue))
    elif args.local_origin is not None:
        raise InvalidIR("register export --local-origin requires --issue-output")
    return result


def add_export(parser):
    parser.add_argument("--issue-output", type=Path, action=_Once,
                        help="export one instruction's physical operands as JSON")
    parser.add_argument("--local-origin", type=int, action=_Once,
                        help="relocate exported descriptors to this CTA base")


def add_commands(commands):
    pack = commands.add_parser("pack-issue", allow_abbrev=False,
                               help="collect WGMMA register and local memory dumps")
    pack.set_defaults(func=_pack)
    pack.add_argument("--word", required=True, action=_Once, help="WGMMA hexadecimal word")
    left = pack.add_mutually_exclusive_group(required=True)
    left.add_argument("--x10", action=_Once, help="SS hexadecimal A descriptor")
    left.add_argument("--f24", type=Path, action=_Once, help="RS f24 to f27 bytes in register-major order")
    pack.add_argument("--x11", action=_Once, required=True, help="hexadecimal B descriptor")
    pack.add_argument("--local", type=Path, action=_Once, required=True, help="local memory bytes")
    pack.add_argument("--local-offset", type=int, default=0, help="first dumped byte relative to LMEM")
    pack.add_argument("--prior", type=Path, action=_Once, required=True,
                      help="little-endian accumulator words, FPR major, then lane")
    pack.add_argument("--output", "-o", type=Path, action=_Once, required=True)

    execute = commands.add_parser("issue", allow_abbrev=False,
                                  help="predict or verify the output words of one WGMMA")
    execute.set_defaults(func=_execute)
    execute.add_argument("issue", type=Path)
    execute.add_argument("--sha256", action=_Once, help="expected canonical issue digest")
    execute.add_argument("--observed", type=Path, action=_Once, help="observed accumulator bytes")
    execute.add_argument("--output", "-o", type=Path, action=_Once, help="predicted register bytes")
    execute.add_argument("--limit", type=int, action=_Once, help="maximum mismatches to explain")

    difference = commands.add_parser("difference", allow_abbrev=False,
                                     help="compare the effective inputs and outputs of two physical issues")
    difference.set_defaults(func=_difference)
    difference.add_argument("expected", type=Path)
    difference.add_argument("actual", type=Path)
    difference.add_argument("--expected-sha256", action=_Once)
    difference.add_argument("--actual-sha256", action=_Once)
    difference.add_argument("--limit", type=int, default=4, help="maximum differences to report per category")
    for command in (execute, difference):
        command.add_argument("--lane", type=int, action=_Once, help="lane to trace")
        command.add_argument("--fpr", type=int, action=_Once, help="physical result FPR to trace")
