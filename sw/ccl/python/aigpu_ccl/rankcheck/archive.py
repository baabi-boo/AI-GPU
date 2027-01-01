# SPDX-License-Identifier: Apache-2.0
"""Bounded immutable experiment receipts under a caller-owned private directory."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import os
from pathlib import Path

from ..rankbench.continuity import digest
from ..rankbench.input import decode, encode, read
from .protocol import MAX_REPORT

SUMMARY = "summary.json"
PLAN = "plan.json"
FORMAT = "aigpu.rankcheck.summary.v1"


def fingerprint(text):
    return hashlib.sha256(text.encode("ascii")).hexdigest()


@dataclass(frozen=True, slots=True)
class Receipt:
    name: str
    bytes: int
    sha256: str

    @classmethod
    def of(cls, name, text):
        return cls(name, len(text), fingerprint(text))


@dataclass(frozen=True, slots=True)
class Report:
    """A completed comparison. Save the digest separately to pin a later audit."""

    passed: bool
    _text: str

    @property
    def sha256(self):
        return fingerprint(self._text)

    def json(self):
        return self._text

    def as_dict(self):
        return decode(self._text)


def _sync(path):
    directory = os.open(path, os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _publish(root, name, text):
    # A complete result is visible only after all prior files and
    # their directory have been synced. Never overwrite a receipt.
    temporary = root / (name + ".pending")
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(text.encode("ascii"))
        stream.flush()
        os.fsync(fd)
    os.link(temporary, root / name)
    temporary.unlink()
    _sync(root)


class Ledger:
    def __init__(self, location):
        self.root = Path(location).absolute()
        self._bytes = 0
        self._limit = MAX_REPORT
        self._receipts = []

    def limit(self, protocol):
        self._limit = protocol.report_bytes
        self._charge(0)

    def _charge(self, amount):
        if self._bytes + amount > self._limit:
            raise ValueError("experiment report size limit exceeded")
        self._bytes += amount

    def _remember(self, name, text):
        item = Receipt.of(name, text)
        self._charge(item.bytes)
        self._receipts.append(item)
        return item

    def _build(self, body):
        result = {
            "format": FORMAT,
            "files": [asdict(entry) for entry in self._receipts],
            "receipt_bytes": self._bytes,
            **body,
        }
        text = encode(result)
        self._charge(len(text))
        return Report(result["passed"], text)


class Writer(Ledger):
    def __init__(self, location, protocol):
        super().__init__(location)
        self.limit(protocol)
        self.root.mkdir(mode=0o700)
        _sync(self.root.parent)

    def store(self, name, text):
        self._remember(name, text)
        _publish(self.root, name, text)

    def finish(self, body):
        report = self._build(body)
        _publish(self.root, SUMMARY, report.json())
        return report


class Reader(Ledger):
    """Read only the names determined by the regenerated launch schedule."""

    def __init__(self, location, expected):
        super().__init__(location)
        self._summary = read(self.root / SUMMARY, self._limit).decode("ascii")
        if expected is not None and fingerprint(self._summary) != digest(expected):
            raise ValueError("unexpected experiment summary digest")
        report = decode(self._summary)
        if report.get("format") != FORMAT:
            raise ValueError("unknown experiment archive format")
        self._previous = report["files"]
        if type(self._previous) is not list:
            raise ValueError("invalid receipt list")

    def load(self, name):
        index = len(self._receipts)
        if index == len(self._previous):
            raise ValueError("incomplete receipt list")
        text = read(self.root / name, self._limit - self._bytes).decode("ascii")
        receipt = self._remember(name, text)
        if encode(asdict(receipt)) != encode(self._previous[index]):
            raise ValueError(f"experiment receipt changed: {name}")
        return text

    def store(self, name, text):
        if self.load(name) != text:
            raise ValueError(f"experiment replay disagrees with {name}")

    def finish(self, body):
        report = self._build(body)
        if report.json() != self._summary:
            raise ValueError("experiment summary differs from its receipts")
        return report
