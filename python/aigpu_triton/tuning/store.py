# SPDX-License-Identifier: Apache-2.0
"""Owner-controlled, content-addressed SimX tuning evidence.

The study store is separate from the native executable cache. It never
executes code read from a study or replaces a completed decision. Every
hit replays the original study with the measured inputs and compiler.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields, replace
import fcntl
import os
from pathlib import Path
import re
import tempfile

from aigpu_cc import rv64
from aigpu_cc.bundle import publish_new, read_file
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.ir.types import MAX_ADDRESS, integer
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.build import MAX_RECORD, sha256, supporting_sources
from aigpu_cc.rv64.records import ROOT
from aigpu_cc.rv64.repository import file_records

from ..contracts import flag, require
from ..runtime import SimX
from . import calibration
from .measure import measure, reopen, verify
from .samples import Corpus
from .select import select
from .study import Study


KEY = re.compile(r"[0-9a-f]{64}")
FORMAT = "aigpu.jit.tuning-store.v1"
BINDING = "binding.json"
MAX_ENTRIES = 65536
MAX_MEMBERS = 512_000


class MissingDecision(LookupError):
    """No compatible completed entry, and measurement was explicitly disabled."""


def _directory(path: Path) -> Path:
    root = path.absolute()
    require(root.parent.resolve(strict=True) == root.parent and not root.is_relative_to(ROOT),
            "use an unambiguous out-of-tree tuning store")
    root.mkdir(mode=0o700, exist_ok=True)
    require(root.resolve(strict=True) == root and root.is_dir(), "invalid tuning store")
    status = root.stat()
    require(status.st_uid == os.geteuid() and not status.st_mode & 0o077,
            "use a private tuning store accessible only to the owner")
    return root


@contextmanager
def _lock(root, *, shared):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _size(path: Path) -> tuple[int, int]:
    """Count regular-file data without following links or accepting unbounded nesting."""
    count = size = 0
    pending = [(path, 0)]
    while pending:
        directory, level = pending.pop()
        require(level <= 8, "excessive study directory depth")
        with os.scandir(directory) as stream:
            for item in stream:
                count += 1
                require(count <= MAX_MEMBERS, "too many tuning artifact members")
                if item.is_dir(follow_symlinks=False):
                    pending.append((Path(item.path), level + 1))
                else:
                    require(item.is_file(follow_symlinks=False), "invalid tuning artifact member")
                    size += item.stat(follow_symlinks=False).st_size
    return count, size


@dataclass(frozen=True, slots=True)
class Target:
    identity_sha256: str
    runtime: str
    model_stamp_sha256: str
    runtime_stamp_sha256: str
    configuration_sha256: str
    support_sha256: str

    @classmethod
    def parse(cls, record: dict) -> Target:
        require(type(record) is dict and set(record) == {f.name for f in fields(cls)},
                "invalid tuning target")
        for name, value in record.items():
            if name == "runtime":
                require(type(value) is str and Path(value).is_absolute(), "invalid tuning runtime root")
            else:
                require(type(value) is str and KEY.fullmatch(value), f"invalid identifier {name}")
        return cls(**record)

    @classmethod
    def identify(cls, environment: rv64.Environment) -> Target:
        directory = environment.runtime / "sw/runtime"

        def digest(path: Path):
            return sha256(read_file(path, limit=MAX_RECORD))

        return cls(
            environment.identify().digest(),
            str(environment.runtime),
            digest(directory / "simx_config.stamp"),
            digest(directory / "simx_rt_config.stamp"),
            digest(environment.build / "config.mk"),
            sha256(encode_json(file_records(supporting_sources()))),
        )


@dataclass(frozen=True, slots=True)
class Lookup:
    reuse: str
    target: Target
    dispatch_key: str
    selection_sha256: str
    cohort_sha256: str

    @classmethod
    def parse(cls, record: dict) -> Lookup:
        require(type(record) is dict and set(record) == {f.name for f in fields(cls)},
                "invalid tuning lookup record")
        require(record["reuse"] in ("exact", "signature"), "invalid tuning reuse mode")
        for name in ("dispatch_key", "selection_sha256", "cohort_sha256"):
            value = record[name]
            require(type(value) is str and KEY.fullmatch(value), f"invalid lookup digest {name}")
        return cls(**{**record, "target": Target.parse(record["target"])})

    @staticmethod
    def cohort(corpus: Corpus, reuse: str) -> str:
        if reuse == "exact":
            return corpus.digest()
        return sha256(encode_json([
            {"name": c.name, "weight": c.weight, "expected": c.expected is not None}
            for c in corpus.cases
        ]))

    @classmethod
    def create(cls, device: SimX, corpus: Corpus, reuse: str) -> Lookup:
        require(type(device) is SimX and type(corpus) is Corpus,
                "expected a SimX device and a checked tuning corpus")
        require(type(reuse) is str and reuse in ("exact", "signature"),
                "reuse must be exact or signature")
        choice = select(corpus.design, cases=len(corpus.cases))
        choice.check()
        cohort = cls.cohort(corpus, reuse)
        return cls(reuse, Target.identify(device.environment), corpus.key, choice.digest(), cohort)

    def key(self) -> str:
        return sha256(encode_json({"format": FORMAT, "lookup": asdict(self)}))

    def binding(self, study: Study, calibration_sha256: str | None) -> bytes:
        require(study.identity_sha256 == self.target.identity_sha256, "measured for a different target")
        require(study.selection.digest() == self.selection_sha256 and study.dispatch_key == self.dispatch_key,
                "measured for a different kernel or key")
        return encode_json({
            "format": FORMAT,
            "lookup": asdict(self),
            "key": self.key(),
            "study_sha256": study.digest(),
            "calibration_sha256": calibration_sha256,
            "corpus_sha256": study.corpus_sha256,
        })


@dataclass(frozen=True, slots=True)
class Entry:
    key: str
    study_sha256: str
    reuse: str
    members: int
    nbytes: int


@dataclass(frozen=True, slots=True)
class Inventory:
    entries: tuple[Entry, ...]
    max_entries: int
    max_bytes: int

    @property
    def nbytes(self) -> int:
        return sum(entry.nbytes for entry in self.entries)

    def describe(self):
        return {**asdict(self), "nbytes": self.nbytes}


@dataclass(frozen=True, slots=True)
class Resolution:
    study: Study
    key: str
    hit: bool
    same_cases: bool

    def describe(self):
        return {
            "key": self.key,
            "hit": self.hit,
            "same_cases": self.same_cases,
            "measured": self.study.summary(),
        }


def _entry(path: Path):
    require(not path.is_symlink() and path.is_dir() and KEY.fullmatch(path.name),
            "unexpected tuning store member")
    data = read_file(path / BINDING, limit=MAX_RECORD)
    record = decode_json(data, limit=MAX_RECORD)
    require(type(record) is dict and record.get("format") == FORMAT and record.get("key") == path.name,
            "invalid binding")
    digest = record.get("study_sha256")
    require(type(digest) is str and KEY.fullmatch(digest), "invalid study digest")
    lookup = asdict(Lookup.parse(record.get("lookup")))
    body = encode_json({"format": FORMAT, "lookup": lookup})
    require(sha256(body) == path.name, "incorrect tuning entry key")
    if lookup["reuse"] == "signature":
        calibration_digest = record.get("calibration_sha256")
        require(type(calibration_digest) is str and KEY.fullmatch(calibration_digest),
                "missing calibration digest")
    members = {BINDING, "study"}
    if lookup["reuse"] == "signature":
        members.add("calibration")
    for child in path.iterdir():
        require(child.name in members and not child.is_symlink(), "unexpected tuning entry member")
        members.remove(child.name)
    require(not members, "incomplete tuning entry")
    return record, data


class Store:
    """Serialize competing writers with a directory lock and publish by rename."""

    def __init__(self, directory: str | Path, *, max_entries: int = 64, max_bytes: int = 4 << 30):
        self._limit = integer(max_entries, "study count", 1, MAX_ENTRIES)
        self._capacity = integer(max_bytes, "study bytes", 1, MAX_ADDRESS)
        self._directory = _directory(Path(directory))

    @property
    def directory(self) -> Path:
        return self._directory

    def _inventory(self) -> Inventory:
        entries = []
        with os.scandir(self.directory) as stream:
            for item in stream:
                if item.name.startswith(".pending-"):
                    continue
                require(len(entries) < MAX_ENTRIES, "too many tuning entries")
                path = Path(item.path)
                record, _ = _entry(path)
                count, size = _size(path)
                entries.append(Entry(path.name, record["study_sha256"], record["lookup"]["reuse"],
                                     count, size))
        entries.sort(key=lambda entry: entry.key)
        return Inventory(tuple(entries), self._limit, self._capacity)

    def inventory(self) -> Inventory:
        """Read keys, declared study digests and sizes without interpreting device results."""
        with _lock(self.directory, shared=True):
            return self._inventory()

    def _read(self, path, lookup, corpus, timeout_s, expected_sha256):
        record, raw = _entry(path)
        require(record["lookup"] == asdict(lookup), "lookup inputs changed")
        digest = record["study_sha256"]
        if expected_sha256 is not None:
            require(digest == expected_sha256, "cached study differs from supplied digest")
        pin = record.get("calibration_sha256")
        if lookup.reuse == "signature":
            design = corpus.design if corpus is not None else reopen(path / "study")
            archived = calibration.load(design, path / "calibration", expected_sha256=pin)
        else:
            require(type(corpus) is Corpus, "an exact entry needs its original calibration corpus")
            archived = corpus
            require(pin is None, "unexpected calibration archive")
        require(lookup.cohort(archived, lookup.reuse) == lookup.cohort_sha256,
                "calibration cohort differs from lookup")
        study = verify(archived, path / "study", expected_sha256=digest, timeout_s=timeout_s)
        require(raw == lookup.binding(study, pin), "binding differs from replayed study")
        same = corpus is None or study.corpus_sha256 == corpus.digest()
        return Resolution(study, lookup.key(), True, same)

    def audit(self, key: str, *, corpus: Corpus | None = None, expected_sha256: str | None = None,
              target: rv64.Environment | None = None, timeout_s: int = 120) -> Study:
        """Verify one stored decision without constructing a SimX session.

        A signature entry is self-contained. For an exact entry, supply
        the original corpus. An optional target additionally checks the
        local runtime, compiler, configuration and native support files.
        """
        require(type(key) is str and KEY.fullmatch(key), "expected a tuning entry key")
        require(corpus is None or type(corpus) is Corpus, "expected a checked calibration corpus")
        require(target is None or type(target) is rv64.Environment, "invalid audit target")
        integer(timeout_s, "timeout per operation", 1, 86400)
        path = self.directory / key
        with _lock(self.directory, shared=True):
            if not path.exists():
                raise MissingDecision(key)
            record, _ = _entry(path)
            lookup = Lookup.parse(record["lookup"])
            if target is not None:
                require(lookup.target == Target.identify(target), "different local execution environment")
            result = self._read(path, lookup, corpus, timeout_s, expected_sha256)
            require(result.same_cases, "supplied calibration cases differ from the stored measurement")
            return result.study

    def resolve(self, device: SimX, corpus: Corpus, *, reuse: str = "exact",
                require_measured: bool = False, require_cached: bool = False,
                expected_sha256: str | None = None, timeout_s: int = 120) -> Resolution:
        """Verify an existing decision or measure once for that key.

        An explicit pin implies require_measured. A corrupt completed entry
        raises even when running a new search would otherwise be permitted.
        """
        flag(require_measured, "require_measured")
        flag(require_cached, "require_cached")
        integer(timeout_s, "timeout per operation", 1, 86400)
        if expected_sha256 is not None:
            require(type(expected_sha256) is str and KEY.fullmatch(expected_sha256),
                    "expected a hexadecimal study digest")
            require_measured = True
        lookup = Lookup.create(device, corpus, reuse)
        key = lookup.key()
        target = self.directory / key
        with _lock(self.directory, shared=require_measured):
            require(not target.is_symlink(), "tuning entry may not be a symlink")
            if target.exists():
                return self._read(target, lookup, corpus, timeout_s, expected_sha256)
            if require_measured:
                raise MissingDecision(key)
            before = self._inventory()
            if len(before.entries) >= self._limit or before.nbytes >= self._capacity:
                raise CapacityError("tuning store is full")
            with tempfile.TemporaryDirectory(prefix=".pending-", dir=self.directory) as staging:
                draft = Path(staging) / "entry"
                draft.mkdir(mode=0o700)
                pin = None
                if reuse == "signature":
                    pin = calibration.save(corpus, draft / "calibration")
                study = measure(device, corpus, draft / "study", require_cached=require_cached,
                                timeout_s=timeout_s)
                require(Target.identify(device.environment) == lookup.target, "target dependencies changed")
                publish_new(draft / BINDING, lookup.binding(study, pin))
                _, nbytes = _size(draft)
                if before.nbytes + nbytes > self._capacity:
                    raise CapacityError("new decision exceeds tuning store capacity")
                require(not target.exists() and not target.is_symlink(), "noncooperating tuning writer")
                draft.rename(target)
            retained = replace(study, directory=target / "study")
            return Resolution(retained, key, False, True)
