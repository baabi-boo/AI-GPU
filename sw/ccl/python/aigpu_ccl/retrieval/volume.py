# SPDX-License-Identifier: Apache-2.0
"""Directional transfer budgets for each source and owner in a distributed scan."""

from __future__ import annotations

from dataclasses import dataclass, fields

from .._util import instance, integer

_MAX = (1 << 64) - 1


@dataclass(frozen=True, slots=True)
class Volume:
    """One rank's logical payloads, including local contributions to collectives.

    Gather counts both variable-size packets, exclusions included.
    Send and receive count candidate records. Upload and download
    count the device array transfers of one scan. Python and host
    scans have zero device traffic. The last two fields give bytes
    avoided relative to expanding both inputs to FP32 for the same
    scan, with unchanged filters and candidate capacities.
    """

    gather: int = 0
    send: int = 0
    receive: int = 0
    upload: int = 0
    download: int = 0
    saved_gather: int = 0
    saved_upload: int = 0

    @property
    def collective(self):
        """Locally visible logical inputs and outputs, without protocol framing."""
        return self.gather + self.send + self.receive

    @property
    def device(self):
        return self.upload + self.download

    def __add__(self, other):
        if not isinstance(other, Volume):
            return NotImplemented
        return Volume(*(getattr(self, f.name) + getattr(other, f.name) for f in fields(Volume)))

    @classmethod
    def _predict(cls, work):
        """Count every active matrix once. Tile height does not change these totals."""
        encoding = work.encoding
        inputs = work.total_queries * work.width
        saved_gather = inputs * (4 - encoding.query_bytes)
        upload = download = saved_upload = 0
        pairs = work.candidates_sent
        if work.backend == "simx" and pairs:
            cells = work.rows * work.width
            matrix = cells * encoding.table_bytes
            cursors = 40 * work.total_queries
            upload = inputs * encoding.query_bytes + 4 * work.exclusions + cursors + matrix
            download = cursors + work.reply_bytes
            saved_upload = saved_gather + cells * (4 - encoding.table_bytes)
        return cls(work.query_bytes, work.reply_bytes, 16 * work.candidates_received,
                   upload, download, saved_gather, saved_upload)

    @classmethod
    def summarize(cls, works):
        """Sum local Work records. Include one per rank to obtain group traffic.

        Received queries then count once for every gathering member.
        Group candidate sends and receives must match. No assumption
        about the underlying socket routing algorithm is made.
        """
        from .exchange import Work

        total = cls()
        for work in works:
            total += instance(work, Work, "search work").volume
        return total

    def check_device(self, record):
        """Reconcile the independent prediction with an owner plan or final receipt."""
        if (self.upload, self.download) != (record.upload_bytes, record.download_bytes):
            raise ValueError("device traffic disagrees with retrieval dimensions")


@dataclass(frozen=True, slots=True)
class Links:
    """Per-round logical transfer ceilings, in bytes, on this rank.

    A zero allows an inactive link. Limits are independent of the
    session's message limits and the arrays retained by a caller.
    Batched search narrows its local proposal to satisfy every link.
    """

    gather: int = _MAX
    send: int = _MAX
    receive: int = _MAX
    upload: int = _MAX
    download: int = _MAX

    def __post_init__(self):
        for field in fields(Links):
            value = integer(getattr(self, field.name), field.name + " limit", _MAX)
            object.__setattr__(self, field.name, value)

    def intersect(self, other):
        """Use the smaller of each component, for nested evaluation budgets."""
        instance(other, Links, "links")
        return Links(*(min(getattr(self, f.name), getattr(other, f.name)) for f in fields(Links)))

    def exceeded(self, volume):
        """Return (channel, requested, permitted) for each inadmissible direction."""
        instance(volume, Volume, "volume")
        excess = []
        for field in fields(Links):
            used = getattr(volume, field.name)
            allowed = getattr(self, field.name)
            if used > allowed:
                excess.append((field.name, used, allowed))
        return tuple(excess)

    def admit(self, volume):
        issues = self.exceeded(volume)
        if issues:
            text = ", ".join(f"{kind} {used} > {limit}" for kind, used, limit in issues)
            raise ValueError(f"retrieval transfer limit exceeded ({text})")
