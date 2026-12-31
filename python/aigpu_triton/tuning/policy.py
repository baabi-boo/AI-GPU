# SPDX-License-Identifier: Apache-2.0
"""Resource limits, correctness tolerances and the measured selection policy."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from aigpu_cc import reference, rv64
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.types import MAX_ADDRESS, check_name, integer
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.experiment import MAX_COMPILE, MAX_MEASUREMENTS, MAX_VARIANTS
from aigpu_cc.rv64.plan import LOCAL_BYTES, MAX_ARENA, MAX_STAGES, MAX_WORK

from ..contracts import flag, require
from ..kernel import Kernel
from ..signature import Kind
from .config import Config, check_axis, expansion, settings


MAX_CASES = 16
MAX_CONFIG_BYTES = 2 << 20
MAX_SPEC_BYTES = 4 << 20
OBJECTIVES = ("cycles", "tail", "instructions", "balanced")


@dataclass(frozen=True, slots=True)
class Budget:
    """Conservative limits. Racing can consume less than the reservation."""

    builds: int = 4
    repetitions: int = 3
    warmups: int = 0
    invocations: int = 64
    device_work: int = 400_000_000
    arena_traffic: int = 1 << 30
    oracle_work: int = 1_000_000_000
    corpus_bytes: int = 256 << 20
    max_arena: int = MAX_ARENA
    max_local: int = LOCAL_BYTES
    max_stages: int = MAX_STAGES
    max_source_bytes: int = 32 << 20
    image_bytes: int = 256 << 20

    def __post_init__(self):
        integer(self.builds, "compile budget", 1, MAX_COMPILE)
        integer(self.repetitions, "measurement rounds", 1, 32)
        integer(self.warmups, "warmup rounds", 0, 16)
        integer(self.invocations, "invocations", 1, MAX_MEASUREMENTS)
        integer(self.device_work, "aggregate estimated work", 1, MAX_WORK)
        integer(self.arena_traffic, "aggregate arena traffic", 1, MAX_ADDRESS)
        integer(self.oracle_work, "aggregate oracle work", 1, MAX_WORK)
        integer(self.corpus_bytes, "aggregate inputs and baseline outputs", 1, MAX_ADDRESS)
        integer(self.max_arena, "single arena bytes", 1, MAX_ARENA)
        integer(self.max_local, "CTA local memory bytes", 0, LOCAL_BYTES)
        integer(self.max_stages, "launch count", 1, MAX_STAGES)
        integer(self.max_source_bytes, "aggregate emitted source bytes", 1, MAX_ADDRESS)
        integer(self.image_bytes, "retained native artifacts", 1, MAX_ADDRESS)

    @property
    def rounds(self) -> int:
        return self.repetitions + self.warmups


@dataclass(frozen=True, slots=True)
class Race:
    """Rank by a weighted case statistic. Optionally eliminate slow candidates.

    At each cut, retain at least ceil(active / factor). Retain any other
    candidate within margin_ppm of the best measured primary statistic.
    """
    objective: str = "cycles"
    cuts: tuple[int, ...] = ()
    factor: int = 2
    margin_ppm: int = 0
    diversify: bool = True
    include_baseline: bool = True

    def __post_init__(self):
        require(type(self.objective) is str and self.objective in OBJECTIVES,
                f"expected an objective from {OBJECTIVES}")
        require(type(self.cuts) in (tuple, list) and len(self.cuts) < 32,
                "expected a bounded list of elimination rounds")
        cuts = tuple(integer(n, "elimination round", 1, 31) for n in self.cuts)
        require(cuts == tuple(sorted(set(cuts))), "elimination rounds must increase strictly")
        object.__setattr__(self, "cuts", cuts)
        integer(self.factor, "elimination factor", 2, MAX_COMPILE)
        integer(self.margin_ppm, "indifference margin in ppm", 0, 1_000_000)
        flag(self.diversify, "diversify")
        flag(self.include_baseline, "include baseline")


@dataclass(frozen=True, slots=True)
class Policy:
    """Limits and ranking shared by all configs of a tuning job."""

    budget: Budget = Budget()
    race: Race = Race()
    tolerance: rv64.Tolerance = rv64.Tolerance()
    limits: reference.Limits = reference.Limits()

    def __post_init__(self):
        require(type(self.budget) is Budget and type(self.race) is Race,
                "expected a measurement budget and racing policy")
        require(type(self.tolerance) is rv64.Tolerance and type(self.limits) is reference.Limits,
                "expected a comparison policy and reference limits")
        require(all(i < self.budget.repetitions for i in self.race.cuts),
                "elimination must precede the final round")

    @classmethod
    def parse(cls, record: dict) -> Policy:
        data = settings(record, cls)
        result = {}
        for key, kind in (("budget", Budget), ("race", Race),
                          ("tolerance", rv64.Tolerance), ("limits", reference.Limits)):
            result[key] = kind(**settings(data.get(key, {}), kind))
        return cls(**result)


@dataclass(frozen=True, slots=True)
class Space:
    """A common set of tuned names with one explicit semantic baseline."""

    configs: tuple[Config, ...]
    key: tuple[str, ...] = ()
    baseline: int = 0
    policy: Policy = Policy()

    def __post_init__(self):
        configs = check_axis(self.configs, "configuration")
        require(all(type(c) is Config for c in configs), "expected checked Config objects")
        require(type(self.key) in (tuple, list) and len(self.key) <= 128,
                "expected a sequence of tuning key names")
        key = tuple(check_name(k, "key") for k in self.key)
        integer(self.baseline, "baseline index", 0, len(configs) - 1)
        require(type(self.policy) is Policy, "expected a tuning policy")
        tuned = set(configs[self.baseline].kwargs)
        require(len(key) == len(set(key)), "repeated tuning key name")
        require(not set(key) & tuned, "the tuning key may not contain a tuned parameter")
        require(all(set(c.kwargs) == tuned for c in configs),
                "every configuration must set the same constexpr names")
        size = 0
        identities = set()
        for config in configs:
            raw = encode_json(config.describe())
            size += len(raw)
            require(size <= MAX_CONFIG_BYTES, "configuration records exceed the byte limit")
            identities.add(sha256(raw))
        require(len(configs) == len(identities), "duplicate configuration in the search")
        object.__setattr__(self, "configs", configs)
        object.__setattr__(self, "key", key)

    @property
    def tuned(self) -> tuple[str, ...]:
        return tuple(sorted(self.configs[self.baseline].kwargs))

    def validate(self, kernel: Kernel):
        require(type(kernel) is Kernel, "apply autotune outside the jit decorator")
        names = {p.name: p.kind for p in kernel.parameters}
        require(all(names.get(name) is Kind.CONSTANT for name in self.tuned),
                "only kernel constexpr parameters may be tuned")
        require(all(name in names for name in self.key), "unknown tuning key name")

    def describe(self) -> dict:
        return {
            "configs": [c.describe() for c in self.configs],
            "key": list(self.key),
            "baseline": self.baseline,
            "policy": asdict(self.policy),
        }

    @classmethod
    def parse(cls, record: dict) -> Space:
        require(type(record) is dict, "expected a search space")
        data = dict(record)
        products = data.pop("products", [])
        require(type(products) is list and len(products) <= MAX_VARIANTS,
                "expected a bounded list of configuration products")
        settings(data, cls)
        rows = data.get("configs", [])
        require(type(rows) is list and len(rows) <= MAX_VARIANTS, "expected an array of configurations")
        configs = [Config.parse(row) for row in rows]
        for item in products:
            configs.extend(expansion(item))
            require(len(configs) <= MAX_VARIANTS, "too many configurations after expansion")
        data["configs"] = tuple(configs)
        data["policy"] = Policy.parse(data.get("policy", {}))
        return cls(**data)

    def digest(self) -> str:
        return sha256(encode_json(self.describe()))
