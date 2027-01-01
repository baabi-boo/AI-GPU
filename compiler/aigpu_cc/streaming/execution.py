# SPDX-License-Identifier: Apache-2.0
"""Explicit reference and native runners. All variants pass admission before execution."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .. import reference, rv64
from ..ir import InvalidIR
from ..ir.types import integer

from .plan import Plan
from .receipt import Counters, Image, Recorder
from .storage import apply, destination, sources
from .traffic import Exceeded


def _arguments(plan, limits, observer):
    if type(plan) is not Plan or type(limits) is not reference.Limits:
        raise InvalidIR("expected stream plan and interpreter limits")
    if observer is not None and not callable(observer):
        raise TypeError("expected a callable progress observer")


def interpret(plan, directory, output, *, limits=reference.Limits(), observer=None):
    """Interpret the tiled graphs, including all merge arithmetic."""
    _arguments(plan, limits, observer)
    root = destination(output)
    for item in plan.variants:
        limits.check(item.graph)

    def evaluate(index, values):
        result = reference.evaluate(plan.variants[index].graph, values, limits=limits)
        return result, Counters()

    with sources(plan, directory) as store:
        trace = Recorder(plan, "reference", (), observer)
        result = apply(plan, store, root, evaluate, trace)
    return trace.receipt(result)


@dataclass(frozen=True, slots=True)
class Quota:
    """Native limits over all variants, independent of per-image RV64 options."""

    invocations: int = 1024
    launches: int = 65536
    arena_traffic: int = 32 << 30
    estimated_work: int = 1 << 37

    def __post_init__(self):
        for name, maximum in (("invocations", 1 << 20), ("launches", 1 << 28),
                              ("arena_traffic", 1 << 52), ("estimated_work", 1 << 56)):
            integer(getattr(self, name), name, 1, maximum)

    def check(self, **observations):
        for key, value in observations.items():
            bound = getattr(self, key)
            if value > bound:
                raise Exceeded(key, value, bound)


@dataclass(frozen=True, slots=True)
class Kernel:
    index: int
    invocations: int
    lowered: rv64.Plan = field(repr=False)

    @property
    def arena(self):
        return self.lowered.scheduled.plan.nbytes

    @property
    def stages(self):
        return len(self.lowered.stages)

    @property
    def wmma(self):
        return sum(stage.wmma is not None for stage in self.lowered.stages)

    @property
    def wgmma(self):
        return sum(stage.wgmma is not None for stage in self.lowered.stages)

    def describe(self):
        return {
            "variant": self.index,
            "invocations": self.invocations,
            "lowered_sha256": self.lowered.digest(),
            "stages": self.stages,
            "wmma": self.wmma,
            "wgmma": self.wgmma,
            "completions": self.lowered.completions,
            "arena": self.arena,
            "estimated_work": self.lowered.work,
        }


@dataclass(frozen=True, slots=True, init=False)
class Native:
    """RV64 plan for a tiled contraction, prepared independently of the checkpoint."""

    plan: Plan
    options: rv64.Options
    quota: Quota
    kernels: tuple[Kernel, ...]
    launches: int
    arena_traffic: int
    estimated_work: int

    def __init__(self, plan, options=rv64.Options(), *, quota=Quota()):
        if type(plan) is not Plan or type(options) is not rv64.Options or type(quota) is not Quota:
            raise InvalidIR("expected stream plan, native options and native quota")
        quota.check(invocations=plan.grid.count)
        kernels = []
        launches = arena = work = 0
        for variant in plan.variants:
            kernel = Kernel(variant.index, variant.count, rv64.lower(variant.graph, options))
            if not kernel.stages:
                raise InvalidIR(f"variant {kernel.index} has no executable RV64 stages")
            launches += variant.count*kernel.stages
            arena += 2*variant.count*kernel.arena
            work += variant.count*kernel.lowered.work
            quota.check(launches=launches, arena_traffic=arena, estimated_work=work)
            kernels.append(kernel)
        for key, value in (
                ("plan", plan), ("options", options), ("quota", quota), ("kernels", tuple(kernels)),
                ("launches", launches), ("arena_traffic", arena), ("estimated_work", work)):
            object.__setattr__(self, key, value)

    def describe(self):
        return {
            "plan_sha256": self.plan.digest(),
            "options": self.options.describe(),
            "quota": asdict(self.quota),
            "invocations": self.plan.grid.count,
            "launches": self.launches,
            "arena_traffic": self.arena_traffic,
            "estimated_work": self.estimated_work,
            "kernels": [item.describe() for item in self.kernels],
        }

    def _compile(self, cache, timeout_s, require_cached):
        modules = []
        images = []
        for item, kernel in zip(self.plan.variants, self.kernels, strict=True):
            result = cache.compile(item.graph, self.options, timeout_s=timeout_s,
                                   require_cached=require_cached)
            module = result.module
            if module.plan.digest() != kernel.lowered.digest():
                raise InvalidIR(f"inconsistent RV64 lowering for variant {item.index}")
            sites = sum(len(t.matrix_sites) for t in module.inventories)
            images.append(Image(item.index, result.entry.key, module.digest(), result.hit, sites))
            modules.append(module)
        return tuple(modules), tuple(images)

    def run(self, directory, output, cache, session, *, require_cached=False, timeout_s=120,
            check=None, limits=reference.Limits(), observer=None):
        """Compile once per variant, execute every tile on SimX and publish a checkpoint.

        'check' may specify a tolerance for per-invocation CPU comparisons
        before updating any sums. These include the residual planes. They do
        not replace independent end-to-end comparison of the final values.
        """
        _arguments(self.plan, limits, observer)
        if type(cache) is not rv64.Cache or type(session) is not rv64.Session:
            raise InvalidIR("expected a native cache and an open SimX session")
        if type(require_cached) is not bool:
            raise InvalidIR("require_cached must be boolean")
        if check is not None:
            if type(check) is not rv64.Tolerance:
                raise InvalidIR("provide a tolerance to enable per-tile verification")
            for item in self.plan.variants:
                limits.check(item.graph)
        root = destination(output)
        with sources(self.plan, directory) as store:
            modules, images = self._compile(cache, timeout_s, require_cached)
            trace = Recorder(self.plan, "simx-rv64", images, observer)

            def dispatch(index, values):
                kernel = self.kernels[index]
                result = session.run(modules[index], values, timeout_s=timeout_s)
                comparisons = ()
                if check is not None:
                    graph = self.plan.variants[index].graph
                    comparisons = rv64.compare_graph(graph, values, result.outputs, check, limits=limits)
                batches = result.metrics.batches
                return result.outputs, Counters(
                    kernel.stages, kernel.wmma, kernel.wgmma, sum(b.instructions for b in batches),
                    max(c.mcycle for c in batches[-1].cumulative),
                    len(comparisons), sum(c.exact for c in comparisons),
                    max((c.max_absolute_finite for c in comparisons), default=0.0),
                )

            checkpoint = apply(self.plan, store, root, dispatch, trace)
        return trace.receipt(checkpoint)
