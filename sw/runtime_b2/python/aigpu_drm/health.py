# SPDX-License-Identifier: Apache-2.0
"""Simulated sensors, error accounting, sticky quarantine and administrative recovery."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum, IntFlag

from . import _abi as a
from ._base import bounded, checked, flag, number
from .config import PUBLIC


class Sensors(IntFlag):
    DIE0 = 1
    DIE1 = 2
    HBM0 = 4
    HBM1 = 8
    POWER = 16
    FAN = 32
    VCORE = 64
    CLOCK = 128
    TEMPERATURE = DIE0 | DIE1 | HBM0 | HBM1
    ALL = TEMPERATURE | POWER | FAN | VCORE | CLOCK


class ErrorKind(IntEnum):
    CORRECTED = 1
    UNCORRECTABLE = 2
    SCRUBBED = 3
    POISON = 4


class Unit(IntEnum):
    CLUSTER = 1
    CACHE = 2
    CHANNEL = 3


class Reason(IntFlag):
    THERMAL = 1
    GAP = 2
    SOURCE = 4


@dataclass(frozen=True)
class Limits:
    """Board sensors and thresholds. Disabled sensors require zero limits."""

    sensors: Sensors = Sensors.ALL
    ecc: bool = True
    warm_mc: int = 80000
    critical_mc: int = 95000
    hysteresis_mc: int = 3000
    power_limit_uw: int = 300000000
    power_hysteresis_uw: int = 10000000

    def _record(self):
        return a.Limits(
            number(checked(self.sensors, Sensors), "sensors", 255),
            flag(self.ecc, "ecc"),
            number(self.warm_mc, "warm_mc", 150000),
            number(self.critical_mc, "critical_mc", 150000),
            number(self.hysteresis_mc, "hysteresis_mc", 150000),
            number(self.power_limit_uw, "power_limit_uw", 2000000000),
            number(self.power_hysteresis_uw, "power_hysteresis_uw", 2000000000), 0,
        )

    @classmethod
    def _load(cls, value):
        return cls(Sensors(value.sensors), bool(value.features & 1), value.warm_mc, value.critical_mc,
                   value.hysteresis_mc, value.power_limit_uw, value.power_hysteresis_uw)


@dataclass(frozen=True)
class Ecc:
    """One sample's error delta. Row is a diagnostic index local to its source."""

    kind: ErrorKind
    unit: Unit
    index: int
    count: int = 1
    syndrome: int = 0
    row: int = 0

    def _store(self, target):
        target.ecc = checked(self.kind, ErrorKind)
        target.unit = checked(self.unit, Unit)
        target.index = number(self.index, "index", 63)
        target.count = number(self.count, "count", PUBLIC, 1)
        target.syndrome = number(self.syndrome, "syndrome", PUBLIC)
        target.row = number(self.row, "row")

    @classmethod
    def _load(cls, value):
        if not value.ecc:
            return None
        return cls(ErrorKind(value.ecc), Unit(value.unit), value.index, value.count, value.syndrome, value.row)


@dataclass(frozen=True)
class Sample:
    """Input values in sensor units. None denotes an unavailable reading."""

    sequence: int
    timestamp_ns: int
    temperature_mc: tuple[int | None, ...] = (None, None, None, None)
    power_uw: int | None = None
    fan_rpm: int | None = None
    vcore_mv: int | None = None
    clock_khz: int | None = None
    ecc: Ecc | None = None

    def _record(self):
        result = a.Sample()
        result.sequence = number(self.sequence, "sequence", minimum=1)
        result.timestamp_ns = number(self.timestamp_ns, "timestamp_ns")
        temperatures = bounded(self.temperature_mc, 4)
        if len(temperatures) != 4:
            raise ValueError("specify four thermometer readings, using None for unavailable values")
        for index, reading in enumerate(temperatures):
            if reading is not None:
                result.valid |= 1 << index
                result.temperature_mc[index] = number(reading, "temperature_mc", 150000, -40000)
        for sensor, label, maximum in (
            (Sensors.POWER, "power_uw", 2000000000),
            (Sensors.FAN, "fan_rpm", 200000),
            (Sensors.VCORE, "vcore_mv", 5000),
            (Sensors.CLOCK, "clock_khz", 10000000),
        ):
            value = getattr(self, label)
            if value is not None:
                result.valid |= sensor
                setattr(result, label, number(value, label, maximum))
        if self.ecc is not None:
            checked(self.ecc, Ecc)._store(result)
        return result

    @classmethod
    def _load(cls, value):
        temps = tuple(t if value.valid & (1 << i) else None for i, t in enumerate(value.temperature_mc))
        return cls(value.sequence, value.timestamp_ns, temps,
                   value.power_uw if value.valid & Sensors.POWER else None,
                   value.fan_rpm if value.valid & Sensors.FAN else None,
                   value.vcore_mv if value.valid & Sensors.VCORE else None,
                   value.clock_khz if value.valid & Sensors.CLOCK else None,
                   Ecc._load(value))


@dataclass(frozen=True)
class Quarantine:
    clusters: int = 0
    cache_banks: int = 0
    channels: int = 0
    reasons: Reason = Reason(0)

    def _record(self):
        return a.Quarantine(number(self.clusters, "clusters"), number(self.cache_banks, "cache_banks"),
                            number(self.channels, "channels"), number(checked(self.reasons, Reason), "reasons", 7), 0)

    @classmethod
    def _load(cls, value):
        return cls(value.clusters, value.cache_banks, value.channels, Reason(getattr(value, "global")))


@dataclass(frozen=True)
class Observation:
    """An accepted report. Its quarantine predates any later administrative recovery."""

    sample: Sample
    quarantined: Quarantine
    revision: int
    generation: int
    ticket: int
    gap: int
    warm: Sensors
    critical: Sensors
    power_alarm: bool
    affected_slices: int

    @classmethod
    def _load(cls, value):
        if not value.ticket:
            return None
        return cls(Sample._load(value.sample), Quarantine._load(value.quarantined), value.revision,
                   value.generation, value.ticket, value.gap, Sensors(value.warm), Sensors(value.critical),
                   bool(value.power_alarm), value.affected_slices)


@dataclass(frozen=True)
class Health:
    """Immutable generation guard. A stale observation cannot authorize a later recovery."""

    limits: Limits
    last: Observation | None
    quarantined: Quarantine
    revision: int
    generation: int
    corrected: int
    uncorrectable: int
    scrubbed: int
    poisoned: int
    recoveries: int
    read_errors: int
    source_status: int
    _api: object = field(repr=False)
    _owner: int = field(repr=False)
    _wire: bytes = field(repr=False)

    @classmethod
    def _load(cls, api, owner, value):
        return cls(Limits._load(value.limits), Observation._load(value.last), Quarantine._load(value.quarantined),
                   value.revision, value.generation, value.corrected, value.uncorrectable, value.scrubbed,
                   value.poisoned, value.recoveries, value.read_errors, value.source_status, api, owner, bytes(value))

    def _record(self, api, owner):
        if api is not self._api or owner != self._owner:
            raise ValueError("health belongs to another file")
        return a.Health.from_buffer_copy(self._wire)
