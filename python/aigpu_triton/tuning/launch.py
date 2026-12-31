# SPDX-License-Identifier: Apache-2.0
"""Pin and run measured images against fresh inputs with one optional host update."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from aigpu_cc.ir.types import integer

from ..contracts import flag, require
from ..kernel import Kernel
from ..runtime import Executable, SimX
from .binding import Applied, Binding, finish, snapshot
from .design import BoundDesign, Design, bind_search
from .policy import Policy, Space
from .samples import Case, Corpus
from .select import Selection, select
from .store import Resolution, Store
from .study import Study


@dataclass(frozen=True, slots=True)
class Tune:
    """Launch backend for an autotuned JIT kernel. Native and study stores are independent."""

    device: SimX
    store: Store
    reuse: str = "exact"
    require_measured: bool = False
    require_cached: bool = False
    expected_sha256: str | None = None
    writeback: bool = False
    expected: Mapping[str, object] | None = None
    destination: str | Path | None = None
    timeout_s: int = 120

    def __post_init__(self):
        require(type(self.device) is SimX and self.device.cache is not None,
                "autotuned execution requires a SimX device with a native cache")
        require(type(self.store) is Store, "select a persistent study store")
        a, b = self.store.directory, self.device.cache.directory
        require(not a.is_relative_to(b) and not b.is_relative_to(a),
                "native cache and study store must be separate directories")
        require(self.reuse in ("exact", "signature"), "reuse must be exact or signature")
        flag(self.require_measured, "require_measured")
        flag(self.require_cached, "require_cached")
        flag(self.writeback, "writeback")
        integer(self.timeout_s, "individual operation timeout", 1, 86400)
        require(self.expected is None or isinstance(self.expected, Mapping), "expected results must be named")
        require(self.destination is None or isinstance(self.destination, (str, Path)),
                "expected a directory for the winning invocation")
        if self.destination is not None:
            dest = Path(self.destination).absolute()
            require(not dest.is_relative_to(a) and not dest.is_relative_to(b),
                    "use a separate output path for the winning invocation")

    def choose(self, corpus: Corpus) -> Resolution:
        return self.store.resolve(
            self.device, corpus, reuse=self.reuse, require_measured=self.require_measured,
            require_cached=self.require_cached, expected_sha256=self.expected_sha256,
            timeout_s=self.timeout_s,
        )


def load_winner(device: SimX, study: Study) -> Executable:
    """Resolve through the trusted native cache. Never load an image from the measurement directory."""
    require(type(study) is Study, "expected a verified study")
    return Binding.measured(study, study.winner).load(device, study.selection.design)


def apply(device: SimX, study: Study, case: Case, *, destination: str | Path | None = None,
          timeout_s: int = 120) -> Applied:
    """Apply a verified decision to a compatible, potentially new payload.

    Matching by a caller-selected scalar key is a performance assumption.
    Recheck semantic agreement on the actual input before and after execution.
    """
    require(type(study) is Study and type(case) is Case, "select a verified study and a checked case")
    binding = Binding.measured(study, study.winner)
    return binding.run(device, study.selection.design, case, destination=destination, timeout_s=timeout_s)


@dataclass(frozen=True, slots=True)
class TunedReport:
    decision: Resolution
    final: Applied

    @property
    def outputs(self):
        return self.final.report.outputs

    @property
    def profile(self):
        return self.final.report.profile

    @property
    def config(self):
        return self.decision.study.config

    def describe(self):
        return {"decision": self.decision.describe(), "final": self.final.describe()}


def run(bound: BoundDesign, launch: Tune) -> TunedReport:
    require(type(bound) is BoundDesign and type(launch) is Tune,
            "autotuned execution requires a bound search and a Tune backend")
    sample = snapshot(bound, launch.writeback, launch.expected)
    corpus = Corpus(bound.design, (sample,))
    decision = launch.choose(corpus)
    final = apply(launch.device, decision.study, sample, destination=launch.destination,
                  timeout_s=launch.timeout_s)
    return TunedReport(decision, finish(bound, final, launch.writeback))


@dataclass(frozen=True, slots=True)
class Autotuned:
    """An ordinary JIT kernel plus its checked cross-specialization search space."""

    kernel: Kernel
    space: Space

    def __post_init__(self):
        require(type(self.space) is Space, "expected a checked tuning space")
        self.space.validate(self.kernel)

    @property
    def name(self) -> str:
        return self.kernel.name

    def bind(self, grid, /, *args, **kwargs) -> BoundDesign:
        return bind_search(self.kernel, self.space, grid, args, kwargs)

    def design(self, grid, /, *args, **kwargs) -> Design:
        return self.bind(grid, *args, **kwargs).design

    def plan(self, grid, /, *args, **kwargs) -> Selection:
        return select(self.design(grid, *args, **kwargs))

    def __getitem__(self, grid):
        return Launcher(self, grid)


@dataclass(frozen=True, slots=True)
class Launcher:
    tuner: Autotuned
    grid: object

    def __call__(self, *args, launch: Tune, **kwargs) -> TunedReport:
        require(type(launch) is Tune, "pass Tune(device, store) to an autotuned kernel")
        bound = self.tuner.bind(self.grid, *args, **kwargs)
        return run(bound, launch)


def autotune(configs, key=(), *, baseline=0, policy: Policy = Policy()):
    """Decorate a @jit kernel with a set of measured specializations."""
    space = Space(configs, key=key, baseline=baseline, policy=policy)

    def decorate(kernel):
        return Autotuned(kernel, space)

    return decorate
