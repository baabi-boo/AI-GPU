# SPDX-License-Identifier: Apache-2.0
"""Shared argument handling for static pruning, measured tuning and evidence replay."""

from __future__ import annotations

from copy import copy
from pathlib import Path

from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments
from ..conv import Order as ConvOrder
from ..ir import InvalidIR
from ..norm import Cache as RowCache
from ..reference import Limits
from ..simt import Staging
from ..tile import Traversal
from .build import Environment
from .cache import Cache
from .compare import Tolerance
from .experiment import Budget, Design, select, sweep
from .runtime import Session
from .tune import tune, verify_measurement


def _traversal(code: str) -> Traversal:
    order, sep, size = code.partition("/")
    if not sep:
        return Traversal(order)
    if order != "grouped" or not size.isascii() or not size.isdecimal():
        raise InvalidIR("use row, column, snake or grouped/N in --traversals")
    return Traversal(order, int(size))


def _design(args) -> Design:
    selections = (
        ("widths", "block"), ("widths", "tile"), ("grids", "max_blocks"),
        ("widths", "warp_shape"), ("staging_modes", "staging"),
        ("conv_orders", "conv_order"),
        ("producer_counts", "warp_shape"), ("producer_counts", "producer_warps"),
        ("ring_sizes", "slots"), ("traversals", "tile_order"),
        ("acc_counts", "acc_registers"), ("a_sources", "a_source"),
        ("b_layouts", "b_layout"),
        ("kv_tiles", "kv_tile"), ("value_counts", "value_registers"), ("head_counts", "query_heads"),
        ("row_teams", "row_warps"), ("norm_caches", "norm_cache"),
        ("fold_teams", "fold_warps"), ("fold_chunks", "fold_chunk"),
        ("scan_chunks", "scan_chunk"),
        ("hidden_tiles", "hidden_tile"), ("column_counts", "expert_columns"), ("token_caches", "token_cache"),
    )
    for axis, option in selections:
        if getattr(args, axis) is not None and getattr(args, option) is not None:
            raise InvalidIR(f"--{axis.replace('_', '-')} conflicts with --{option.replace('_', '-')}")
    # Producer admission depends on the block width. Validate the base at
    # an actual sweep point before checking the full Cartesian product.
    seed = copy(args)
    if args.fold_precisions is not None and args.fold_wide:
        raise InvalidIR("--fold-precisions conflicts with --fold-wide")
    if args.scan_precisions is not None and args.scan_wide:
        raise InvalidIR("--scan-precisions conflicts with --scan-wide")
    if args.fold or args.scan:
        seed.cooperative_default = False
    if args.fold_teams is not None:
        seed.fold_warps = args.fold_teams[0]
    if args.widths is not None:
        seed.block = args.widths[0]
    if args.producer_counts is not None:
        seed.producer_warps = args.producer_counts[0]
    if args.row_teams is not None:
        seed.row_warps = args.row_teams[0]
    options = args.make_options(seed)
    orders = None if args.traversals is None else tuple(map(_traversal, args.traversals))
    tokens = None if args.token_caches is None else tuple(t == "local" for t in args.token_caches)
    wide = None if args.fold_precisions is None else tuple(p == "fp64" for p in args.fold_precisions)
    scan_wide = None if args.scan_precisions is None else tuple(p == "fp64" for p in args.scan_precisions)
    variants = sweep(options, widths=args.widths, grids=args.grids, slots=args.ring_sizes,
                     orders=orders, staging=args.staging_modes, producers=args.producer_counts,
                     accumulators=args.acc_counts, a_sources=args.a_sources, b_layouts=args.b_layouts,
                     key_tiles=args.kv_tiles, value_registers=args.value_counts, head_counts=args.head_counts,
                     hidden_tiles=args.hidden_tiles, expert_columns=args.column_counts, cache_tokens=tokens,
                     fold_warps=args.fold_teams, chunks=args.fold_chunks, wide=wide,
                     scan_chunks=args.scan_chunks, scan_wide=scan_wide,
                     row_warps=args.row_teams, caches=args.norm_caches, conv_orders=args.conv_orders)
    budget = Budget(args.compile_count, args.repetitions, args.total_work, args.total_arena_bytes)
    accuracy = Tolerance(args.rtol, args.atol, args.equal_nan)
    reference = Limits(max_elements=args.reference_elements, max_work=args.reference_work,
                       max_attention_scores=args.reference_attention_scores)
    return Design(_load_graph(args), variants, budget, accuracy, reference)


def _run(args):
    design = _design(args)
    if args.command == "prune":
        _print(select(design).describe())
        return
    inputs = _read_arguments(design.graph, args)
    if args.command == "measure":
        env = Environment.open(args.build, args.runtime)
        cache = Cache(args.cache, env)
        with Session(env, build_timeout_s=args.timeout) as session:
            report = tune(design, inputs, cache, session, args.output,
                          require_cached=args.require_cached, timeout_s=args.timeout)
    else:
        report = verify_measurement(design, inputs, args.measurement,
                                    expected_sha256=args.sha256, timeout_s=args.timeout)
    _print(report.summary())


def _axes(parser):
    axes = parser.add_argument_group("launch sweep")
    axes.add_argument("--widths", type=int, nargs="+", action=_Once, help="CTA widths")
    axes.add_argument("--grids", type=int, nargs="+", action=_Once, help="maximum CTA counts")
    axes.add_argument("--ring-sizes", type=int, nargs="+", action=_Once, help="panel slot counts")
    axes.add_argument("--traversals", nargs="+", action=_Once, help="row, column, snake or grouped/N")
    axes.add_argument("--conv-orders", nargs="+", action=_Once, choices=[s.value for s in ConvOrder],
                      help="implicit convolution inner loop orders")
    axes.add_argument("--staging-modes", nargs="+", action=_Once, choices=[s.value for s in Staging],
                      help="compare WMMA operand placements")
    axes.add_argument("--producer-counts", nargs="+", type=int, action=_Once,
                      help="dedicated copy warps within each fixed block width")
    axes.add_argument("--acc-counts", nargs="+", type=int, action=_Once, choices=(8, 16, 32),
                      help="WGMMA accumulator counts")
    axes.add_argument("--a-sources", nargs="+", action=_Once, choices=("block", "linear", "register"),
                      help="WGMMA A sources")
    axes.add_argument("--b-layouts", nargs="+", action=_Once, choices=("block", "linear"),
                      help="WGMMA B descriptor layouts")
    axes.add_argument("--kv-tiles", nargs="+", type=int, action=_Once, help="attention panel sizes")
    axes.add_argument("--value-counts", nargs="+", type=int, action=_Once, help="value registers per lane")
    axes.add_argument("--head-counts", nargs="+", type=int, action=_Once, help="query heads per CTA")
    axes.add_argument("--row-teams", nargs="+", type=int, action=_Once, help="warps per normalization row")
    axes.add_argument("--fold-teams", nargs="+", type=int, action=_Once, help="warps per reduction row")
    axes.add_argument("--fold-chunks", nargs="+", type=int, action=_Once, help="reduction packet widths")
    axes.add_argument("--scan-chunks", nargs="+", type=int, action=_Once, help="scan packet widths")
    axes.add_argument("--scan-precisions", nargs="+", choices=("fp32", "fp64"), action=_Once,
                      help="scan accumulation precisions")
    axes.add_argument("--fold-precisions", nargs="+", choices=("fp32", "fp64"), action=_Once,
                      help="reduction accumulator precisions")
    axes.add_argument("--norm-caches", nargs="+", choices=[c.value for c in RowCache], action=_Once,
                      help="normalization LMEM cache placements")
    axes.add_argument("--hidden-tiles", nargs="+", type=int, action=_Once, help="expert hidden band sizes")
    axes.add_argument("--column-counts", nargs="+", type=int, action=_Once, help="expert outputs per thread")
    axes.add_argument("--token-caches", nargs="+", choices=("stream", "local"), action=_Once,
                      help="placements for tokens in expert contractions")
    axes.add_argument("--compile-count", type=int, default=Budget().compile_count,
                      help="maximum selected native variants, including cache hits")
    axes.add_argument("--repetitions", type=int, default=Budget().repetitions)
    axes.add_argument("--total-work", type=int, default=Budget().work,
                      help="aggregate estimated device work for all selected invocations")
    axes.add_argument("--total-arena-bytes", type=int, default=Budget().arena_bytes,
                      help="aggregate input and returned arena byte budget")


def _comparison(parser):
    policy = parser.add_argument_group("reference contract")
    policy.add_argument("--rtol", type=float, default=0)
    policy.add_argument("--atol", type=float, default=0)
    policy.add_argument("--equal-nan", action="store_true")
    policy.add_argument("--reference-elements", type=int, default=Limits().max_elements)
    policy.add_argument("--reference-work", type=int, default=Limits().max_work)
    policy.add_argument("--reference-attention-scores", type=int, default=Limits().max_attention_scores)


def add_commands(command, source_options, options, build, output):
    for name, help_text in (
        ("prune", "select a bounded cooperative tuning experiment without executing any program"),
        ("measure", "build, run, verify and rank selected cooperative variants on SimX"),
        ("verify-measurement", "repeat the comparisons and rank validated SimX evidence"),
    ):
        parser = command(name, _run, help_text)
        source_options(parser)
        parser.set_defaults(cooperative_default=True, make_options=options)
        _axes(parser)
        _comparison(parser)
        if name == "prune":
            continue
        _input_options(parser, bundle=False)
        if name == "measure":
            build(parser)
            output(parser)
            parser.add_argument("--cache", type=Path, required=True, action=_Once,
                                help="private native module cache")
            parser.add_argument("--require-cached", action="store_true")
        else:
            parser.add_argument("--measurement", type=Path, required=True, action=_Once)
            parser.add_argument("--sha256", action=_Once, help="require this measurement digest")
            parser.add_argument("--timeout", type=int, default=30, help="per-module verifier budget")
