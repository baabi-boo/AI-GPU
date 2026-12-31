# SPDX-License-Identifier: Apache-2.0
"""Inspect, verify and migrate typed board archives in a private Linux directory."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
import json
import os
from pathlib import Path
import stat
import sys
from tempfile import NamedTemporaryFile

from ..device import Runtime
from ..tensor import Change, Snapshot, wire
from .catalog import CommitUncertain, Conflict, Policy
from .compare import describe
from .repository import Store


def _revision(value):
    if value.startswith("@") and len(value) > 1:
        return value[1:]
    if not value.isascii() or not value.isdecimal():
        raise argparse.ArgumentTypeError("use 0 for latest, a positive number or @label")
    return int(value)


def _print(report, *, error=False):
    def encode(value):
        if is_dataclass(value):
            return asdict(value)
        raise TypeError(f"unexpected checkpoint report field: {type(value)}")

    print(json.dumps(report, default=encode, allow_nan=False, sort_keys=True),
          file=sys.stderr if error else sys.stdout)


@contextmanager
def _new(path, store):
    """Export to a new path only, replacing neither user data nor live catalog files."""
    if store.path.resolve() in path.resolve().parents:
        raise ValueError("outputs must be outside the store")
    with NamedTemporaryFile(dir=path.parent, prefix=".agt-export-") as temp:
        yield temp
        temp.flush()
        os.fsync(temp.fileno())
        # link() fails if the destination already exists. The temporary
        # name and final name are on the same mount.
        os.link(temp.name, path, follow_symlinks=False)
        fd = os.open(path.parent, os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _read(path, maximum):
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
            raise ValueError("expected a bounded regular archive")
        raw = stream.read(info.st_size + 1)
        if len(raw) != info.st_size:
            raise OSError("archive size changed during read")
        return raw


def _policy(args):
    return Policy(args.bytes, args.entries, args.max_deltas)


def _capture(args, store, runtime):
    source = _read(args.input, wire.maximum_size(store.limits))
    if args.action == "append":
        with Snapshot.decode(runtime, source, limits=store.limits) as image:
            return store.append(image, expected=args.expected, generation=args.generation,
                                label=args.label, incremental=not args.full)
    with Change.decode(runtime, source, limits=store.limits) as change:
        return store.apply(change, expected=args.expected, generation=args.generation, label=args.label)


def _export(args, store):
    with _new(args.output, store) as stream:
        if args.action == "pack":
            return store.send(stream, first=args.first, last=args.last, generation=args.generation)
        if args.stored:
            record = store.export(args.revision)
            count = stream.write(record.archive)
            return {"entry": record.entry, "bytes": count}
        with store.read(args.revision) as snapshot:
            count = stream.write(snapshot.encode())
            return {"state": snapshot.info().checksum, "bytes": count}


def execute(args):
    """Execute one offline request without opening a live DRM file or a software board."""
    runtime = Runtime(args.library)
    action = args.action
    if action == "create":
        return Store.create(runtime, args.directory, policy=_policy(args)).catalog()
    store = Store(runtime, args.directory)
    if action == "list":
        index = store.catalog()
        return {"catalog": index, "retained_bytes": index.retained_bytes, "full_bytes": index.full_bytes}
    if action == "audit":
        return store.audit()
    if action == "show":
        with store.read(args.revision) as image:
            result = image.info()
            return {"checksum": result.checksum, "pages": result.pages, "bytes": result.storage_bytes,
                    "fields": describe(image)}
    if action == "compare":
        report = store.compare(args.source, args.target, names=args.field, max_bytes=args.max_bytes)
        return {"comparison": report, "changed": report.changed,
                "matching_values": report.matching_values, "matching_metadata": report.matching_metadata}
    if action in ("append", "apply"):
        return _capture(args, store, runtime)
    if action in ("export", "pack"):
        return _export(args, store)
    if action == "receive":
        with args.input.open("rb") as stream:
            return store.receive(stream)
    if action == "compact":
        return store.compact(args.earliest, generation=args.generation)
    if action == "resize":
        return store.resize(_policy(args), generation=args.generation)
    if action == "collect":
        if args.remove and args.generation is None:
            raise ValueError("orphan removal needs --generation from an observed catalog")
        files = store.collect(remove=args.remove, generation=args.generation)
        return {"removed": args.remove, "orphans": files, "bytes": sum(item.bytes for item in files)}
    raise ValueError("missing action")


def parser():
    root = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    root.add_argument("--library", required=True, type=Path, help="configured libaigpu_drm.so")
    root.add_argument("directory", type=Path, help="private Linux checkpoint directory")
    commands = root.add_subparsers(dest="action", required=True)

    def command(name, brief):
        return commands.add_parser(name, help=brief, allow_abbrev=False)

    def revision(cmd, name="revision"):
        cmd.add_argument(name, type=_revision, nargs="?", default=0, help="0, revision number or @label")

    def policy(cmd, required):
        defaults = Policy()
        cmd.add_argument("--bytes", type=int, required=required, default=defaults.bytes)
        cmd.add_argument("--entries", type=int, required=required, default=defaults.entries)
        cmd.add_argument("--max-deltas", type=int, required=required, default=defaults.max_deltas)

    def guard(cmd, required=False):
        cmd.add_argument("--generation", type=int, required=required, help="observed catalog generation")

    create = command("create", "create a fresh empty store")
    policy(create, False)
    command("list", "show index metadata and quota")
    command("audit", "validate all records, dependencies and checksums")
    show = command("show", "inspect a logical schema and storage aliases")
    revision(show)
    compare = command("compare", "compare logical values and metadata of two revisions")
    compare.add_argument("source", type=_revision)
    revision(compare, "target")
    compare.add_argument("--field", action="append", help="compare only this field, repeatable")
    compare.add_argument("--max-bytes", type=int, default=128 << 20, help="logical volume per side")
    append = command("append", "publish a complete typed image")
    append.add_argument("--full", action="store_true", help="disable automatic delta encoding")
    apply = command("apply", "apply a typed delta at its exact base")
    for cmd in (append, apply):
        cmd.add_argument("input", type=Path)
        cmd.add_argument("--expected", type=int, required=True, help="expected current revision")
        cmd.add_argument("--label", default="")
        guard(cmd)
    export = command("export", "write one typed image or stored envelope")
    export.add_argument("output", type=Path)
    revision(export)
    export.add_argument("--stored", action="store_true", help="keep the record as stored, possibly a delta")
    pack = command("pack", "write a self-contained interval to a new file")
    pack.add_argument("output", type=Path)
    pack.add_argument("--first", type=_revision)
    pack.add_argument("--last", type=_revision, default=0)
    guard(pack)
    receive = command("receive", "install a packed history in an empty store")
    receive.add_argument("input", type=Path)
    compact = command("compact", "retain history starting at a selected revision")
    compact.add_argument("earliest", type=_revision)
    guard(compact, True)
    resize = command("resize", "replace the retention policy explicitly")
    policy(resize, True)
    guard(resize, True)
    collect = command("collect", "preview or explicitly remove orphaned records")
    collect.add_argument("--remove", action="store_true", help="remove files after checking --generation")
    guard(collect)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = execute(args)
    except CommitUncertain as error:
        _print({"error": str(error), "catalog_visible": error.catalog}, error=True)
        return 4
    except Conflict as error:
        _print({"conflict": str(error)}, error=True)
        return 3
    except (ValueError, TypeError, OverflowError, KeyError, RuntimeError, OSError) as error:
        _print({"error": str(error)}, error=True)
        return 1
    _print(result)
    return 0
