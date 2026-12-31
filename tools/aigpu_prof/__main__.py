# SPDX-License-Identifier: Apache-2.0
"""Command line interface to offline AI-GPU profiles."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from . import Capture, ProfileError
from .compare import compare
from .dxa import capture as dxa_capture
from .dxa_job import Job
from .dxa_stream import PROFILES, Stream, Exchange, capture as stream_capture
from .export import chrome_trace, intervals_csv, measures_csv, text_comparison, text_report
from .records import check, json_bytes, publish, read_json
from .report import html_report
from .pmu import Source, capture as pmu_capture
from .pmu_decode import CLASSES
from .roofline import Work


def _output(parser: argparse.ArgumentParser, *, diff: bool = False) -> None:
    formats = ["text", "json"]
    if not diff:
        formats.extend(("html", "metrics", "intervals", "trace"))
        parser.add_argument("--clock-hz", type=int, help="display frequency for cycle-based Chrome traces")
    parser.add_argument("--format", default="text", choices=formats)
    parser.add_argument("-o", "--out", type=Path, help="create a new output file (default stdout)")


def _work(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--aggregate", action="store_true", help="hide unit-specific rows after reconciliation")
    parser.add_argument("--ops", type=int, help="total useful operations for the complete workload")
    parser.add_argument("--block-bytes", type=int, help="assumed transfer size for off-chip requests")
    parser.add_argument("--peak-ops", type=float, help="theoretical device compute ceiling in operations/cycle")
    parser.add_argument("--peak-bytes", type=float, help="theoretical device memory ceiling in bytes/cycle")


def parser() -> argparse.ArgumentParser:
    app = argparse.ArgumentParser(prog="aigpu-prof", description=__doc__, allow_abbrev=False)
    commands = app.add_subparsers(dest="action", required=True)
    pmu = commands.add_parser("pmu", help="read native runtime PERF records", allow_abbrev=False)
    pmu.add_argument("input", type=Path, help="retained runtime log")
    pmu.add_argument("--config", type=Path, required=True, help="runtime configuration stamp for this log")
    pmu.add_argument("--workload", required=True, help="stable input and workload identifier")
    pmu.add_argument("--driver", required=True, help="runtime driver name, for example simx")
    classes = ", ".join(f"{number}={name}" for number, name in CLASSES.items())
    pmu.add_argument("--counter-class", required=True, type=int, choices=sorted(CLASSES), help=classes)
    pmu.add_argument("--sample", type=int, help="one-based dump index, required with multiple summaries")
    pmu.add_argument("--join", action="append", nargs=3, metavar=("CLASS", "LOG", "STAMP"), default=[],
                     help="join a matching single-dump run for another counter class")
    _work(pmu)
    _output(pmu)
    live = commands.add_parser("collect", help="run a prebuilt native SimX regression", allow_abbrev=False)
    live.add_argument("--build", required=True, type=Path, help="configured build containing the application")
    live.add_argument("--app", required=True, help="native regression directory and executable name")
    live.add_argument("--directory", required=True, type=Path, help="new directory for raw logs and profile")
    live.add_argument("--data", type=Path, action="append", default=[], help="stage a regular input file by name")
    live.add_argument("--counter-class", required=True, action="append", type=int, choices=sorted(CLASSES),
                      help="repeat once per PMU class to collect")
    live.add_argument("--timeout", type=int, default=120, help="per-run timeout in seconds")
    _work(live)
    _output(live)
    live.add_argument("arguments", nargs=argparse.REMAINDER, help="program arguments after --")
    saved = commands.add_parser("verify", help="reconstruct a saved SimX collection offline", allow_abbrev=False)
    saved.add_argument("directory", type=Path)
    _output(saved)
    dxa = commands.add_parser("dxa", help="profile a dxa-int8-gemm-v1 launch report", allow_abbrev=False)
    dxa.add_argument("input", type=Path)
    dxa.add_argument("--trace-dir", type=Path, help="audit retained pair streams in this directory")
    dxa.add_argument("--check-output", type=Path, help="check the published matrix bytes")
    _output(dxa)
    raw = commands.add_parser("dxa-stream", help="inspect one retained pair directory", allow_abbrev=False)
    raw.add_argument("input", type=Path)
    raw.add_argument("--instrumentation", choices=sorted(PROFILES), required=True)
    _output(raw)
    show = commands.add_parser("show", help="read an exported JSON profile", allow_abbrev=False)
    show.add_argument("input", type=Path)
    _output(show)
    diff = commands.add_parser("compare", help="compare matched JSON profile exports", allow_abbrev=False)
    diff.add_argument("baseline", type=Path)
    diff.add_argument("candidate", type=Path)
    diff.add_argument("--pair", nargs=2, type=Path, action="append", metavar=("BASE", "CANDIDATE"),
                      default=[], help="add one more matched repetition")
    diff.add_argument("--allow-build-change", action="store_true",
                      help="permit different builds, retaining per-side identity checks")
    _output(diff, diff=True)
    return app


def _profile(path: Path) -> Capture:
    return Capture.from_record(read_json(path, 128 << 20))


def _encode(args, value: Capture) -> bytes:
    if args.format == "trace":
        return json_bytes(chrome_trace(value, clock_hz=args.clock_hz))
    check(args.clock_hz is None, "--clock-hz is meaningful only with --format trace")
    if args.format == "metrics":
        return measures_csv(value)
    if args.format == "intervals":
        check(value.timelines, "this capture has no timeline")
        return intervals_csv(value)
    if args.format == "html":
        return html_report(value)
    if args.format == "json":
        return json_bytes(value.as_record())
    return text_report(value).encode("utf-8")


def run(args) -> bytes:
    if args.action == "compare":
        pairs = [(args.baseline, args.candidate), *args.pair]
        check(len(pairs) <= 1024, "too many pairs")
        changes = compare(((_profile(a), _profile(b)) for a, b in pairs),
                          allow_build_change=args.allow_build_change)
        if args.format == "json":
            return json_bytes(changes.as_record())
        return text_comparison(changes).encode("utf-8")
    if args.action == "collect":
        from .collector import Build, Request, collect

        arguments = args.arguments[1:] if args.arguments[:1] == ["--"] else args.arguments
        work = Work(args.ops, args.block_bytes, args.peak_ops, args.peak_bytes)
        check(args.format not in ("intervals", "trace") and args.clock_hz is None,
              "runtime counters have no event timeline")
        if args.out is not None:
            check(not args.out.exists(), "export path already exists")
        request = Request(Build(args.build.resolve(strict=True), args.app), args.directory,
                          tuple(args.counter_class), tuple(arguments), args.timeout, work,
                          not args.aggregate, tuple(args.data))
        value = collect(request)
    elif args.action == "verify":
        from .archive import verify

        value = verify(args.directory)
    elif args.action == "pmu":
        sources = [Source(args.counter_class, args.input, args.config, args.sample)]
        for mode, log, stamp in args.join:
            check(mode in {str(k) for k in CLASSES}, f"invalid counter class {mode!r}")
            sources.append(Source(int(mode), Path(log), Path(stamp)))
        work = Work(args.ops, args.block_bytes, args.peak_ops, args.peak_bytes)
        value = pmu_capture(sources, workload=args.workload, driver=args.driver, work=work,
                            detail=not args.aggregate)
    elif args.action == "dxa-stream":
        value = stream_capture(Exchange.parse(Stream.load(args.input), args.instrumentation))
    elif args.action == "dxa":
        value = dxa_capture(Job.load(args.input), traces=args.trace_dir, output=args.check_output)
    else:
        value = _profile(args.input)
    return _encode(args, value)


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        result = run(args)
        if args.out is None:
            sys.stdout.buffer.write(result)
            sys.stdout.buffer.flush()
        else:
            publish(args.out, result)
        return 0
    except BrokenPipeError:
        return 1
    except (OSError, ProfileError, UnicodeError) as error:
        print(f"aigpu-prof: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
