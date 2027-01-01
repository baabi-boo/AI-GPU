# SPDX-License-Identifier: Apache-2.0
"""Explicit ragged launches, optional scheduled host replay and restricted measured dispatch."""

from __future__ import annotations

from aigpu_cc import reference, rv64
from aigpu_cc.ir import fingerprint

from .. import tuning
from ..contracts import require
from ..runtime import Native, Reference, default_options
from .program import Call, Program
from .result import Assembly, NativeRun, Receipt, Result
from .search import Decision, Search


def _receipt(index, compilation, plan=None, native=None):
    return Receipt(index, compilation.key(), fingerprint(compilation.graph),
                   None if plan is None else plan.digest(),
                   None if plan is None else tuning.Rows.inspect(plan), native)


def _record(index, report, builder, *, tuned=False):
    if report.result is None:
        receipt = _receipt(index, report.compilation)
    else:
        native = NativeRun.of(report, tuned=tuned)
        receipt = _receipt(index, report.compilation, report.executable.module.plan, native)
    builder.add(report.outputs, receipt)


def _signatures(program):
    seen = set()
    for tile in program.layout.tiles:
        if tile.geometry not in seen:
            yield tile.ordinal
            seen.add(tile.geometry)


def _schedule(variant, config):
    require(type(config) is tuning.Config and not config.kwargs,
            "expected a schedule with no kernel constexpr overrides")
    return rv64.lower(variant.graph, config.options(variant))


def lower(program: Program, ordinal: int, *, config: tuning.Config | None = None):
    """Select the exact tile plan, without a device session or measuring schedules."""
    require(type(program) is Program, "expected a ragged program")
    variant = program.specialize(ordinal)
    return _schedule(variant, program.config() if config is None else config)


def explain(program: Program, *, config: tuning.Config | None = None):
    """Aggregate per-geometry launches, utilization and communication pressure."""
    require(type(program) is Program, "expected a ragged program")
    items = []
    counts = {}
    for tile in program.layout.tiles:
        counts[tile.geometry] = counts.get(tile.geometry, 0)+1
    for ordinal in _signatures(program):
        plan = lower(program, ordinal, config=config)
        tile = program.tile(ordinal)
        rows = tuning.Rows.inspect(plan)
        items.append({
            "geometry": tile.geometry, "launches": counts[tile.geometry],
            "stages": len(plan.stages), "plan_sha256": plan.digest(),
            "dense_payload_bytes": program.signature.staging.bytes_per_program(tile.width)*tile.programs,
            "cooperative": rows.describe(),
        })
    def total(name):
        return sum(record["launches"]*record["cooperative"][name] for record in items)
    layout = program.layout
    return {
        "format": "aigpu.ragged.execution.v1",
        "program_sha256": program.digest(), "groups": items,
        "launches": len(layout.tiles),
        "kernel_stages": sum(x["launches"]*x["stages"] for x in items),
        "dense_payload_bytes": sum(x["launches"]*x["dense_payload_bytes"] for x in items),
        "live_fraction": layout.shape.elements/layout.selected.cells,
        "issued_scalar_slots": total("issued_scalar_slots"),
        "live_scalar_slots": total("live_scalar_slots"),
        "shift_words": total("shift_words"), "blocked_warps": total("blocked_warps"),
        "local_exchange": total("local_exchange"),
    }


def _simulate(call, index, config, limits, builder):
    bound = call.bind(index)
    kernel = bound.compilation
    plan = _schedule(kernel, config)
    values = kernel.inputs(bound.arguments)
    scheduled = rv64.replay_scheduled(plan, values, limits=limits)
    builder.add(kernel.outputs(scheduled.outputs), _receipt(index, kernel, plan))


def simulate(call: Call, *, config: tuning.Config | None = None,
             limits: reference.Limits = reference.Limits()) -> Result:
    """Replay the cooperative lane and warp arithmetic on the host."""
    require(type(call) is Call and type(limits) is reference.Limits, "expected a call and CPU limits")
    policy = call.program.config() if config is None else config
    builder = Assembly(call)
    for tile in call.program.layout.tiles:
        _simulate(call, tile.ordinal, policy, limits, builder)
    return builder.finish("scheduled")


def _ordinary(call, launch):
    program = call.program
    native = type(launch) is Native
    if native:
        require(launch.expected_module is None and launch.destination is None,
                "a multi-tile launch cannot use one pinned image or one destination")
    # Admit the complete static family before executing its first member.
    # The JIT's bounded cache may re-specialize a shape on the second pass.
    for index in _signatures(program):
        kernel = program.specialize(index)
        if native:
            options = default_options(kernel) if launch.options is None else launch.options
            rv64.lower(kernel.graph, options)
        else:
            launch.limits.check(kernel.graph)
    builder = Assembly(call)
    for tile in program.layout.tiles:
        _record(tile.ordinal, call.bind(tile.ordinal).run(launch), builder)
    return builder.finish("simx-rv64" if native else "reference")


def _apply(call, index, launch, study, builder):
    case = tuning.Case.snapshot(study.selection.design, call.bind(index).arguments)
    applied = tuning.apply(launch.device, study, case, timeout_s=launch.timeout_s)
    _record(index, applied.report, builder, tuned=True)


def _tuned(call, launch, search):
    require(type(search) is Search, "a Tune launch requires a ragged search")
    require(launch.expected is None and launch.expected_sha256 is None and launch.destination is None,
            "single-study pins, expected buffers and destinations cannot be shared between tiles")
    calibration = search.plan(call.program)
    builder = Assembly(call)
    decisions = []
    for group in calibration.groups:
        choice = launch.choose(calibration.corpus(call, group))
        decisions.append(Decision.of(group, choice))
        for index in group.ordinals:
            _apply(call, index, launch, choice.study, builder)
    return builder.finish("tuned-simx-rv64", decisions)


def execute(call: Call, *, launch: Reference | Native | tuning.Tune, search: Search | None = None) -> Result:
    """Commit one logical output after every required tile and check succeeds."""
    require(type(call) is Call and type(launch) in (Reference, Native, tuning.Tune),
            "select a ragged call and a Reference, SimX or Tune launch")
    require(not launch.writeback, "compressed results are returned separately")
    if type(launch) is tuning.Tune:
        return _tuned(call, launch, search)
    require(search is None, "provide a Tune launch to search schedules")
    return _ordinary(call, launch)
