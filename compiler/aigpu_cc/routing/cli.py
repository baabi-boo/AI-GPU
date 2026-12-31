# SPDX-License-Identifier: Apache-2.0
"""Deploy, update, inspect and execute a TensorIR model with named adapter slots."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .. import adapters, rv64
from ..bundle import publish_new, read_file
from ..cli import _Once, _print
from ..ir import InvalidIR, dumps, fingerprint
from ..ir.codec import decode_json
from ..ir.types import check_name
from ..training.data import signature
from .archive import Archive, load_packages
from .batch import Batcher
from .layout import Policy
from .oracle import Budget
from .resident import Model
from .verify import check, execute, replay
from .workload import read_clients, read_request


_MAX_ASSIGNMENTS = 16 << 20


def _pairs(args, kind=str):
    result = {}
    for entry in (args or ()):
        key, sep, value = entry.partition("=")
        if not sep or not value or key in result:
            raise InvalidIR(f"expected distinct NAME=VALUE declarations, got {entry!r}")
        result[check_name(key)] = kind(value)
    return result


def _archive(args):
    return Archive.read(args.deployment, expected_sha256=args.sha256)


def _install(args):
    if args.command == "create":
        policy = Policy(granularity=args.granularity, materialize=args.materialize)
    else:
        previous = _archive(args).model
        policy = previous.plan.policy
    packages = _pairs(args.package, Path)
    pins = _pairs(args.pin) if args.pin else None
    banks = load_packages(packages, pins=pins, policy=policy)
    if args.command == "create":
        model = Model.build(banks, policy=policy, groups=_pairs(args.group),
                            reserves=_pairs(args.reserve, int))
    else:
        model = previous.replace(banks)
    archive = Archive(model)
    archive.write(args.output)
    _print({"archive_sha256": archive.digest, "model_sha256": model.digest,
            "plan_sha256": model.plan.digest, "graph_sha256": fingerprint(model.plan.graph),
            "labels": model.plan.labels, "table_bytes": model.plan.table_bytes})


def _inspect(args):
    archive = _archive(args)
    model = archive.model
    record = {"archive_sha256": archive.digest}
    if args.command == "status":
        record.update(archive.describe())
    elif args.command == "export":
        if args.member == "tables":
            receipt = model.write_tables(args.output)
            record["tensors"] = dict(receipt.digests)
        elif args.member == "slot":
            if args.slot not in model.banks:
                raise InvalidIR("extract a known non-base --slot")
            record["package_sha256"] = adapters.Package(model.banks[args.slot]).write(args.output)
        else:
            graph = model.plan.graph if args.member == "graph" else model.specialized()
            publish_new(args.output, dumps(graph))
            record["graph_sha256"] = fingerprint(graph)
    else:
        record["proof"] = Batcher(model.plan, shared=args.shared or ()).proof.describe()
    _print(record)


def _routes(path):
    return decode_json(read_file(path, limit=_MAX_ASSIGNMENTS), limit=_MAX_ASSIGNMENTS)


def _compare_options(args):
    return {
        "tolerance": rv64.Tolerance(rtol=args.rtol, atol=args.atol),
        "budget": Budget(max_evaluations=args.max_evaluations, max_work=args.max_oracle_work),
    }


def _submit(args):
    model = _archive(args).model
    routes = args.label if args.label is not None else _routes(args.routes)
    request = read_request(model, args.source, routes)
    if args.command == "bind":
        if args.fixed_indices:
            publish_new(args.output, dumps(request.freeze_indices()))
            _print({"graph_sha256": fingerprint(request.freeze_indices()), **request.describe()})
        else:
            receipt = request.write(args.output, include_tables=not args.without_tables)
            _print({"tensors": dict(receipt.digests), **request.describe()})
        return
    settings = _compare_options(args)
    if args.command == "check":
        result = check(request, **settings)
    else:
        module = rv64.Module.read(args.module, expected_sha256=args.module_sha256,
                                  timeout_s=args.timeout)
        if args.command == "run":
            environment = rv64.Environment.open(args.build, args.runtime)
            with rv64.Session(environment, build_timeout_s=args.timeout) as session:
                result = execute(request, module, session, args.output, timeout_s=args.timeout, **settings)
        else:
            result = replay(request, module, args.run, expected_sha256=args.run_sha256, **settings)
    report = result.describe()
    if result.passed and args.results is not None:
        from ..frontend import write_checkpoint
        receipt = write_checkpoint(args.results, result.outputs, metadata={"request_sha256": request.digest})
        report["tensors"] = dict(receipt.digests)
    _print(report)
    return 0 if result.passed else 3


def _schedule(args):
    model = _archive(args).model
    fixed = args.shared or ()
    batcher = Batcher(model.plan, shared=fixed)
    items = read_clients(batcher, _pairs(args.client, Path), _routes(args.assignments))
    schedule = batcher.schedule(items, strategy=args.strategy, max_states=args.max_states)
    if args.command == "schedule":
        _print(schedule.describe())
        return
    if bool(fixed) != (args.shared_data is not None):
        raise InvalidIR("provide --shared-data exactly when there are --shared arguments")
    values = {}
    if fixed:
        from ..frontend import read_checkpoint
        values = read_checkpoint(signature(batcher.shared), args.shared_data)
    result = schedule.verify(model, shared=values, **_compare_options(args))
    _print(result.describe())


def _output(cmd):
    cmd.add_argument("-o", "--output", type=Path, required=True, action=_Once)


def _comparison(cmd):
    cmd.add_argument("--rtol", type=float, default=0.)
    cmd.add_argument("--atol", type=float, default=0.)
    cmd.add_argument("--max-evaluations", type=int, default=Budget().max_evaluations)
    cmd.add_argument("--max-oracle-work", type=int, default=Budget().max_work)


def parser():
    root = argparse.ArgumentParser(prog="aigpu-route", description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)

    def command(name, func, caption):
        cmd = commands.add_parser(name, help=caption, allow_abbrev=False)
        cmd.set_defaults(func=func)
        if name != "create":
            cmd.add_argument("deployment", type=Path, help="shared-base routing archive")
            cmd.add_argument("--sha256", action=_Once, help="pin the deployment manifest digest")
        if name in ("create", "replace", "export", "bind", "run"):
            _output(cmd)
        return cmd

    create = command("create", _install, "pack named projection adapters around a single frozen base")
    create.add_argument("--granularity", choices=("row", "batch", "global"), default="row")
    create.add_argument("--materialize", action="store_true",
                        help="merge each bank at base precision before device selection")
    create.add_argument("--group", action="append", metavar="SITE=CONTROL")
    create.add_argument("--reserve", action="append", metavar="WEIGHT=RANK")
    replace = command("replace", _install, "replace slots without changing the module ABI")
    for cmd in (create, replace):
        cmd.add_argument("--package", action="append", required=True, metavar="LABEL=DIR")
        cmd.add_argument("--pin", action="append", metavar="LABEL=SHA256")
    command("status", _inspect, "rebuild and inspect a deployment")
    export = command("export", _inspect, "extract a graph, packed tables or adapter package")
    export.add_argument("--member", choices=("graph", "specialized", "tables", "slot"),
                        required=True, action=_Once)
    export.add_argument("--slot", action=_Once)
    command("prove", _inspect, "check row independence").add_argument("--shared", action="append")
    for name, text in (("bind", "publish request arguments for the RV64 compiler or freeze indices"),
                       ("check", "compare routed host results with independent original projections"),
                       ("run", "execute a trusted compiled RV64 module on SimX"),
                       ("verify", "replay a pinned RV64 execution and compare both references")):
        cmd = command(name, _submit, text)
        cmd.add_argument("--source", type=Path, action=_Once)
        routes = cmd.add_mutually_exclusive_group(required=True)
        routes.add_argument("--label", action=_Once, help="one slot name for the whole model")
        routes.add_argument("--routes", type=Path, action=_Once, help="JSON assignment per control")
        if name == "bind":
            output = cmd.add_mutually_exclusive_group()
            output.add_argument("--without-tables", action="store_true")
            output.add_argument("--fixed-indices", action="store_true")
            continue
        _comparison(cmd)
        cmd.add_argument("--results", type=Path, action=_Once, help="save only verified outputs")
        if name == "check":
            continue
        cmd.add_argument("--module", type=Path, required=True, action=_Once)
        cmd.add_argument("--module-sha256", required=True, action=_Once)
        cmd.add_argument("--timeout", type=int, default=300)
        if name == "run":
            cmd.add_argument("--build", type=Path, required=True, action=_Once)
            cmd.add_argument("--runtime", type=Path, action=_Once)
        else:
            cmd.add_argument("--run", type=Path, required=True, action=_Once)
            cmd.add_argument("--run-sha256", required=True, action=_Once)
    for name, text in (("schedule", "pack client checkpoints into static model calls"),
                       ("simulate", "check packed clients against independent host projections")):
        cmd = command(name, _schedule, text)
        cmd.add_argument("--client", action="append", required=True, metavar="KEY=DIR")
        cmd.add_argument("--assignments", type=Path, required=True, action=_Once)
        cmd.add_argument("--shared", action="append")
        cmd.add_argument("--strategy", choices=("ordered", "compact", "exact"), default="ordered")
        cmd.add_argument("--max-states", type=int, default=65536)
        if name == "simulate":
            cmd.add_argument("--shared-data", type=Path, action=_Once)
            _comparison(cmd)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "export" and args.slot is not None and args.member != "slot":
            raise InvalidIR("--slot is valid only for slot extraction")
        return args.func(args) or 0
    except (ArithmeticError, OSError, ValueError, ImportError, RuntimeError) as exc:
        print(f"aigpu-route: {exc}", file=sys.stderr)
        return 1
