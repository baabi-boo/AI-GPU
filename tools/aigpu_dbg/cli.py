# SPDX-License-Identifier: Apache-2.0
"""Command-line entry point for offline kernel inspection."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from itertools import islice
import json
from pathlib import Path
import sys

from .address_space import Allocation
from .binary import DebugError, read_bytes, require
from .commands import execute, overview, query
from .difference import Options, compare
from .sanitize import Sanitizer, events, inspect_trace, read_record
from .session import Session
from .simx import integer
from .symbols import SourceMap, Symbols, hotspots
from .tmem import Snapshot
from .trace import Trace


def natural(text):
    try:
        return integer(text)
    except DebugError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _limits(parser, default=32):
    parser.add_argument("--limit", type=natural, default=default, help="Maximum records to print")


def _image(parser, *, required=False):
    if required:
        parser.add_argument("image", type=Path, help="Linked RISC-V ELF")
    else:
        parser.add_argument("--image", type=Path, help="Linked RISC-V ELF")
    parser.add_argument("--bias", type=natural, default=0, help="Additional runtime load offset")


def _trace(parser):
    parser.add_argument("trace", type=Path, help="SimX --debug=3 log or gzip member")
    parser.add_argument("--strict", action="store_true", help="Reject orphaned or inconsistent packets")
    _image(parser)


def parser():
    root = argparse.ArgumentParser(prog="aigpu-dbg", description=__doc__)
    root.add_argument("--compact", action="store_true", help="Single-line JSON output")
    root.add_argument("-o", "--output", type=Path, help="Write a new JSON file without overwriting")
    actions = root.add_subparsers(dest="action", required=True)
    info = actions.add_parser("image", help="Show ELF geometry, segments, symbols and line programs")
    _image(info, required=True)
    info.add_argument("--symbols", action="store_true", help="Include defined symbols")
    info.add_argument("--functions", action="store_true", help="Include only function symbols")
    _limits(info, 256)
    symbol = actions.add_parser("symbolize", help="Resolve addresses, functions or file:line")
    _image(symbol, required=True)
    symbol.add_argument("sites", nargs="+", help="Address, name, symbol+offset or file:line")
    symbol.add_argument("--map", action="append", default=[], metavar="PREFIX=DIRECTORY")
    symbol.add_argument("--context", type=natural, default=3, help="Source context in mapped directories")
    words = actions.add_parser("code", help="Read instruction words and source frames from the image")
    _image(words, required=True)
    words.add_argument("start")
    _limits(words, 16)
    summary = actions.add_parser("summary", help="Summarize instructions, timing and unresolved records")
    _trace(summary)
    summary.add_argument("--group", choices=["pc", "warp", "core", "operation", "unit", "cta"])
    _limits(summary, 1000)
    listing = actions.add_parser("find", help="Query instructions using selectors")
    _trace(listing)
    listing.add_argument("selectors", nargs="*")
    _limits(listing)
    samples = actions.add_parser("hot", help="Rank PCs or source locations by total instruction latency")
    _trace(samples)
    samples.add_argument("--group", choices=["pc", "line", "function"], default="pc")
    _limits(samples)
    debug = actions.add_parser("debug", help="Step through a trace interactively or run commands")
    _trace(debug)
    debug.add_argument("-c", "--command", action="append", default=[], help="Command, repeatable")
    debug.add_argument("--script", type=Path, help="UTF-8 file containing one command per line")
    diff = actions.add_parser("diff", help="Localize the earliest divergence between two SimX traces")
    diff.add_argument("left", type=Path)
    diff.add_argument("right", type=Path)
    diff.add_argument("--timing", action="store_true")
    diff.add_argument("--slack", type=natural, default=0)
    diff.add_argument("--left-bias", type=natural, default=0)
    diff.add_argument("--right-bias", type=natural, default=0)
    diff.add_argument("--resync", type=natural, default=16)
    diff.add_argument("--context", type=natural, default=2)
    diff.add_argument("--packets", action="store_true")
    diff.add_argument("--uuid", action="store_true")
    diff.add_argument("--ignore-sources", action="store_true")
    _limits(diff)
    mem = actions.add_parser("tmem", help="Inspect cells and ECC status of a B2 bank dump")
    mem.add_argument("capture", type=Path)
    mem.add_argument("--layout", choices=["banks", "logical", "ecc"], default="banks")
    mem.add_argument("--swizzle", type=natural, choices=[0, 32, 64, 128], default=0)
    mem.add_argument("--at", nargs=2, type=natural, metavar=("ROW", "COLUMN"), default=(0, 0))
    mem.add_argument("--shape", nargs=2, type=natural, metavar=("ROWS", "COLUMNS"), default=(1, 8))
    mem.add_argument("--dtype", default="hex", help="hex, i32, f32 or packed types such as f16[]")
    mem.add_argument("--compare", type=Path, help="Second dump in the same layout")
    _limits(mem)
    sanitizer = actions.add_parser("sanitize", help="Inspect scalar results, memory bounds and races")
    sanitizer.add_argument("input", type=Path)
    sanitizer.add_argument("--format", choices=["events", "simx"], default="events")
    sanitizer.add_argument("--map", type=Path, help="JSON allocation map for SimX")
    sanitizer.add_argument("--local", nargs=2, type=natural, metavar=("START", "STOP"))
    sanitizer.add_argument("--races", action=argparse.BooleanOptionalAction, default=None)
    sanitizer.add_argument("--aligned", action="store_true", help="Check natural alignment in SimX")
    sanitizer.add_argument("--subnormals", action="store_true")
    sanitizer.add_argument("--leaks", action="store_true")
    _limits(sanitizer, 128)
    return root


def _dump(value, compact):
    return json.dumps(value, allow_nan=False, ensure_ascii=True, sort_keys=True,
                      indent=None if compact else 2, separators=(",", ":") if compact else None)


def _repl(session):
    print("Offline SimX trace. Type help for commands or quit to exit.", file=sys.stderr)
    while True:
        try:
            print(f"{session.item.key} {session.stage}> ", end="", flush=True, file=sys.stderr)
            command = sys.stdin.readline()
            if not command or command.strip() in ("exit", "quit"):
                return
            if not command.strip():
                continue
            print(_dump(execute(session, command), False))
        except DebugError as exc:
            print(f"error: {exc}", file=sys.stderr)


def _script(session, args):
    commands = list(args.command)
    if args.script:
        for line in read_bytes(args.script, 1 << 20).decode("utf-8").splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                commands.append(line)
    if not commands:
        require(args.output is None and not args.script, "batch mode needs at least one command")
        _repl(session)
        return None
    require(len(commands) <= 4096, "too many commands")
    answers = []
    for index, command in enumerate(commands):
        try:
            answers.append({"command": command, "result": execute(session, command)})
        except DebugError as exc:
            raise DebugError(f"command {index + 1}: {exc}") from exc
    return answers


def _source_map(mappings):
    pairs = []
    for entry in mappings:
        original, separator, local = entry.partition("=")
        require(separator and local, "expected --map PREFIX=DIRECTORY")
        pairs.append((original, local))
    return SourceMap(pairs)


def _symbolize(args, symbols):
    mapping = _source_map(args.map)
    entries = []
    for frame in symbols.resolve_many(args.sites):
        row = asdict(frame)
        row["description"] = frame.describe()
        if args.map and frame.source and frame.line:
            row["source_excerpt"] = [asdict(line) for line in mapping.excerpt(frame, context=args.context)]
        entries.append(row)
    return entries


def _tmem(args):
    opts = {"layout": args.layout, "swizzle": args.swizzle}
    snapshot = Snapshot.open(args.capture, **opts)
    rows, cols = args.shape
    require(0 < rows * cols <= 8192, "select between 1 and 8192 cells")
    cells = [[cell.describe(args.dtype) for cell in row]
             for row in snapshot.tile(*args.at, rows, cols)]
    summary = snapshot.status()
    answer = {"status": summary, "faults": list(islice(snapshot.faults(), args.limit)), "cells": cells}
    status = int(bool(summary.get("uncorrectable")))
    if args.compare:
        other = Snapshot.open(args.compare, **opts)
        examples = []
        count = 0
        for left, right in snapshot.changes(other):
            count += 1
            if len(examples) < args.limit:
                examples.append({"left": left.describe(args.dtype), "right": right.describe(args.dtype)})
        answer.update(other_status=other.status(), changes=count, examples=examples)
        status |= int(bool(count or other.status().get("uncorrectable")))
    return answer, status


def _sanitize(args):
    if args.format == "events":
        require(not args.map and not args.local and not args.aligned,
                "event logs specify allocation, space and alignment in the records")
        engine = Sanitizer(races=args.races is not False, subnormals=args.subnormals, limit=args.limit)
        report = engine.run(events(args.input), leaks=args.leaks)
    else:
        require(not args.leaks, "native SimX traces lack allocation lifetime events")
        if args.local:
            require(args.local[0] < args.local[1], "invalid local memory range")
        areas = []
        if args.map:
            mapping = read_record(read_bytes(args.map, 4 << 20))
            require(set(mapping) == {"allocations"} and isinstance(mapping["allocations"], list)
                    and mapping["allocations"], "expected nonempty allocations list")
            areas = [Allocation.from_record(entry) for entry in mapping["allocations"]]
        report = inspect_trace(Trace.open(args.input), areas, subnormals=args.subnormals,
                               natural_alignment=args.aligned, races=args.races is True,
                               limit=args.limit, local_range=args.local)
    return report.as_record(), int(bool(report.total))


def run(args):
    if hasattr(args, "limit"):
        require(1 <= args.limit <= 100000, "output limit out of range")
    action = args.action
    if action == "diff":
        opts = Options(timing=args.timing, left_bias=args.left_bias, right_bias=args.right_bias,
                       compare_uuid=args.uuid, compare_packets=args.packets, resync=args.resync,
                       context=args.context, compare_sources=not args.ignore_sources,
                       cycle_slack=args.slack, limit=args.limit)
        comparison = compare(Trace.open(args.left), Trace.open(args.right), opts)
        return comparison.as_record(), int(not comparison.same)
    if action == "sanitize":
        return _sanitize(args)
    if action == "tmem":
        return _tmem(args)
    require(args.image or not args.bias, "load bias requires an image")
    symbols = Symbols.open(args.image, bias=args.bias) if args.image else None
    if action == "image":
        answer = symbols.describe()
        if args.symbols or args.functions:
            available = (s for s in symbols.image.symbols if not args.functions or s.function)
            answer["symbols"] = [asdict(symbol) for symbol in islice(available, args.limit)]
        return answer, 0
    if action == "symbolize":
        return _symbolize(args, symbols), 0
    if action == "code":
        return list(symbols.instructions(args.start, count=args.limit)), 0
    trace = Trace.open(args.trace, strict=args.strict)
    checks = None
    if symbols:
        checked, issues = trace.validate_image(symbols.image, strict=True)
        checks = {"sha256": symbols.image.digest, "distinct_fetches": checked}
    if action == "summary":
        answer = overview(trace)
        answer["image"] = checks
        if args.group:
            groups = trace.group(args.group)
            answer["groups"] = {key: asdict(value) for key, value in islice(groups.items(), args.limit)}
        return answer, 0
    if action == "hot":
        return hotspots(trace, symbols, group=args.group)[:args.limit], 0
    session = Session(trace, symbols)
    if action == "find":
        return query(session, args.selectors, limit=args.limit), 0
    return _script(session, args), 0


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        value, status = run(args)
        if value is not None:
            payload = _dump(value, args.compact) + "\n"
            if args.output:
                with args.output.open("x", encoding="utf-8") as out:
                    out.write(payload)
            else:
                sys.stdout.write(payload)
        return status
    except (OSError, DebugError, UnicodeError) as exc:
        print(f"aigpu-dbg: {exc}", file=sys.stderr)
        return 2
