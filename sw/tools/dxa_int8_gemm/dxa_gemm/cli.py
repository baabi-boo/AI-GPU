
# SPDX-License-Identifier: Apache-2.0
"""Experimental DXA INT8 GEMM via host tiling, fresh RTL processes and host K reduction."""

import argparse
from contextlib import contextmanager
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys
import tempfile
import time
import zlib

from . import digest, require
from .client import DeviceFailure, accounting, execute, operands
from .model import ARCHIVE, CONTRACT, CPP_ORDER, STAGES, read_bytes, require_no_failure_marker
from .reference import Mismatch, check_dense, generate
from .tiles import Shape


def _json(record):
    return (json.dumps(record, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def _integer(text, name):
    require(re.fullmatch("0|[1-9][0-9]{0,9}", text), f"{name} requires an unsigned decimal integer")
    value = int(text)
    require(value < 2**32, f"{name} exceeds 32 bits")
    return value


def _dimensions(args):
    if args.seed is not None:
        args.seed = _integer(args.seed, "seed")
    return Shape(*(_integer(getattr(args, d), d.upper()) for d in "mkn"))


def _alias(path):
    return Path(os.path.abspath(path))


def _model_files(model):
    paths = {model, ARCHIVE}
    for build in (model.parent, model.resolve().parent):
        paths.update(build / name for name in ("dxa-cold-kpair-sim", "build-receipt.json",
                     "build-failure.json", "split-no-pch.mk", "obj", "file-proof"))
        paths.update(build / (name + ".log") for name in STAGES)
        paths.update(build / (name + ".o") for name in CPP_ORDER)
    return paths | {p.resolve() for p in paths}


def _disjoint(path, protected):
    return path not in protected and protected.isdisjoint(path.parents)


def _model_alias(path, model_files):
    def failed(error):
        raise error

    for entry in model_files:
        if entry.name in ("obj", "file-proof") and entry.is_dir():
            require(not entry.is_symlink(), f"unsafe model directory: {entry}")
            for base, _, names in os.walk(entry, onerror=failed):
                if any(path.samefile(Path(base) / name) for name in names):
                    return True
        elif entry.exists() and path.samefile(entry):
            return True
    return False


def _isolate_inputs(args, model_files):
    for path in (args.a, args.b):
        require(_disjoint(path, model_files) and _disjoint(path.resolve(), model_files),
                f"operand overlaps the model or client: {path}")
        if path.is_file() and path.stat().st_nlink > 1:
            require(not _model_alias(path, model_files),
                    f"operand hard-linked to a model or client file: {path}")
    if args.trace_dir is not None:
        require(_disjoint(args.trace_dir, model_files | {args.a, args.b, args.out, args.report}),
                "trace directory overlaps an input, output or model file")


def _stamp(path):
    try:
        s = path.lstat()
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, f"unsafe destination: {path}")
    return s.st_dev, s.st_ino, s.st_ctime_ns


@contextmanager
def _destination(path, protected, *, model_build=None):
    require(path == path.resolve() and _disjoint(path, protected), f"overlap or unsafe path: {path}")
    previous = _stamp(path)
    with tempfile.TemporaryDirectory(dir=path.parent, ignore_cleanup_errors=True) as directory:
        def publish(data, *, ready=None):
            nonlocal previous
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if ready is not None:
                ready()
            require(_stamp(path) == previous and path == path.resolve(), f"destination changed: {path}")
            if model_build is not None:
                require_no_failure_marker(model_build)
            os.replace(stream.name, path)
            if ready is None:
                previous = _stamp(path)

        yield publish


@contextmanager
def _traces(args):
    if args.trace_dir is None:
        with tempfile.TemporaryDirectory(dir=args.report.parent) as directory:
            yield Path(directory)
    else:
        require(args.trace_dir == args.trace_dir.resolve(), "unsafe trace directory")
        args.trace_dir.mkdir(mode=0o700)
        yield args.trace_dir


def _notice(message):
    # C and its report are committed. Avoid a buffered write that could change
    # the exit status at interpreter shutdown if the console pipe is closed.
    try:
        fd = sys.stdout.fileno()
        ready = select.poll()
        ready.register(fd, select.POLLOUT)
        if ready.poll(0):
            os.write(fd, (message + "\n").encode("ascii"))
    except (AttributeError, OSError, ValueError):
        pass


def _run(args, argv):
    start = time.monotonic_ns()
    model_files = _model_files(args.model)
    protected = model_files | {args.a, args.a.resolve(), args.b, args.b.resolve()}
    if args.trace_dir is not None:
        protected.update((args.trace_dir, args.trace_dir.resolve()))
    tool = {k: CONTRACT[k] for k in ("source_head", "source_tree", "dirty", "builder_sha256",
                                     "host_roles_sha256", "supervisor_sha256")}
    tool.update(sha256=digest(read_bytes(ARCHIVE, 4 << 20)), python=sys.version,
                zlib=zlib.ZLIB_RUNTIME_VERSION)
    report = dict(format="dxa-int8-gemm-v1", scope=__doc__, cwd=os.getcwd(), argv=[str(ARCHIVE), *argv],
                  tool=tool, outcome="running", partial=False, output_sha256=None, first_mismatch=None,
                  observed=accounting(), runs=[], build_time_included=False)
    with _destination(args.report, protected | {args.out, args.out.resolve()}) as save_report:
        save_report(_json(report))
        try:
            shape = _dimensions(args)
            _isolate_inputs(args, model_files)
            require(args.encoding in ("stored", "fixed", "tail"), "choose gzip encoding stored, fixed or tail")
            with _destination(args.out, protected | {args.report}, model_build=args.model.parent) as publish:
                with _traces(args) as directory:
                    output = execute(args, shape, directory, report)
                report.update(outcome="complete", output_sha256=digest(output), output_bytes=len(output),
                              elapsed_host_ns=time.monotonic_ns() - start)
                # Prepare and flush C first. Its atomic rename is the final commit.
                publish(output, ready=lambda: save_report(_json(report)))
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyboardInterrupt) as error:
            failed = isinstance(error, DeviceFailure)
            if isinstance(error, Mismatch):
                report["first_mismatch"] = dict(seed=args.seed, **error.detail)
            report.update(outcome="device_failure" if failed else "failed",
                          partial=bool(report["observed"]["starts"]), error=str(error) or type(error).__name__,
                          output_sha256=None, output_bytes=0, elapsed_host_ns=time.monotonic_ns() - start)
            save_report(_json(report))
            print(f"dxa-int8-gemm: {report['error']} (see {args.report})", file=sys.stderr)
            return 2 if failed else 1
    _notice(f"host tiling and K reduction: {shape.count} useful tiles, {shape.pairs} separate model "
            f"processes, output sha256={report['output_sha256']}")
    return 0


def _example(args):
    shape = _dimensions(args)
    require(args.dir == args.dir.resolve(), "unsafe example directory")
    args.dir.mkdir(mode=0o700)
    a, b = generate(shape, args.seed)
    metadata = dict(scope="host-only", shape=asdict(shape), seed=args.seed, a_sha256=digest(a), b_sha256=digest(b))
    for name, contents in (("A.i8", a), ("B.i8", b), ("example.json", _json(metadata))):
        with (args.dir / name).open("xb") as stream:
            stream.write(contents)
    print(f"host-only signed INT8 example in {args.dir}")
    return 0


def _verify(args):
    shape = _dimensions(args)
    a, b = operands(shape, args)
    data = read_bytes(args.out, 4 * shape.m * shape.n, exact=True)
    check_dense(shape, a, b, data)
    print(f"host-only scalar verification: {shape.m * shape.n} cells, sha256={digest(data)}")
    return 0


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(64, f"{self.prog}: {message}\n")


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"duplicate option: {option_string}")
        setattr(namespace, self.dest, values)


def _path(value):
    if not value or value.endswith("/"):
        raise argparse.ArgumentTypeError("expected a nonempty path without a trailing slash")
    if os.path.basename(value) in (".", ".."):
        raise argparse.ArgumentTypeError("expected a final name other than . or ..")
    raw = Path(value)
    path = _alias(value)
    # abspath cancels x/.. even if the kernel would reject a missing x
    # or a regular file. Check the literal parent before using that alias.
    if ".." in raw.parts and (not raw.parent.is_dir() or raw.resolve() != path):
        raise argparse.ArgumentTypeError("ambiguous parent traversal")
    return path


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    command = argv[0] if argv and argv[0] in ("example", "verify") else None
    parser = _Parser(description=__doc__, allow_abbrev=False, epilog=(
        "Also available: dxa-int8-gemm example --help and dxa-int8-gemm verify --help"))
    for dim in "mkn":
        parser.add_argument("--" + dim, action=_Once, required=True)
    parser.add_argument("--seed", action=_Once, help="generate or verify inputs from the named seed")
    paths = ["dir"] if command == "example" else ["a", "b", "out"]
    if command is None:
        paths.extend(("model", "report"))
        parser.add_argument("--encoding", action=_Once, help="stored (default), fixed or tail")
        parser.add_argument("--trace-dir", action=_Once, type=_path, help="new directory to retain raw streams")
    for role in paths:
        parser.add_argument("--" + role, action=_Once, type=_path, required=True)
    try:
        args = parser.parse_args(argv[1:] if command else argv)
        if command == "example":
            if args.seed is None:
                args.seed = "246"
            return _example(args)
        if command == "verify":
            return _verify(args)
        if args.encoding is None:
            args.encoding = "stored"
        return _run(args, argv)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"dxa-int8-gemm: {error}", file=sys.stderr)
        return 1
