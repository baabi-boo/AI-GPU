# SPDX-License-Identifier: Apache-2.0
"""Multi-process sharded publication and direct recovery into a new worker topology."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
import os
import struct
import time
from typing import Generic, TypeVar

from aigpu_drm.store import Corrupt
from aigpu_drm.tensor import Packing

from .._util import instance, integer
from ..elastic import Limits, history
from ..group import Group
from ..managed import Budget, Placement, Published, Receipt
from ..managed.checkpoint import _guard, _selector, _tag
from ..managed.protocol import Transaction
from ..replicated import buffers
from ..training.layout import PACKING
from ..transport import Call
from . import frames, manifest, repository, verify
from .catalog import MAX_U64, Revision
from .frames import Encoding, Part
from .manifest import Manifest, Schema
from .recover import Cost, Restore
from .repository import Repository

_T = TypeVar("_T")
_STAMP = struct.Struct("<QQ")


@dataclass(frozen=True, slots=True)
class Saved:
    """The durable revision plus this rank's contribution and CCL traffic."""

    entry: Revision
    part: Part
    receipt: Receipt
    deferred: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Restored(Generic[_T]):
    """An owned local Shard or optimizer State and exact frame selections."""

    entry: Revision
    output: _T
    cost: Cost
    receipt: Receipt

    def retain(self):
        return Restored(self.entry, self.output.retain(), self.cost, self.receipt)

    def __copy__(self):
        return self.retain()

    def close(self):
        self.output.close()

    def __enter__(self):
        self.output.__enter__()
        return self

    def __exit__(self, *args):
        self.close()


def _gather(tx, part):
    """Exchange only fixed-size descriptors. Fit the minimum 16-byte metadata budget."""
    items = [bytearray() for _ in range(tx.size)]
    record = part.encode()
    for pos in range(0, len(record), 16):
        chunk = record[pos:pos + 16]
        for target, received in zip(items, tx._gather("part", chunk), strict=True):
            if len(received) != len(chunk):
                raise ValueError("malformed owner descriptor")
            target.extend(received)
    return tuple(Part.decode(row) for row in items)


def _announce(tx, leader, nonce):
    """Successful return means every member saw the post-fsync announcement."""
    confirmed = tx.root(leader, nonce if tx.rank == leader else b"")
    if confirmed != nonce:
        raise ValueError("checkpoint announcement disagrees with publication")
    tx.barrier("committed")


def _format(plan):
    return Schema(plan) if isinstance(plan, Placement) else Schema.optimizer(plan)


class _Writer:
    def __init__(self, tx, vault, schema, leader, encoding, expected, generation, label):
        self.tx = tx
        self.vault = vault
        self.schema = schema
        self.leader = integer(leader, "leader", tx.size - 1)
        self.encoding = instance(encoding, Encoding, "encoding")
        self.expected = integer(expected, "expected", MAX_U64 - 1)
        self.generation = generation
        self.label = label
        self.local = schema.storage.local(tx.rank)
        request = struct.pack("<BQ", self.leader, self.expected)
        tx.agree(b"VPUT", vault.identity, request, _guard(generation), _tag(label),
                 encoding.encode(), schema.signature())
        length = self.local.logical_bytes
        encoding.count(length)
        tx.budget.admit(length + 4 * min(encoding.frame, length))

    def _prepare(self, directory, state, arrays, identity):
        tx = self.tx
        state.check_new(self.expected, self.label)
        elected = tx.rank == self.leader
        nonce = tx.root(self.leader, os.urandom(16) if elected else b"")
        if len(nonce) != 16 or any(entry.nonce == nonce for entry in state.entries):
            raise ValueError("invalid or reused checkpoint nonce")
        generation = state.next_generation()
        packet = _STAMP.pack(generation, time.time_ns()) if elected else b""
        serial, stamp = _STAMP.unpack(tx.root(self.leader, packet))
        if serial != generation:
            raise ValueError("ranks opened different checkpoint generations")
        part = frames.write(directory, nonce, self.local, arrays, self.encoding)
        parts = _gather(tx, part)
        # Validate every owner's digest against each rank's retained
        # optimizer identity before the leader is allowed to publish.
        record = Manifest(nonce, self.schema, self.encoding, parts, identity)
        data = record.encode()
        entry = record.revision(self.expected + 1, serial, self.label, stamp, data)
        tx.agree(b"VPUB", entry.encode())
        return entry, data, part

    def publish(self, arrays, identity):
        tx = self.tx
        publication = None
        try:
            with self.vault._join(tx, self.leader, self.generation, True) as (directory, previous):
                entry, payload, part = self._prepare(directory, previous, arrays, identity)
                if tx.rank == self.leader:
                    publication = repository.commit(directory, previous, entry, payload)
                _announce(tx, self.leader, entry.nonce)
                deferred = publication.deferred if publication is not None else ()
                return Saved(entry, part, tx.receipt(), deferred)
        except Exception as error:
            if publication is not None:
                raise Published(publication) from error
            raise


def _read(tx, directory, entry, schema, program, limits):
    record = manifest.load(directory, entry)
    record.schema.check(schema)
    tx.agree(b"VGET", entry.encode())
    local = schema.storage.local(tx.rank)
    plan = Restore(record, schema.storage, limits)
    extra = history.charge(program, tx.rank) if program is not None else 0
    tx.budget.admit(local.logical_bytes + max(extra, plan.demand(tx.rank)))
    for spec in local.layouts.values():
        tx.budget.tensor.admit(spec)
    values = buffers.allocate(local)
    cost = plan.walk(directory, tx.rank, values)
    return record, values, cost


def _upload(tx, directory, entry, schema, program, lease, packing, limits):
    record, raw, cost = _read(tx, directory, entry, schema, program, limits)
    if program is None:
        local = schema.storage.local(tx.rank)
        output = local.upload(lease, raw, options=packing, bits=True)
    else:
        decoded = history.History.decode(tx, program, raw)
        if schema == record.schema and decoded.identity != record.identity:
            raise Corrupt("restored optimizer history differs from the saved identity")
        output = decoded.upload(program, tx.rank, lease, tx.group.session._api.path)
    return output, cost


class Vault(Repository):
    """A private shared Linux directory for trusted ranks in a local CCL session.

    Each rank opens the same directory. Save and restore exchange
    control records only. The leader owns a group-wide flock and
    is the only rank permitted to replace the catalog.
    """

    def snapshot(self, revision=0, *, generation=None):
        """Resolve a label or number and remember the exact catalog generation observed."""
        from .snapshot import Point

        with self._pin(generation=generation) as (_, state):
            return Point(self, state.generation, state.lookup(revision))

    def save(self, group, plan, source, *, expected, label="", generation=None, versions=None,
             encoding=Encoding(), leader=0, budget=Budget(), call=Call()):
        """Save a tensor placement and local Shard, or an optimizer and local State.

        The expected revision is mandatory, with zero for a new vault.
        Optional version guards apply only to live tensor shards.
        """
        with instance(group, Group, "group")._transaction() as comm:
            schema = _format(plan)
            tx = Transaction(group, comm, call, budget, schema.size)
            return self._save(tx, schema, plan, source, leader=leader, encoding=encoding,
                              expected=expected, generation=generation, label=label, versions=versions)

    def _save(self, tx, schema, plan, source, *, leader, encoding, expected, generation, label,
              versions=None):
        writer = _Writer(tx, self, schema, leader, encoding, expected, generation, label)
        identity = b""
        if schema.kind == "tensor":
            shard = source
        else:
            if versions is not None:
                raise ValueError("optimizer states do not accept tensor version guards")
            shard = history.require_state(plan, tx.rank, source)
            identity = source.identity
        arrays = buffers.capture(shard, writer.local, versions, tx.budget)
        return writer.publish(arrays, identity)

    def restore(self, group, plan, lease, *, revision=0, generation=None, leader=0, packing=None,
                limits=Limits(), budget=Budget(), call=Call()):
        """Restore exact logical fields under new ownership, even after a process-count change.

        For a Placement, output is a fresh local Shard. For either
        optimizer type it is a complete optimizer State. Dense model
        replicas can be evaluated on the new group as a separate step.
        """
        with instance(group, Group, "group")._transaction() as comm:
            schema = _format(plan)
            tx = Transaction(group, comm, call, budget, schema.size)
            return self._restore(tx, schema, plan, lease, leader=leader, revision=revision,
                                 generation=generation, packing=packing, limits=limits)

    def _restore(self, tx, schema, plan, lease, *, leader, revision, generation, limits, packing=None):
        root = integer(leader, "leader", tx.size - 1)
        program = plan if schema.kind != "tensor" else None
        if program is not None:
            if packing is not None:
                raise ValueError("optimizer states use sealed packing")
            options = PACKING
        else:
            options = Packing() if packing is None else instance(packing, Packing, "packing")
        buffers.admit(schema.storage.local(tx.rank), lease, options)
        tx.agree(b"VPIN", self.identity, bytes((root,)), _selector(revision), _guard(generation),
                 schema.signature())
        with ExitStack() as refs:
            with self._join(tx, root, generation, False) as (directory, state):
                entry = state.lookup(revision)
                output, cost = _upload(tx, directory, entry, schema, program, lease, options, limits)
                refs.enter_context(output)
                tx.barrier("restored")
            result = Restored(entry, output, cost, tx.receipt())
            refs.pop_all()
            return result

    def verify(self, group, *, revision=0, generation=None, leader=0, speeds=None, budget=Budget(),
               call=Call()):
        """Verify every owner stream exactly once across a fresh group of any size.

        This operation needs no board leases and performs no tensor
        allocations. Relative worker speeds inform the owner schedule.
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = Transaction(group, comm, call, budget, group.size)
            root = integer(leader, "leader", tx.size - 1)
            tx.agree(b"VAUD", self.identity, bytes((root,)), _selector(revision), _guard(generation))
            with self._join(tx, root, generation, False) as (directory, state):
                entry = state.lookup(revision)
                record = manifest.load(directory, entry)
                return verify.run(tx, directory, record, entry, speeds)

    def rewrite(self, group, plan, *, expected, revision=0, generation=None, label="",
                destination=None, target_generation=None, leader=0, encoding=Encoding(),
                limits=Limits(), budget=Budget(), call=Call()):
        """Publish a new layout or encoding without allocating device memory.

        The source selection is fixed under one shared lock, which
        is released before a target writer lock is requested. The
        target may be a different private repository. Its expected
        revision and optional target_generation guard are rechecked
        at that later publication boundary, including for self-copies.
        """
        with instance(group, Group, "group")._transaction() as comm:
            schema = _format(plan)
            tx = Transaction(group, comm, call, budget, schema.size)
            target = self if destination is None else instance(destination, Vault, "destination")
            tx.agree(b"VCPY", self.identity, _selector(revision), _guard(generation))
            writer = _Writer(tx, target, schema, leader, encoding, expected, target_generation, label)
            program = plan if schema.kind != "tensor" else None
            with self._join(tx, writer.leader, generation, False) as (directory, state):
                entry = state.lookup(revision)
                record, raw, cost = _read(tx, directory, entry, schema, program, limits)
                identity = b""
                if program is not None:
                    identity = history.History.decode(tx, program, raw).identity
                    if schema == record.schema and identity != record.identity:
                        raise Corrupt("rewritten optimizer differs from its source")
                tx.barrier("read")
            saved = writer.publish(raw, identity)
            return Rewrite(entry, cost, saved)


@dataclass(frozen=True, slots=True)
class Rewrite:
    """Source read cost and destination publication in one reserved transaction."""

    source: Revision
    cost: Cost
    saved: Saved
