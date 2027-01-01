# SPDX-License-Identifier: Apache-2.0
"""Per-owner and group accounting for exhaustive, optionally verified scans."""

from __future__ import annotations

from dataclasses import dataclass, fields
import struct
from typing import TYPE_CHECKING

from .. import owner
from .._util import instance

if TYPE_CHECKING:
    from .scorer import Forecast


@dataclass(frozen=True, slots=True)
class Counters:
    """Additive counters, with device traffic independent of CCL socket traffic."""

    pushes: int = 0
    launches: int = 0
    products: int = 0
    norm_products: int = 0
    filtered: int = 0
    considered: int = 0
    replacements: int = 0
    selected: int = 0
    sentinels: int = 0
    upload_bytes: int = 0
    download_bytes: int = 0
    issued_threads: int = 0
    execution_ns: int = 0

    @classmethod
    def _read(cls, receipt):
        return cls(*(getattr(receipt, field.name) for field in fields(cls)))

    def __add__(self, other):
        if not isinstance(other, Counters):
            return NotImplemented
        return Counters(*(getattr(self, part.name) + getattr(other, part.name)
                          for part in fields(self)))


@dataclass(frozen=True, slots=True)
class Profile:
    """One or more scans on one owner or every owner in the group.

    A sample is an owner/batch pair. Peak storage is the maximum for
    one sample. The sum of processing times across ranks includes
    overlap between ranks and is not a wall-clock measurement.
    """

    backend: str
    verified: bool
    samples: int
    active: int
    host_peak: int
    device_peak: int
    longest_ns: int
    counters: Counters

    @property
    def compared(self):
        """Number of complete pairs including sentinels independently verified."""
        return self.counters.selected + self.counters.sentinels if self.verified else 0

    @classmethod
    def _sample(cls, verified, host, device, receipt):
        return cls(receipt.backend, verified, 1, int(receipt.pushes != 0), host, device,
                   receipt.execution_ns, Counters._read(receipt))

    def __add__(self, other):
        if not isinstance(other, Profile):
            return NotImplemented
        if (self.backend, self.verified) != (other.backend, other.verified):
            raise ValueError("cannot mix scoring backends or verification modes")
        return Profile(self.backend, self.verified, self.samples + other.samples,
                       self.active + other.active, max(self.host_peak, other.host_peak),
                       max(self.device_peak, other.device_peak), max(self.longest_ns, other.longest_ns),
                       self.counters + other.counters)

    @classmethod
    def summarize(cls, works, *, group=False):
        """Combine a sequence of retrieval Work records, such as evaluation rounds.

        For a group summary include the Work from only one rank per
        round. An empty sequence has no execution and returns None.
        """
        if type(group) is not bool:
            raise TypeError("group must be bool")
        from .exchange import Work

        total = None
        for work in works:
            execution = instance(work, Work, "search work").execution
            if execution is None:
                raise ValueError("search did not use an owner engine")
            part = execution.group if group else execution.local
            total = part if total is None else total + part
        return total


@dataclass(frozen=True, slots=True)
class Execution:
    """Rank-local admitted sizes, execution receipt and validated global work."""

    forecast: Forecast
    receipt: owner.Receipt
    group: Profile

    @property
    def local(self):
        plan = self.forecast.plan
        return Profile._sample(self.forecast.verify, plan.host_bytes, plan.device_bytes, self.receipt)


_BACKENDS = ("host", "simx")
_PREFIX = struct.Struct("<4sBBHIQQ")
_BODY = struct.Struct("<III11Q")
_SIZE = _PREFIX.size + _BODY.size


def room(tx):
    """Reject metadata that would not fit before committing any engine work."""
    limits = tx.group.session.limits
    if _SIZE > limits.metadata_bytes or 4 * (tx.size + 1) + _SIZE * tx.size > limits.gathered_bytes:
        raise ValueError("insufficient metadata room for owner receipts")


def _encode(forecast, receipt):
    if (receipt.backend, receipt.block_threads) != (forecast.backend, forecast.block_threads):
        raise ValueError("owner receipt changed the selected execution policy")
    plan = forecast.plan
    head = _PREFIX.pack(b"ORA1", _BACKENDS.index(receipt.backend), int(forecast.verify),
                        forecast.rank, plan.maximum_tile, plan.host_bytes, plan.device_bytes)
    body = _BODY.pack(receipt.pushes, receipt.launches, receipt.block_threads, receipt.products,
                      receipt.norm_products, receipt.filtered, receipt.considered,
                      receipt.replacements, receipt.selected, receipt.sentinels,
                      receipt.upload_bytes, receipt.download_bytes, receipt.issued_threads,
                      receipt.execution_ns)
    return head + body


def _require(condition, field):
    if not condition:
        raise ValueError(f"invalid owner receipt {field}")


@dataclass(slots=True)
class _Expected:
    """Exact candidate population for a shard and one global exclusion list."""

    rows: int
    available: int
    capacity: int
    considered: int
    selected: int

    def exclude(self, count):
        self.considered -= count
        self.selected -= max(0, self.capacity - (self.available - count))


def _population(index, exchange, blocked):
    table = index.table
    expected = []
    for rank, capacity in enumerate(exchange.caps):
        first, stop = table.interval(rank)
        padding = index.padding is not None and first <= index.padding < stop
        available = stop - first - padding
        expected.append(_Expected(stop - first, available, capacity, available * exchange.total,
                                  capacity * exchange.total))
    # Avoid a dense query-count by owner-count array. Each source
    # query has at most group size distinct destination counts.
    if blocked.rows.size:
        for query in range(exchange.total):
            counts = {}
            for row in blocked.for_query(query):
                rank = table.owner(int(row))
                counts[rank] = counts.get(rank, 0) + 1
            for rank, count in counts.items():
                expected[rank].exclude(count)
    return expected


def _storage(shape, expected, tile, backend):
    """Independent byte equations for standalone owner ABI version one."""
    if not tile:
        return 0, 0, 0, 0
    queries = shape.queries * shape.width * shape.encoding.query_bytes
    blocked = shape.exclusions * 4
    cursors = shape.queries * 40
    output = expected.capacity * shape.queries * 16
    shared = queries + blocked + cursors + output
    host = shared + 8 * shape.queries
    seen = expected.capacity * 4
    if backend == "host":
        return host + seen, 0, 0, 0
    row = shape.width * shape.encoding.table_bytes
    table = tile * row
    upload = queries + blocked + cursors + expected.rows * row
    host += max(seen, queries, blocked, cursors, output, table)
    return host, shared + table, upload, cursors + output


def _validate(rank, forecast, expected, packet):
    _require(len(packet) == _SIZE, "length")
    magic, mode, verify, sender, tile, host, device = _PREFIX.unpack_from(packet)
    _require(magic == b"ORA1" and sender == rank, "header")
    _require(mode < len(_BACKENDS) and _BACKENDS[mode] == forecast.backend
             and verify == forecast.verify, "policy")
    shape = forecast.shape
    receipt = owner.Receipt(forecast.backend, *_BODY.unpack_from(packet, _PREFIX.size))
    pairs = expected.capacity * shape.queries
    if pairs:
        _require(1 <= tile <= min(expected.rows, 1 << 20), "tile height")
        pushes = (expected.rows + tile - 1) // tile
    else:
        _require(not tile and not receipt.execution_ns, "empty scan")
        pushes = 0
    _require(receipt.pushes == pushes, "push count")
    threads = receipt.block_threads
    if forecast.backend == "host":
        _require(threads == 1 and not receipt.launches and not receipt.issued_threads,
                 "host launch count")
    else:
        _require(1 <= threads <= 1024 and receipt.launches == pushes, "device launch count")
        issued = ((shape.queries + threads - 1) // threads) * threads * pushes
        _require(receipt.issued_threads == issued, "issued threads")
    _require((host, device, receipt.upload_bytes, receipt.download_bytes)
             == _storage(shape, expected, tile, receipt.backend), "storage and traffic")
    count = expected.considered
    _require(receipt.considered == count and receipt.filtered == expected.rows * shape.queries - count,
             "candidate eligibility")
    _require(receipt.selected == expected.selected and receipt.sentinels == pairs - expected.selected,
             "selection and sentinels")
    _require(receipt.replacements <= count - receipt.selected, "heap replacements")
    products = count * shape.width
    squares = products + shape.queries * shape.width if pairs and shape.metric == "cosine" else 0
    _require(receipt.products == products and receipt.norm_products == squares, "arithmetic counts")
    return Profile._sample(forecast.verify, host, device, receipt)


def publish(tx, index, exchange, blocked, forecast, receipt):
    """Validate every owner before any candidate packet enters the all-to-all."""
    payload = _encode(forecast, receipt)
    records = tx._gather("owner_scans", payload)
    _require(len(records) == tx.size and records[tx.rank] == payload, "local contribution")
    population = _population(index, exchange, blocked)
    summary = None
    for rank, (record, expected) in enumerate(zip(records, population, strict=True)):
        sample = _validate(rank, forecast, expected, record)
        summary = sample if summary is None else summary + sample
    return Execution(forecast, receipt, summary)
