# SPDX-License-Identifier: Apache-2.0
"""Compact dispatch maps, measured provenance and byte-accurate native image export."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import os
from pathlib import Path

from aigpu_cc.bundle import publish_new, read_file
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.repository import create

from ..contracts import require
from ..runtime import SimX
from .binding import Applied, Binding, finish, snapshot
from .design import BoundDesign, Design
from .portfolio import MAX_KEYS, Portfolio
from .samples import Case
from .store import KEY, MissingDecision
from .study import variant_name


FORMAT = "aigpu.jit.dispatch.v1"
MANIFEST = "dispatch.json"
MAX_BYTES = 1 << 20


def _name(digest: str) -> str:
    return digest + ".vxbin"


def _member(root: Path, name: str):
    path = root / name
    require(path.resolve(strict=True) == path, "expected unambiguous image path")
    return path


def _contents(path: Path, entry: Binding):
    data = read_file(path, limit=entry.image_bytes, exact=True)
    require(sha256(data) == entry.image_sha256, "deployed image digest mismatch")
    return data


@dataclass(frozen=True, slots=True)
class DispatchTable:
    """A pinned policy, without samples or executables. Lookup never starts a new search."""

    portfolio_sha256: str
    entries: tuple[Binding, ...]

    def __post_init__(self):
        require(type(self.portfolio_sha256) is str and KEY.fullmatch(self.portfolio_sha256),
                "invalid portfolio digest")
        require(type(self.entries) is tuple and 1 <= len(self.entries) <= MAX_KEYS
                and all(type(e) is Binding for e in self.entries), "expected bounded dispatch entries")
        keys = tuple(entry.key for entry in self.entries)
        require(keys == tuple(sorted(set(keys))), "dispatch keys must be unique and sorted")
        require(len({(e.identity_sha256, e.runner_sha256) for e in self.entries}) == 1,
                "inconsistent deployment target or host executable")
        sizes = {}
        for entry in self.entries:
            before = sizes.setdefault(entry.image_sha256, entry.image_bytes)
            require(before == entry.image_bytes, "inconsistent image sizes")

    @classmethod
    def build(cls, portfolio: Portfolio) -> DispatchTable:
        require(type(portfolio) is Portfolio, "expected an optimized deployment portfolio")
        assignment = portfolio.assignment
        records = []
        for workload, demand, choice in zip(
            portfolio.workloads, assignment.demands, assignment.choices, strict=True
        ):
            require(workload.study.dispatch_key == demand.key, "workload and assignment keys differ")
            require(choice == demand.choice(choice.index), "unrecognized deployment choice")
            entry = Binding.measured(workload.study, choice.index)
            require(entry.image_sha256 == choice.image_sha256 and entry.image_bytes == choice.image_bytes,
                    "deployment image differs from the selected configuration")
            records.append(entry)
        result = cls(sha256(encode_json(portfolio.describe())), tuple(records))
        require(result.images == assignment.images and result.nbytes <= assignment.storage.max_bytes,
                "deployed image size differs from portfolio")
        return result

    @property
    def images(self) -> dict[str, int]:
        return {entry.image_sha256: entry.image_bytes for entry in self.entries}

    @property
    def nbytes(self) -> int:
        return sum(self.images.values())

    def encode(self) -> bytes:
        data = encode_json({"format": FORMAT, **asdict(self)})
        require(len(data) <= MAX_BYTES, "deployment table exceeds byte limit")
        return data

    def digest(self) -> str:
        return sha256(self.encode())

    def write(self, path: str | Path):
        publish_new(path, self.encode())

    @classmethod
    def read(cls, path: str | Path, *, expected_sha256: str) -> DispatchTable:
        """Require the trusted digest of the intended deployment, independently of its pathname."""
        require(type(expected_sha256) is str and KEY.fullmatch(expected_sha256),
                "pin the exact dispatch table digest")
        data = read_file(path, limit=MAX_BYTES)
        require(sha256(data) == expected_sha256, "dispatch table differs from supplied digest")
        record = decode_json(data, limit=MAX_BYTES)
        require(type(record) is dict and set(record) == {"format", "portfolio_sha256", "entries"}
                and record["format"] == FORMAT, "malformed dispatch table")
        items = record["entries"]
        require(type(items) is list and 1 <= len(items) <= MAX_KEYS, "invalid dispatch table size")
        names = {field.name for field in fields(Binding)}
        require(all(type(row) is dict and set(row) == names for row in items),
                "missing or extra dispatch binding fields")
        table = cls(record["portfolio_sha256"], tuple(Binding(**row) for row in items))
        require(table.encode() == data, "noncanonical dispatch table")
        return table

    def describe(self) -> dict:
        return {
            "dispatch_sha256": self.digest(),
            "portfolio_sha256": self.portfolio_sha256,
            "unique_images": len(self.images),
            "vxbin_bytes": self.nbytes,
            "entries": [asdict(entry) for entry in self.entries],
        }

    def lookup(self, design: Design, case: Case) -> Binding:
        require(type(design) is Design and type(case) is Case, "expected a design and a checked case")
        key = sha256(encode_json(case.key(design)))
        for entry in self.entries:
            if entry.key == key:
                require(entry.design_sha256 == design.digest(), "mismatched design in dispatch table")
                return entry
        raise MissingDecision(key)

    def run(self, device: SimX, design: Design, case: Case, *, destination: str | Path | None = None,
            timeout_s: int = 120) -> Applied:
        entry = self.lookup(design, case)
        return entry.run(device, design, case, destination=destination, timeout_s=timeout_s)

    def dispatch(self, device: SimX, bound: BoundDesign, *, expected=None, writeback: bool = False,
                 destination: str | Path | None = None, timeout_s: int = 120) -> Applied:
        sample = snapshot(bound, writeback, expected)
        result = self.run(device, bound.design, sample, destination=destination, timeout_s=timeout_s)
        return finish(bound, result, writeback)

    def export(self, portfolio: Portfolio, directory: str | Path):
        """Write one copy of each distinct VXBIN plus the completion record.

        This raw payload is intended for inventory or transport. SimX
        dispatch always reopens the locally trusted native module cache.
        """
        require(self == self.build(portfolio), "dispatch map does not match the supplied portfolio")
        root = create(directory)
        copied = set()
        for record, workload in zip(self.entries, portfolio.workloads, strict=True):
            origin = workload.study.directory / variant_name(record.index) / "module"
            data = _contents(_member(origin, "kernel.vxbin"), record)
            if record.image_sha256 not in copied:
                publish_new(root / _name(record.image_sha256), data)
                copied.add(record.image_sha256)
        self.write(root / MANIFEST)

    def audit(self, directory: str | Path) -> dict:
        """Check the exact member set, table and every image without executing any native code."""
        root = Path(directory).absolute()
        require(root.resolve(strict=True) == root and root.is_dir(), "invalid deployment directory")
        names = {MANIFEST, *(_name(digest) for digest in self.images)}
        with os.scandir(root) as listing:
            for item in listing:
                require(item.name in names and item.is_file(follow_symlinks=False),
                        "unexpected deployment member")
                names.remove(item.name)
        require(not names, "incomplete deployment directory")
        restored = self.read(root / MANIFEST, expected_sha256=self.digest())
        checked = set()
        for entry in restored.entries:
            if entry.image_sha256 not in checked:
                _contents(_member(root, _name(entry.image_sha256)), entry)
                checked.add(entry.image_sha256)
        return {"verified_images": len(checked), "verified_bytes": self.nbytes,
                "dispatch_sha256": self.digest()}
