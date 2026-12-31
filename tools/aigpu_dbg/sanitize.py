# SPDX-License-Identifier: Apache-2.0
"""Replay explicit allocation/synchronization events or inspect a native SimX trace."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path

from .access import classify, lane_accesses
from .address_space import AddressSpace, Allocation, label, unsigned
from .binary import DebugError, require
from .races import Actor, Detector
from .registers import finite_text, scalar, width_of


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON field {key!r}")
        result[key] = value
    return result


def _constant(name):
    raise DebugError(f"invalid numeric literal {name!r}")


def read_record(text):
    try:
        result = json.loads(text, object_pairs_hook=_unique, parse_constant=_constant)
    except (RecursionError, ValueError) as exc:
        raise DebugError(f"invalid JSON: {exc}") from exc
    require(isinstance(result, dict), "expected a JSON object")
    return result


def events(path, *, limit=1000000):
    source = Path(path)
    require(source.is_file(), f"{path} must be a regular file")
    total = 0
    with source.open("rb") as file:
        for number, raw in enumerate(iter(lambda: file.readline(1048577), b""), 1):
            total += len(raw)
            require(total <= 512 << 20 and number <= limit, "event stream exceeds budget")
            require(len(raw) <= 1048576, f"event line {number} too long")
            if raw.strip():
                try:
                    yield number, read_record(raw)
                except DebugError as exc:
                    raise DebugError(f"{path}:{number}: {exc}") from exc


def _check_fields(obj, required, optional=()):
    missing = set(required) - obj.keys()
    extra = obj.keys() - ({"event"} | set(required) | set(optional))
    require(not missing, f"missing fields {sorted(missing)}")
    require(not extra, f"unexpected fields {sorted(extra)}")


def _optional_pc(record):
    return unsigned(record["pc"], "program counter") if "pc" in record else None


def _flag(record, name, default):
    value = record.get(name, default)
    require(type(value) is bool, f"invalid {name} flag")
    return value


@dataclass(frozen=True, slots=True)
class Finding:
    code: str
    line: int
    actor: str | None
    pc: int | None
    details: dict


class Report:
    def __init__(self, limit=128):
        require(1 <= limit <= 100000, "finding limit out of range")
        self.limit = limit
        self.findings = []
        self.counts = Counter()
        self.coverage = Counter()
        self.warnings = []

    def add(self, code, line, actor, pc, **details):
        self.counts[code] += 1
        if len(self.findings) < self.limit:
            self.findings.append(Finding(code, line, str(actor) if actor else None, pc, details))

    def warn(self, message):
        if message not in self.warnings:
            self.warnings.append(message)

    @property
    def total(self):
        return sum(self.counts.values())

    def as_record(self):
        return {"schema": "aigpu.debug.sanitizer.v1", "findings": [asdict(x) for x in self.findings],
                "counts": dict(self.counts), "total": self.total, "coverage": dict(self.coverage),
                "omitted": self.total - len(self.findings), "limitations": self.warnings[:]}


def inspect_scalar(report, value, kind, *, line, actor=None, pc=None, register=None,
                   component=0, subnormals=False):
    require(kind in ("f16", "bf16", "f32", "f64"), "need floating point interpretation")
    width = width_of(kind)
    raw = unsigned(value, "floating-point bits", maximum=(1 << width) - 1)
    number = scalar(raw, kind)
    report.coverage["floating_values"] += 1
    minimum = {"f16": 2.0 ** -14, "bf16": 2.0 ** -126, "f32": 2.0 ** -126, "f64": 2.0 ** -1022}
    if math.isnan(number):
        code = "nan"
    elif math.isinf(number):
        code = "infinity"
    elif subnormals and 0 < abs(number) < minimum[kind]:
        code = "subnormal"
    else:
        return
    report.add(code, line, actor, pc, dtype=kind, bits=f"0x{raw:0{width // 4}x}",
               value=finite_text(number), component=component, register=register)


class Sanitizer:
    def __init__(self, allocations=(), *, races=True, initialization=True, subnormals=False, limit=128):
        self.address_space = AddressSpace(allocations)
        self.detector = Detector() if races else None
        self.initialization = initialization
        self.subnormals = subnormals
        self.report = Report(limit)
        self.last_line = 0
        self._tokens = {}
        if not races:
            self.report.warn("Race detection was disabled.")
        if not initialization:
            self.report.warn("Initialization state was not checked.")

    def access(self, actor, address, size, *, read, write, line, pc=None, atomic=False,
               alignment=1, allocation=None, space="global", owner="", bounds=True):
        report = self.report
        report.coverage["accesses"] += 1
        if read:
            report.coverage["read_bytes"] += size
        if write:
            report.coverage["written_bytes"] += size
        require(0 < size <= 4096, "access size must be in [1,4096]")
        if bounds:
            faults = self.address_space.check(address, size, read=read, write=write, alignment=alignment,
                                               space=space, owner=owner, allocation=allocation,
                                               initialize=True, track=self.initialization)
            report.coverage["bounds_checked"] += 1
            for fault in faults:
                report.add(fault.reason, line, actor, pc, address=fault.address,
                           size=fault.size, allocation=fault.allocation, offset=fault.offset)
            if any(fault.reason != "uninitialized" for fault in faults):
                return
            area = self.address_space.resolve(address, space=space, owner=owner)
            domain = self.address_space.generation[area.name]
        else:
            domain = (space, owner)
            if address + size > 1 << 64:
                report.add("address-overflow", line, actor, pc, address=address, size=size)
                return
            if address % alignment:
                report.add("misaligned", line, actor, pc, address=address, size=size)
        if self.detector:
            races = self.detector.access(actor, address, size, read=read, write=write, domain=domain,
                                         atomic=atomic, line=line, pc=pc)
            report.coverage["race_checked"] += 1
            for race in races:
                report.add("possible-race", line, actor, pc, conflict=race.as_record())

    def consume(self, obj, line):
        require(type(line) is int and line > self.last_line, "events out of order")
        self.last_line = line
        self.report.coverage["events"] += 1
        kind = label(obj.get("event"), "event")
        if kind == "alloc":
            area = Allocation.from_record({k: v for k, v in obj.items() if k != "event"})
            self.address_space.add(area)
            self.report.coverage["allocations"] += 1
        elif kind == "free":
            _check_fields(obj, ("name",))
            name = label(obj.get("name"), "allocation name")
            if name not in self.address_space.live:
                self.report.add("invalid-free", line, None, None, allocation=name)
                return
            if self.detector:
                self.detector.discard(self.address_space.generation[name])
            self.address_space.release(name)
            self.report.coverage["releases"] += 1
        elif kind in ("read", "write", "update"):
            _check_fields(obj, ("actor", "address", "size"),
                          ("pc", "allocation", "space", "owner", "atomic", "alignment"))
            name = label(obj["allocation"], "allocation") if "allocation" in obj else None
            space = label(obj.get("space", "global"), "space")
            owner = label(obj["owner"], "owner") if "owner" in obj else ""
            self.access(Actor.parse(obj["actor"]), unsigned(obj["address"], "address"),
                        unsigned(obj["size"], "size"), read=kind != "write", write=kind != "read",
                        line=line, pc=_optional_pc(obj), atomic=_flag(obj, "atomic", False),
                        alignment=unsigned(obj.get("alignment", 1), "alignment"),
                        allocation=name, space=space, owner=owner)
        elif kind in ("signal", "wait", "retire"):
            _check_fields(obj, ("token",) if kind == "retire" else ("token", "actor"))
            token = label(obj["token"], "token")
            if kind == "retire":
                require(token in self._tokens, "cannot retire unknown token")
                del self._tokens[token]
                if self.detector:
                    self.detector.clocks.retire(token)
            else:
                actor = Actor.parse(obj["actor"])
                if kind == "signal":
                    require(token not in self._tokens, "duplicate token")
                    self._tokens[token] = line
                    if self.detector:
                        self.detector.clocks.signal(actor, token)
                else:
                    require(token in self._tokens, "wait for unknown signal")
                    if self.detector:
                        self.detector.clocks.wait(actor, token)
            self.report.coverage["synchronization"] += 1
        elif kind == "barrier":
            _check_fields(obj, ("actors",))
            require(isinstance(obj["actors"], list) and obj["actors"], "expected barrier member list")
            actors = [Actor.parse(actor) for actor in obj["actors"]]
            require(len(actors) == len(set(actors)), "duplicate barrier member")
            if self.detector:
                self.detector.clocks.barrier(actors)
            self.report.coverage["synchronization"] += 1
        elif kind == "value":
            _check_fields(obj, ("bits", "dtype"), ("actor", "pc", "register"))
            actor = Actor.parse(obj["actor"]) if "actor" in obj else None
            register = label(obj["register"], "register") if "register" in obj else None
            inspect_scalar(self.report, obj["bits"], obj["dtype"], actor=actor, line=line,
                           pc=_optional_pc(obj), register=register, subnormals=self.subnormals)
        else:
            raise DebugError(f"unknown event {kind!r}")

    def run(self, inputs, *, leaks=False):
        for line, obj in inputs:
            try:
                self.consume(obj, line)
            except DebugError as exc:
                raise DebugError(f"event {line}: {exc}") from exc
        require(self.last_line > 0, "empty event stream")
        if leaks:
            for area in self.address_space.live.values():
                self.report.add("live-allocation", self.last_line, None, None, name=area.name,
                                address=area.base, size=area.size)
        return self.report


def _scalar_result(item):
    name = item.mnemonic
    if name in ("FLW", "C.FLW", "C.FLWSP"):
        return "f32"
    if name in ("FLD", "C.FLD", "C.FLDSP"):
        return "f64"
    if name == "FLH":
        return "f16"
    parts = name.split(".")
    if len(parts) < 2 or parts[0] not in (
        "FADD", "FSUB", "FMUL", "FDIV", "FMADD", "FMSUB", "FNMSUB", "FNMADD",
        "FSQRT", "FMIN", "FMAX", "FSGNJ", "FSGNJN", "FSGNJX", "FCVT",
    ):
        return None
    return {"S": "f32", "D": "f64", "H": "f16"}.get(parts[1])


def inspect_trace(trace, allocations=(), *, races=False, subnormals=False, natural_alignment=False,
                  limit=128, local_range=None):
    """Only explicit LSU request records supply addresses. Report any missing coverage."""
    sanitizer = Sanitizer(allocations, races=races, initialization=False, limit=limit)
    bounds = bool(sanitizer.address_space.live)
    report = sanitizer.report
    if not bounds:
        report.warn("No allocation map. Unmapped and out-of-bounds addresses were not checked.")
    if races:
        report.warn("Native traces lack complete synchronization edges. Conflicts need replay with explicit events.")
    if trace.issues:
        report.warn("Some records could not be correlated. Inspect the trace diagnostics.")
    report.warn("Only scalar floating-point writebacks with identifiable formats are interpreted.")
    accesses = []
    for item in trace.instructions:
        dtype = _scalar_result(item)
        for event in item.registers:
            if not event.destination or not event.name.startswith("f"):
                continue
            if not dtype:
                report.coverage["untyped_float_packets"] += 1
                continue
            for lane, value in enumerate(event.values):
                if value is None:
                    continue
                actor = Actor(item.core, item.warp, lane, item.launch.line if item.launch else 0)
                inspect_scalar(report, value & ((1 << width_of(dtype)) - 1), dtype,
                               actor=actor, pc=item.pc, line=event.line, register=event.name,
                               subnormals=subnormals)
        if not item.requests:
            continue
        if classify(item) is None or any(len(req.addresses) != item.width for req in item.requests):
            report.coverage["uninterpreted_memory_packets"] += len(item.requests)
            continue
        accesses.extend(lane_accesses(item))
        require(len(accesses) <= 2000000, "too many lane accesses")
    if report.coverage["uninterpreted_memory_packets"]:
        report.warn("Some LSU widths or lane mappings could not be inferred.")
    for event in sorted(accesses, key=lambda x: x.line):
        local = local_range and local_range[0] <= event.address < local_range[1]
        op = event.operation
        sanitizer.access(event.actor, event.address, op.width, read=op.read, write=op.write,
                         atomic=op.atomic, line=event.line, pc=event.pc, bounds=bounds,
                         alignment=op.width if natural_alignment or op.atomic else 1,
                         space="local" if local else "global",
                         owner=f"{event.actor.core}/{event.cta}" if local else "")
    return report
