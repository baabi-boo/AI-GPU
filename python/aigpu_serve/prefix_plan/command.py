# SPDX-License-Identifier: Apache-2.0
"""Calibrate a prefix inventory against a private JSONL trace of prompt IDs."""

from __future__ import annotations

from pathlib import Path

from ..cli_options import add_jsonl, size
from ..errors import InvalidRequest, check
from ..evaluation import emit, input_rows
from ..prefill import PrefixCatalog
from .plan import plan
from .solver import Budget, SearchLimits
from .workload import Observation, Workload


def add_plan(commands):
    cmd = commands.add_parser("prefix-plan", allow_abbrev=False,
                              help="choose KV files using a weighted sample of token prompts")
    cmd.add_argument("index", type=Path, help="existing prefix inventory")
    add_jsonl(cmd)
    cmd.add_argument("--index-sha256", help="expected digest for the candidate inventory")
    cmd.add_argument("--budget", type=size, required=True, help="bytes of stored archives to select")
    cmd.add_argument("--slots", type=int, help="additional limit on selected files")
    cmd.add_argument("--prefix-saving", type=int, default=1, help="minimum tokens saved over a RAM hit")
    cmd.add_argument("--algorithm", choices=("auto", "exact", "greedy"), default="auto")
    cmd.add_argument("--combinations", type=int,
                     help="work budget for exact optimization")
    cmd.add_argument("--inventory", action="store_true", help="report the benefit of each selected digest")
    cmd.add_argument("--output", type=Path, help="publish a new inventory in the same directory")
    cmd.add_argument("--durable", action="store_true", help="sync the new inventory and its directory")
    cmd.set_defaults(run=run, needs_model=False)


def observation(row):
    valid = {"ids", "frequency", "cached_tokens", "namespace", "scope"}
    check(row.keys() <= valid and isinstance(row.get("ids"), list), "expected IDs and profile fields")
    check("namespace" not in row or "scope" not in row, "specify namespace or derived scope")
    frequency = row.get("frequency", 1)
    cached = row.get("cached_tokens", 0)
    if "scope" in row:
        return Observation(row["ids"], row["scope"], frequency, cached)
    return Observation.from_ids(row["ids"], namespace=row.get("namespace", "default"),
                                frequency=frequency, cached_tokens=cached)


def _read(args):
    for number, row in input_rows(args.input, line_bytes=args.line_bytes, max_rows=args.max_rows):
        try:
            yield observation(row)
        except InvalidRequest as exc:
            raise InvalidRequest(f"invalid prefix profile on line {number}: {exc}") from exc


def run(args, target):
    check(not args.durable or args.output is not None, "durability requires --output")
    check(args.algorithm != "greedy" or args.combinations is None,
          "the combination limit applies to exact search")
    budget = Budget(args.budget, args.slots)
    limits = SearchLimits() if args.combinations is None else SearchLimits(combinations=args.combinations)
    library = PrefixCatalog.open(args.index, expected_digest=args.index_sha256)
    workload = Workload.collect(library, _read(args), minimum_saving=args.prefix_saving)
    result = plan(workload, budget, algorithm=args.algorithm, limits=limits)
    record = result.summary(inventory=args.inventory)
    if args.output is not None:
        selected = result.materialize(library)
        record["published_sha256"] = selected.write(args.output, durable=args.durable)
    emit(record)
