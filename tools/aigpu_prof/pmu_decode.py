# SPDX-License-Identifier: Apache-2.0
"""Decode the native runtime's text counter protocol, including multiplexed reports."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import shlex
from typing import Iterator

from .records import ProfileError, check, digest, read_bytes, string, uint


@dataclass(frozen=True)
class Configuration:
    sha256: str
    profile: str
    xlen: int
    clusters: int
    cores_per_cluster: int
    socket_size: int
    warps: int
    threads: int
    issue_width: int
    perf_enabled: bool
    defined: frozenset[str]

    @property
    def cores(self) -> int:
        return self.clusters * self.cores_per_cluster

    @property
    def sockets(self) -> tuple[int, ...]:
        return tuple(range(0, self.cores, self.socket_size))

    @property
    def cluster_heads(self) -> tuple[int, ...]:
        return tuple(range(0, self.cores, self.cores_per_cluster))

    def attributes(self) -> dict:
        return dict(config_sha256=self.sha256, profile=self.profile, xlen=self.xlen,
                    clusters=self.clusters, cores=self.cores, cores_per_cluster=self.cores_per_cluster,
                    socket_size=self.socket_size, warps=self.warps, threads=self.threads,
                    issue_width=self.issue_width, perf_enabled=self.perf_enabled)

    @classmethod
    def load(cls, stamp: Path) -> Configuration:
        return cls.parse(read_bytes(stamp, 1 << 20))

    @classmethod
    def parse(cls, data: bytes) -> Configuration:
        try:
            tokens = iter(shlex.split(data.decode("utf-8")))
        except ValueError as error:
            raise ProfileError(f"invalid configuration stamp: {error}") from error
        defines = {}
        for token in tokens:
            if not token.startswith(("-D", "-U")):
                continue
            option = token[:2]
            value = token[2:] or next(tokens, "")
            key, _, setting = value.partition("=")
            if not key.startswith("VX_CFG_") and key not in ("VX_PROFILE", "PERF_ENABLE"):
                continue
            if option == "-U":
                check(key not in defines, f"conflicting undefinition of {key}")
                defines[key] = None
                continue
            if key in defines:
                check(defines[key] == setting, f"conflicting definitions of {key}")
            defines[key] = setting

        def dim(key: str, upper: int) -> int:
            name = "VX_CFG_" + key
            setting = defines.get(name) or ""
            check(re.fullmatch(r"[1-9]\d{0,6}", setting, re.ASCII),
                  f"{name} must be explicit and decimal in the runtime stamp")
            return uint(int(setting), name, maximum=upper, positive=True)

        xlen = dim("XLEN", 64)
        check(xlen in (32, 64), "unsupported XLEN")
        flags = frozenset(k for k, v in defines.items() if v is not None)
        profile = string(defines.get("VX_PROFILE", "unspecified"), "configuration profile")
        config = cls(digest(data), profile, xlen, dim("NUM_CLUSTERS", 4096),
                     dim("NUM_CORES", 4096), dim("SOCKET_SIZE", 4096),
                     dim("NUM_WARPS", 4096), dim("NUM_THREADS", 4096),
                     dim("ISSUE_WIDTH", 4096), "PERF_ENABLE" in flags, flags)
        check(config.cores <= 65536, "configuration exceeds native core identifier space")
        return config


CLASSES = {
    0: "base",
    1: "core",
    3: "icache",
    4: "dcache",
    5: "l2cache",
    6: "l3cache",
    7: "mem",
    11: "tcu",
    16: "dxa",
}


@dataclass(frozen=True)
class Row:
    line: int
    core: int | None
    group: str
    fields: dict[str, int | float]


@dataclass(frozen=True)
class Sample:
    index: int
    start: int
    end: int
    rows: tuple[Row, ...]
    sha256: str

    def subset(self, group: str) -> dict[int | None, dict]:
        return {r.core: r.fields for r in self.rows if r.group == group}


# The reporting code formats each floating point field at a fixed precision.
# Match the actual grammar so a truncated line can't become a usable prefix.
_UNSIGNED = r"(?:0|[1-9][0-9]{0,19})"
_PRINT = re.compile(r"\{([a-z_0-9]+)(?:\.([1-3]))?\}")


def _compile(template: str) -> re.Pattern:
    tokens = []
    position = 0
    for variable in _PRINT.finditer(template):
        tokens.append(re.escape(template[position:variable.start()]))
        name, places = variable.groups()
        precision = r"\.[0-9]{" + places + "}" if places else ""
        tokens.append(f"(?P<{name}>{_UNSIGNED}{precision})")
        position = variable.end()
    tokens.append(re.escape(template[position:]))
    return re.compile("".join(tokens))


_SUMMARY = _compile("instrs={instructions}, cycles={cycles}, IPC={ipc.3}")
_SCHEDULER = _compile("idle={idle}%, occupancy={occupancy.1} ({occupancy_pct}%), "
                      "simt_util={simt.1} ({simt_pct}%)")
_FRONTEND = _compile("ifetch_lat={ifetch_latency.2}, load_lat={load_latency.2}, loads={loads}, stores={stores}")
_DRAM = _compile("reqs={requests} (r={reads}, w={writes}), lat={latency.1} cyc, "
                 "bank_st={bank_stalls} (utility={utility}%)")
_CACHE = ("reqs={requests}, miss_r={read_misses} (hit={read_hit}%), "
          "miss_w={write_misses} (hit={write_hit}%), evicts={evictions}")
_SHARED_CACHE = _compile(_CACHE)
_TCU = "tbuf_stalls={stalls}, tbuf_cache_hits={cache_hits}, lmem_reads={local_reads}"
_TCU_GLOBAL = _compile("total_" + _TCU.replace(", ", ", total_"))
_PATTERNS = {
    "scheduler": _SCHEDULER,
    "branches": _compile("total={total}, divergent={divergent} (rate={rate}%)"),
    "lmem": _compile("reqs={requests}, bank_stalls={bank_stalls} (utility={utility}%)"),
    "coalescer": _compile("misses={misses}"),
    "vm": _compile("tlb_reads={reads}, hit={hit}%, evicts={evictions}, ptw_walks={walks}, "
                   "ptw_avg_lat={walk_latency.2}"),
    "icache": _compile("reads={reads}, miss={misses} (hit={hit}%), mshr_st={stalls} (utility={utility}%)"),
    "dcache": _compile(_CACHE + ", bank_st={bank_stalls} (utility={utility}%)"),
    "l2cache": _SHARED_CACHE,
    "l3cache": _SHARED_CACHE,
    "tcu": _compile(_TCU),
    "dxa": _compile("transfers={transfers}, gmem_reads={global_reads}, gmem_dedup={deduplicated} "
                    "(rate={rate}%), lmem_writes={local_writes}, avg_gmem_lat={latency.1}, "
                    "noslot_stalls={slot_stalls}"),
}


def _percentages(group: str, text: str) -> dict:
    expected = ["alu", "lsu", "sfu"]
    if group == "stalls":
        expected = ["fetch", "ibuf", "scrb", "opds", *expected]
    result = {}
    for item in text.split(", "):
        field, _, raw = item.partition("=")
        check(field not in result and re.fullmatch(_UNSIGNED + "%", raw), f"invalid {group} percentage")
        result[field] = uint(int(raw[:-1]), f"{group}.{field}")
    names = expected + [v for v in ("fpu", "tcu") if v in result]
    check(list(result) == names, f"unexpected {group} fields")
    return result


def _fields(pattern: re.Pattern, body: str, name: str) -> dict:
    match = pattern.fullmatch(body)
    check(match, f"invalid {name} counter record")
    result = {}
    for key, raw in match.groupdict().items():
        if "." in raw:
            result[key] = float(raw)
        else:
            result[key] = uint(int(raw), f"{name}.{key}")
    return result


def _decode(line: int, text: str) -> Row:
    core = None
    prefix = re.match(r"core(0|[1-9][0-9]{0,4}): ", text)
    if prefix:
        core = uint(int(prefix[1]), "core id", maximum=65535)
        text = text[prefix.end():]
    if text.startswith("instrs="):
        return Row(line, core, "summary", _fields(_SUMMARY, text, "summary"))
    if core is None and text == "TCU not supported":
        return Row(line, None, "disabled.tcu", {})
    group, sep, body = text.partition(": ")
    check(sep and group, "unrecognized runtime counter line")
    if group in ("stalls", "inst_mix"):
        return Row(line, core, group, _percentages(group, body))
    if core is None and group in ("icache", "dcache", "l2cache", "l3cache") and body == "disabled":
        return Row(line, None, "disabled." + group, {})
    if group == "memory":
        if body.startswith("reqs="):
            return Row(line, core, "dram", _fields(_DRAM, body, "dram"))
        return Row(line, core, "frontend", _fields(_FRONTEND, body, "frontend"))
    pattern = _TCU_GLOBAL if core is None and group == "tcu" else _PATTERNS.get(group)
    check(pattern is not None, f"unsupported runtime counter group {group[:80]!r}")
    return Row(line, core, group, _fields(pattern, body, group))


def samples(data: bytes) -> Iterator[Sample]:
    """One global IPC record terminates each complete native dump."""
    pending = []
    seen = set()
    index = 0
    transcript = bytearray()
    line_no = 0
    cursor = 0
    while cursor < len(data):
        line_no += 1
        end = data.find(b"\n", cursor)
        if end < 0:
            end = len(data)
        raw = data[cursor:end].rstrip(b"\r")
        cursor = end + 1
        if not raw.startswith(b"PERF:"):
            continue
        check(len(raw) <= 4096 and raw.startswith(b"PERF: "), f"bad PERF line {line_no}")
        try:
            current = _decode(line_no, raw[6:].decode("ascii"))
        except (ProfileError, UnicodeError) as error:
            raise ProfileError(f"PERF line {line_no}: {error}") from error
        key = current.group, current.core
        check(key not in seen, f"duplicate PERF record at line {line_no} before summary")
        seen.add(key)
        pending.append(current)
        check(len(pending) <= 65536, "excessive counter records in one sample")
        transcript.extend(raw + b"\n")
        if current.core is None and current.group == "summary":
            index += 1
            check(index <= 65536, "too many dumps")
            yield Sample(index, pending[0].line, line_no, tuple(pending), digest(transcript))
            pending = []
            seen.clear()
            transcript.clear()
    check(not pending, "truncated counter dump after last global summary")
    check(index > 0, "no native PERF summaries found")


def load_sample(path: Path, number: int | None) -> tuple[Sample, str]:
    if number is not None:
        uint(number, "sample", positive=True)
    raw = read_bytes(path, 64 << 20)
    selected = None
    for sample in samples(raw):
        if number is None:
            check(selected is None, "multiple PERF dumps, choose --sample (one-based)")
            selected = sample
        elif sample.index == number:
            selected = sample
    check(selected is not None, f"missing sample {number}")
    return selected, digest(raw)
