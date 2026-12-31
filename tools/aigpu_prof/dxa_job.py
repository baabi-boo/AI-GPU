# SPDX-License-Identifier: Apache-2.0
"""Read a signed matrix report without opening paths or running commands named in it."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from sw.tools.dxa_int8_gemm.dxa_gemm.monitor import fragments
from sw.tools.dxa_int8_gemm.dxa_gemm.tiles import Shape, Tile
from sw.tools.dxa_int8_gemm.dxa_gemm.wire import FIRST, SECOND

from .records import (ProfileError, check, digest, hex_id, mapping, parse_json,
                      read_bytes, same, sequence, uint)


@dataclass(frozen=True)
class Instrumentation:
    retire: bool
    windows: bool
    failure: bool
    error_revoke: bool

    @classmethod
    def parse(cls, options) -> Instrumentation:
        if options == ["--second-result-host"]:
            return cls(False, False, False, False)
        if options == ["--second-tmem-lease-retire"]:
            return cls(True, False, False, False)
        steps = ["--second-source-windows", "--second-read-failure", "--second-source-error-revoke"]
        sequence(options, "model.options", 3, minimum=1)
        same(options, steps[:len(options)], "model.options")
        return cls(True, True, len(options) > 1, len(options) > 2)


@dataclass(frozen=True)
class Slot:
    tile: Tile | None
    rows: int
    depth: int
    columns: int
    size: int
    deflate_type: int
    source: int
    tail_blocks: tuple[str, ...]
    image_sha256: str
    gzip_sha256: str
    payload_sha256: str | None

    @property
    def ops(self) -> int:
        return 2 * self.rows * self.depth * self.columns

    @property
    def live_bytes(self) -> int:
        return self.depth * (self.rows + self.columns)

    @property
    def reads(self) -> int:
        return len(fragments(self.source, self.size))

    @property
    def partial_bytes(self) -> int:
        return 4 * self.rows * self.columns

    @classmethod
    def parse(cls, item: dict, shape: Shape, tile: Tile | None, index: int,
              failed: bool, encoding: str) -> Slot:
        dims = tile.extent(shape) if tile else (0, 0, 0)
        name = f"slot {index + 1}"
        mapping(item, name)
        origin = asdict(tile) if tile else None
        same(item.get("origin"), origin, f"{name}.origin")
        same(item["padding"], not tile, f"{name}.padding")
        same(item["identity"], asdict((FIRST, SECOND)[index]), f"{name}.identity")
        same(item["logical"], dict(zip(("m", "k", "n"), dims)), f"{name}.logical")
        source = (0x25F, 0x240)[index]
        same(item["source_begin"], source, f"{name}.source_begin")
        size = uint(item["gzip_bytes"], f"{name}.gzip_bytes", maximum=0x300 - 0x25F)
        check(size >= 20, "gzip member shorter than the wrapper and block header")
        kind = uint(item["deflate_type"], f"{name}.deflate_type", maximum=1)
        if encoding == "stored":
            check(kind == 0 and size == 151, "wrong stored member layout")
        blocks = ()
        if encoding == "tail":
            allowed = [["stored"], ["stored", "fixed"]] if kind == 0 else [["fixed"]]
            check(item["deflate_blocks"] in allowed, "wrong tail block sequence")
            blocks = tuple(item["deflate_blocks"])
        else:
            check("deflate_blocks" not in item, "unexpected tail description")
        if failed:
            check("payload_sha256" not in item, "failed pair has a payload")
            payload = None
        else:
            payload = hex_id(item["payload_sha256"], f"{name}.payload_sha256")
        slot = cls(tile, *dims, size, kind, source, blocks, hex_id(item["input_sha256"], "tile input"),
                   hex_id(item["gzip_sha256"], "gzip member"), payload)
        same(item["useful_ops"], slot.ops, f"{name}.useful_ops")
        return slot


@dataclass(frozen=True)
class Launch:
    number: int
    run_id: str
    failed: bool
    elapsed_ns: int
    stdout_sha256: str
    stderr_sha256: str
    stderr_size: int
    audit_sha256: str | None
    slots: tuple[Slot, Slot]
    events: dict[str, dict]

    @property
    def cycles(self) -> int:
        return self.events["SIM"]["cycles"]

    @property
    def received(self) -> int:
        return 0 if self.failed else 200

    @property
    def second_size(self) -> int:
        return self.slots[1].size

    @property
    def submitted(self) -> int:
        return sum(s.size for s in self.slots)

    @property
    def useful_ops(self) -> int:
        return 0 if self.failed else sum(s.ops for s in self.slots)

    def _check_traffic(self, flags: Instrumentation) -> None:
        reads = 8 + sum(s.reads for s in self.slots)
        summary = self.events["SIM"]
        commands = 23 + int(flags.windows) + int(self.failed and flags.error_revoke)
        if not self.failed:
            commands += 2 + int(flags.retire) + int(flags.windows)
        expected = {
            "commands": commands,
            "host_paid": commands - 7,
            "phy_writes": 8,
            "phy_reads": reads,
            "phy_paid": reads + 8,
            "media_idle": 1,
            "undrained": 0,
            "timed_out": 0,
            "verified_bytes": 0 if self.failed else 64,
            "outcome": "device_failure" if self.failed else "complete",
        }
        for field, value in expected.items():
            same(summary[field], value, f"SIM.{field}")
        uint(self.cycles, "SIM.cycles", maximum=20_000)
        check(self.cycles >= self.submitted, "not enough cycles to serialize the members")
        same(self.events["SECOND_VERIFY_PHY"]["read_error"], int(self.failed), "read error")
        verify = self.events["SECOND_RESULT_VERIFY"]
        same(verify["verified_bytes"], expected["verified_bytes"], "second verified bytes")
        same(verify["read_status"], 5 if self.failed else 0, "second read status")
        same(self.events["SECOND_HOST"]["paid"], int(not self.failed), "second host payment")
        same(self.events["SECOND_READBACK"]["corrected"], 0, "second readback ECC")
        same(verify["corrected"], 0, "second result ECC")
        expected_events = {
            "SECOND_TMEM_STOCK": flags.retire,
            "SECOND_SOURCE": flags.windows,
            "SECOND_SOURCE_GUARD": flags.windows,
            "SECOND_SOURCE_CFG": flags.windows,
            "SECOND_SOURCE_FEED": flags.windows,
            "SECOND_SOURCE_PHY": flags.windows,
            "SECOND_READ_FAILURE": self.failed and flags.failure,
            "SECOND_SOURCE_ERROR_REVOKE": self.failed and flags.error_revoke,
        }
        for name, enabled in expected_events.items():
            check((name in self.events) == enabled, f"{name} inconsistent with profile")
        if flags.windows:
            second = self.slots[1]
            same(self.events["SECOND_SOURCE_FEED"]["bytes"], second.size, "source feed")
            same(self.events["SECOND_SOURCE_PHY"]["source_reads"], second.reads, "source reads")
            same(self.events["SECOND_SOURCE"]["raw_revoked"],
                 3 if not self.failed or flags.error_revoke else 0, "source revocation")
        if self.failed and flags.failure:
            status = self.events["SECOND_READ_FAILURE"]
            for key, expected_value in (("reset_required", 1), ("host_visible", 0), ("reuse", 0),
                                        ("tmem_live", 1), ("write_grant_live", 1)):
                same(status[key], expected_value, f"failure.{key}")

    @classmethod
    def parse(cls, item: dict, number: int, shape: Shape, tiles: tuple, failed: bool,
              flags: Instrumentation, encoding: str) -> Launch:
        mapping(item, f"pair {number}")
        same(item["pair"], number, "pair sequence")
        same(item["outcome"], "device_failure" if failed else "complete", "pair outcome")
        same(item["exit_code"], 2 if failed else 0, "pair exit status")
        same(item["stdout_bytes"], 0 if failed else 200, "frame length")
        if failed:
            same(item["stdout_sha256"], digest(b""), "failed frame hash")
        events = mapping(item["events"], "events")
        check(len(events) <= 64, "too many event records")
        for key, value in events.items():
            mapping(value, key)
        slots = sequence(item["slots"], "slots", 2, minimum=2)
        first, second = (Slot.parse(s, shape, tiles[i], i, failed, encoding)
                         for i, s in enumerate(slots))
        launch = cls(number, hex_id(item["run_id"], "launch id", 32), failed,
                     uint(item["elapsed_ns"], "elapsed_ns", positive=True),
                     hex_id(item["stdout_sha256"], "stdout hash"),
                     hex_id(item["stderr_sha256"], "stderr hash"),
                     uint(item["stderr_bytes"], "stderr length", maximum=65536, positive=True),
                     hex_id(item["audited_write_sha256"], "write audit hash") if failed else None,
                     (first, second), events)
        launch._check_traffic(flags)
        return launch


def _reconcile(observed: dict, launches: list[Launch]) -> None:
    totals = Counter()
    for launch in launches:
        traffic = launch.events["SIM"]
        for key in ("cycles", "phy_reads", "phy_writes", "phy_paid"):
            totals[key] += traffic[key]
        totals.update(starts=1, confirmed_resets=1, submitted_bytes=launch.submitted,
                      decoded_bytes=256, elapsed_children_ns=launch.elapsed_ns,
                      read_errors=int(launch.failed), corrections=0,
                      complete_pairs=int(not launch.failed), useful_ops=launch.useful_ops,
                      padding_ops=0 if launch.failed else 1024 - launch.useful_ops,
                      checked_tiles=sum(s.tile is not None for s in launch.slots) if not launch.failed else 0,
                      checked_padding_tiles=int(not launch.failed and not launch.slots[1].tile))
    same(observed, dict(totals), "observed")


@dataclass(frozen=True)
class Job:
    sha256: str
    shape: Shape
    encoding: str
    flags: Instrumentation
    elf_sha256: str
    model_revision: str
    tool_sha256: str
    a_sha256: str
    b_sha256: str
    output_sha256: str | None
    elapsed_ns: int
    launches: tuple[Launch, ...]

    @property
    def failed(self) -> bool:
        return self.launches[-1].failed

    @property
    def accepted(self) -> tuple[Launch, ...]:
        return self.launches[:-1] if self.failed else self.launches

    @property
    def name(self) -> str:
        return f"INT8 {self.shape.m}×{self.shape.k}×{self.shape.n} · {self.encoding}"

    @classmethod
    def load(cls, path: Path) -> Job:
        data = read_bytes(path, 32 << 20)
        try:
            return cls.parse(parse_json(data, str(path)), digest(data))
        except (KeyError, TypeError, IndexError, ValueError) as error:
            raise ProfileError(f"{path}: invalid DXA report: {error}") from error

    @classmethod
    def parse(cls, report: dict, sha256: str) -> Job:
        mapping(report, "report")
        same(report["format"], "dxa-int8-gemm-v1", "report format")
        check(report["outcome"] in ("complete", "device_failure"),
              "only a finished matrix or checked device failure can be profiled")
        failed = report["outcome"] == "device_failure"
        same(report["partial"], failed, "partial state")
        same(report["build_time_included"], False, "build time")
        same(report["first_mismatch"], None, "mismatch")
        dims = mapping(report["shape"], "shape", required=("m", "k", "n"), exact=True)
        shape = Shape(**dims)
        encoding = report["encoding"]
        check(encoding in ("stored", "fixed", "tail"), "unknown transport encoding")
        plan = mapping(report["plan"], "plan")
        useful = 2 * shape.m * shape.k * shape.n
        expected = dict(useful_tiles=shape.count, padding_tiles=shape.count % 2, pairs=shape.pairs,
                        useful_ops=useful, padding_ops=1024 * shape.pairs - useful)
        for key, value in expected.items():
            same(plan[key], value, f"plan.{key}")
        model = mapping(report["model"], "model")
        same(model["profile"], "aigpu-b2-tile", "model profile")
        same(model["xlen"], 64, "model xlen")
        flags = Instrumentation.parse(model["options"])
        entries = sequence(report["runs"], "runs", shape.pairs, minimum=1)
        check(failed or len(entries) == shape.pairs, "incomplete launch list")
        iterator = iter(shape.plan())
        launches = []
        for number, item in enumerate(entries, 1):
            tiles = (next(iterator), next(iterator))
            launches.append(Launch.parse(item, number, shape, tiles, failed and number == len(entries),
                                         flags, encoding))
        check(len({launch.run_id for launch in launches}) == len(entries), "reused launch id")
        _reconcile(report["observed"], launches)
        elapsed = uint(report["elapsed_host_ns"], "elapsed_host_ns", positive=True)
        check(elapsed >= report["observed"]["elapsed_children_ns"],
              "serial child durations exceed the host interval")
        operands = mapping(report["operands"], "operands")
        same(operands["a_bytes"], shape.m * shape.k, "A length")
        same(operands["b_bytes"], shape.k * shape.n, "B length")
        same(report["output_bytes"], 0 if failed else 4 * shape.m * shape.n, "output length")
        if failed:
            same(report["output_sha256"], None, "failed job output hash")
        else:
            hex_id(report["output_sha256"], "result hash")
        return cls(sha256, shape, encoding, flags, hex_id(model["elf_sha256"], "ELF hash"),
                   hex_id(model["source_head"], "model source", 40),
                   hex_id(report["tool"]["sha256"], "client hash"),
                   hex_id(operands["a_sha256"], "A hash"), hex_id(operands["b_sha256"], "B hash"),
                   report["output_sha256"], elapsed, tuple(launches))
