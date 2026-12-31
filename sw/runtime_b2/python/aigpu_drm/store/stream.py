# SPDX-License-Identifier: Apache-2.0
"""Streaming migration of a selected interval of typed checkpoint history."""

from __future__ import annotations

from dataclasses import dataclass, replace
import struct

from . import catalog
from .catalog import Catalog, Conflict, Corrupt, Full
from .records import Stored, checksum

_MAGIC = b"AGTPAK01"
_HEADER = struct.Struct("<8sII")
_CHUNK = 1 << 20


@dataclass(frozen=True, slots=True)
class Transfer:
    """Successful send or durable receive. Byte count includes the framing."""

    catalog: Catalog
    bytes: int
    records: int
    deltas: int


def _report(state, total):
    return Transfer(state, total, len(state.entries), sum(item.incremental for item in state.entries))


def _write(stream, data):
    """Blocking stream adapters can complete only a prefix of each request."""
    with memoryview(data) as view:
        cursor = 0
        while cursor < len(data):
            size = min(_CHUNK, len(data) - cursor)
            count = stream.write(view[cursor:cursor + size])
            if type(count) is not int or not 0 < count <= size:
                raise OSError("invalid write count from checkpoint stream")
            cursor += count
    return len(data)


def _read(stream, size):
    result = bytearray(size)
    cursor = 0
    while cursor < size:
        request = min(_CHUNK, size - cursor)
        block = stream.read(request)
        if type(block) is not bytes or len(block) > request:
            raise OSError("invalid read from checkpoint stream")
        if not block:
            raise Corrupt("truncated checkpoint stream")
        result[cursor:cursor + len(block)] = block
        cursor += len(block)
    return bytes(result)


def _interval(reader, first, last):
    """Decouple a prefix dependency without materializing the remaining suffix."""
    source = reader.catalog
    stop = source.lookup(last)
    start = source.lookup(source.earliest if first is None else first)
    if start.number > stop.number:
        raise ValueError("first selected checkpoint exceeds the last")
    promoted = None
    if start.incremental:
        with reader.read(start.number) as snapshot:
            promoted = snapshot.encode()
        if len(promoted) != start.expanded:
            raise Corrupt("incorrect length after dependency promotion")
        start = replace(start, bytes=start.expanded, depth=0, dependency=0, checksum=checksum(promoted))
    result = [start]
    begin = start.number - source.earliest + 1
    end = stop.number - source.earliest + 1
    for item in source.entries[begin:end]:
        depth = result[-1].depth + 1 if item.incremental else 0
        result.append(replace(item, depth=depth))
    # Promotion can increase the packaged interval beyond the original
    # retention bytes even though it contains fewer records.
    limit = max(source.policy.bytes, sum(entry.bytes for entry in result))
    state = Catalog(source.generation, replace(source.policy, bytes=limit), tuple(result))
    return state, promoted


def send(reader, stream, first, last):
    """Validate a chain as it is sent. A failed send has no valid receipt."""
    state, promoted = _interval(reader, first, last)
    index = catalog.encode(state)
    total = _write(stream, _HEADER.pack(_MAGIC, len(index), 0))
    total += _write(stream, index)
    current = None
    try:
        for entry in state.entries:
            if promoted is not None:
                stored = Stored(entry, promoted)
                promoted = None
            else:
                stored = reader.export(entry)
            image = reader.verify(current, stored)
            if current is not None:
                current.close()
            current = image
            total += _write(stream, stored.archive)
    finally:
        if current is not None:
            current.close()
    return _report(state, total)


def _admit(reader, incoming):
    policy = reader.catalog.policy
    if not incoming.entries:
        raise Corrupt("cannot receive an empty history")
    if len(incoming.entries) > policy.entries:
        raise Full("incoming history exceeds the local record count")
    if incoming.retained_bytes > policy.bytes:
        raise Full("incoming history exceeds the local byte quota")
    if any(entry.depth > policy.max_deltas for entry in incoming.entries):
        raise Full("incoming dependency chain exceeds the local limit")
    if any(entry.expanded > reader.maximum for entry in incoming.entries):
        raise ValueError("incoming record exceeds configured image limits")
    result = replace(incoming, policy=policy)
    result.validate()
    return result


def receive(reader, stream, end):
    """Publish once after every envelope and its expanded result have been checked."""
    if reader.catalog.entries:
        raise Conflict("history migration requires an empty destination")
    magic, size, reserved = _HEADER.unpack(_read(stream, _HEADER.size))
    if magic != _MAGIC or reserved or size > catalog.MAX_CATALOG:
        raise Corrupt("invalid checkpoint stream header")
    state = _admit(reader, catalog.decode(_read(stream, size)))
    total = _HEADER.size + size
    current = None
    try:
        for entry in state.entries:
            stored = Stored(entry, _read(stream, entry.bytes))
            image = reader.verify(current, stored)
            if current is not None:
                current.close()
            current = image
            reader.directory.prepare(entry, stored.archive)
            total += entry.bytes
        if end:
            trailing = stream.read(1)
            if type(trailing) is not bytes or trailing:
                raise Corrupt("checkpoint stream lacks an exact end")
    finally:
        if current is not None:
            current.close()
    reader.directory.publish(state)
    return _report(state, total)
