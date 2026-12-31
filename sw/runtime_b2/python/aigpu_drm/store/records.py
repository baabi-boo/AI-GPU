# SPDX-License-Identifier: Apache-2.0
"""Typed record validation, dependency replay and retention boundary planning."""

from __future__ import annotations

from dataclasses import dataclass, replace
from time import time_ns

from .._base import DriverError, Status, checked
from ..config import ImageLimits
from ..tensor import Change, Snapshot, wire
from .catalog import Catalog, Conflict, Corrupt, Entry, Full, _label


@dataclass(frozen=True, slots=True)
class Stored:
    """Immutable export whose envelope remains usable after compaction."""

    entry: Entry
    archive: bytes

    def open(self, runtime, *, limits=None):
        """Decode a full snapshot or a delta. Applying a delta still requires its exact base."""
        decoder = Change if self.entry.incremental else Snapshot
        self._verify()
        if limits is not None:
            policy = checked(limits, ImageLimits)._record()
            _, _, _, count, _, size, _ = wire.HEADER.unpack_from(self.archive)
            if count > policy.bindings or size > policy.encoded_bytes:
                raise ValueError("record exceeds configured image limits")
        try:
            with decoder.decode(runtime, self.archive, limits=limits) as record:
                checksum = (record.info.result_checksum if self.entry.incremental
                            else record.info().checksum)
                if checksum != self.entry.state:
                    raise Corrupt(f"state checksum differs at revision {self.entry.number}")
                return record.retain()
        except DriverError as error:
            if error.status not in (Status.INVALID_ARGUMENT, Status.MALFORMED_DATA):
                raise
            raise Corrupt(f"invalid native record at revision {self.entry.number}") from error
        except (TypeError, ValueError) as error:
            raise Corrupt(f"invalid typed record at revision {self.entry.number}") from error

    def _verify(self):
        number = self.entry.number
        if len(self.archive) != self.entry.bytes or len(self.archive) < wire.HEADER.size + wire.TRAILER.size:
            raise Corrupt(f"incorrect archive length at revision {number}")
        if checksum(self.archive) != self.entry.checksum:
            raise Corrupt(f"envelope checksum differs at revision {number}")
        if wire.TRAILER.unpack_from(self.archive, len(self.archive) - wire.TRAILER.size)[0] != self.entry.checksum:
            raise Corrupt(f"checksum trailer differs at revision {number}")


def checksum(archive):
    """Check the typed prefix. Embedded CRC fields preclude using this as a state ID."""
    from zlib import crc32

    with memoryview(archive) as data:
        return crc32(data[:-wire.TRAILER.size])


def expanded_size(snapshot):
    # The native query already provides the exact encoded image length.
    # Only the outer field descriptors change the typed envelope size.
    fields = sum(wire.FIELD.size + len(key) + wire.AXIS.size * layout.rank
                 for key, layout in snapshot.schema.items())
    return wire.HEADER.size + fields + snapshot.info().archive_bytes + wire.TRAILER.size


class Reader:
    """Read and validate an index snapshot while the directory stays locked."""

    def __init__(self, directory, runtime, limits):
        self.directory = directory
        self.runtime = runtime
        self.limits = limits
        self.maximum = wire.maximum_size(limits)
        self.catalog = directory.catalog()

    def export(self, entry):
        if entry.bytes > self.maximum or entry.expanded > self.maximum:
            raise ValueError("record exceeds configured read limit")
        data = self.directory.read(entry.filename, self.maximum, exact=entry.bytes)
        result = Stored(entry, data)
        result._verify()
        return result

    def verify(self, previous, stored):
        entry = stored.entry
        with stored.open(self.runtime, limits=self.limits) as record:
            if not entry.incremental:
                return record.retain()
            if previous is None:
                raise Corrupt("delta without an expanded base")
            if record.info.base_checksum != previous.info().checksum:
                raise Corrupt(f"delta base differs at revision {entry.number}")
            try:
                snapshot = previous.apply(record, limits=self.limits)
            except DriverError as error:
                if error.status not in (Status.INVALID_ARGUMENT, Status.MALFORMED_DATA):
                    raise
                raise Corrupt(f"invalid delta at revision {entry.number}") from error
            except (ValueError, TypeError) as error:
                raise Corrupt(f"inconsistent tensor delta at revision {entry.number}") from error
            with snapshot:
                if expanded_size(snapshot) != entry.expanded:
                    raise Corrupt(f"incorrect expanded size at revision {entry.number}")
                return snapshot.retain()

    def replay(self, entries, *, visit=None):
        """Bound peak state ownership to the current image, one patch and its result."""
        current = None
        try:
            for entry in entries:
                next_image = self.verify(current, self.export(entry))
                if current is not None:
                    current.close()
                current = next_image
                if visit is not None:
                    visit(entry, current)
            if current is None:
                raise KeyError("no checkpoint to expand")
            return current.retain()
        finally:
            if current is not None:
                current.close()

    def read(self, revision=0):
        return self.replay(self.catalog.chain(revision))

    def check_target(self, snapshot):
        """Refuse publication of an image this store instance could not restore."""
        info = snapshot.info()
        if (info.storage_bytes > self.limits.storage_bytes
                or info.archive_bytes > self.limits.encoded_bytes
                or info.bindings > self.limits.bindings):
            raise ValueError("snapshot exceeds store image limits")

    def candidate(self, snapshot, *, label, incremental, base=None):
        """Choose a compatible delta only when it saves bytes and fits the depth cap."""
        self.check_target(snapshot)
        _label(label)
        entries = self.catalog.entries
        policy = self.catalog.policy
        if label and any(entry.label == label for entry in entries):
            raise Conflict(f"label already retained: {label}")
        generation = self.catalog.next_generation()
        full_size = expanded_size(snapshot)
        if full_size > policy.bytes:
            raise Full("full image does not fit the checkpoint quota")
        depth = dependency = 0
        changed = None
        if incremental and entries and entries[-1].depth < policy.max_deltas and policy.entries > 1:
            with self.read() if base is None else base.retain() as previous:
                if snapshot.schema == previous.schema:
                    try:
                        delta = snapshot.since(previous)
                    except DriverError as error:
                        # Different mappings, protection or placement
                        # require an independent full checkpoint.
                        if error.status != Status.INVALID_ARGUMENT:
                            raise
                    else:
                        with delta:
                            if delta.info.archive_bytes < snapshot.info().archive_bytes:
                                changed = delta.encode()
                                depth = entries[-1].depth + 1
                                dependency = entries[-1].number
        data = snapshot.encode() if changed is None else changed
        item = Entry(self.catalog.latest + 1, generation, dependency, depth, len(data), full_size,
                     checksum(data), snapshot.info().checksum, time_ns(), label)
        return Stored(item, data)

    def plan(self, policy, *, newest=None, earliest=None):
        """Choose the longest acceptable suffix and account for a promoted delta."""
        entries = self.catalog.entries + ((newest.entry,) if newest else ())
        if not entries:
            raise KeyError("an empty catalog has no compaction boundary")
        start = max(0, len(entries) - policy.entries)
        if earliest is not None:
            start = max(start, earliest - entries[0].number)
        suffix = sum(item.bytes for item in entries[start:])
        for index in range(start, len(entries)):
            item = entries[index]
            suffix -= item.bytes
            if suffix + item.expanded > policy.bytes:
                continue
            sequence = [replace(item, dependency=0, depth=0, bytes=item.expanded)]
            for entry in entries[index+1:]:
                depth = sequence[-1].depth + 1 if entry.incremental else 0
                if depth > policy.max_deltas:
                    break
                sequence.append(replace(entry, depth=depth))
            else:
                return tuple(sequence)
        raise Full("retained history cannot fit the policy")

    def publish(self, policy, *, newest=None, target=None, earliest=None):
        """Prepare at most two archives, then replace one authoritative catalog."""
        serial = self.catalog.next_generation()
        sequence = self.plan(policy, newest=newest, earliest=earliest)
        start = sequence[0]
        first = newest.entry if newest and start.number == newest.entry.number else self.catalog.lookup(start.number)
        if first.incremental:
            if newest and first.number == newest.entry.number:
                archive = target.encode()
            else:
                with self.read(first.number) as snapshot:
                    archive = snapshot.encode()
            promoted = replace(start, checksum=checksum(archive), generation=serial)
            if len(archive) != promoted.expanded:
                raise Corrupt("incorrect size while promoting retained checkpoint")
            self.directory.prepare(promoted, archive)
            sequence = (promoted, *sequence[1:])
        if newest and (not first.incremental or start.number != newest.entry.number):
            self.directory.prepare(newest.entry, newest.archive)
        state = Catalog(serial, policy, sequence)
        self.directory.publish(state)
        deferred = self.directory.release(self.catalog, state)
        return state, deferred
