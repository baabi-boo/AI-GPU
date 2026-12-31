# SPDX-License-Identifier: Apache-2.0
"""Leader-owned durable tensor snapshots with rank-count independent restore."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
import struct

from aigpu_drm import Lease
from aigpu_drm.images import _name
from aigpu_drm.store import Store
from aigpu_drm.tensor import Packing

from .._util import instance, integer
from ..group import Group
from ..transport import Call
from .exchange import Delivery, Exchange
from .placement import Placement
from .protocol import Budget, Receipt, Transaction
from .schedule import Footprint


_HEADER = struct.Struct("<4sQQQI")
_MAX = (1 << 64) - 1


def _tag(value):
    if type(value) is not str:
        raise TypeError("expected a plain string label")
    return _name(value) if value else b""


def _guard(value):
    if value is None:
        return b"-"
    return b"+" + struct.pack("<Q", integer(value, "generation", _MAX))


def _selector(value):
    if isinstance(value, str):
        if not value:
            raise ValueError("empty checkpoint label")
        return b"@" + _tag(value)
    return b"#" + struct.pack("<Q", integer(value, "revision", _MAX))


@dataclass(frozen=True, slots=True)
class Token:
    """One immutable revision and the catalog generation used for its selection."""

    revision: int
    generation: int
    bytes: int
    checksum: int
    label: str

    def __post_init__(self):
        generation = integer(self.generation, "generation", _MAX, 1)
        integer(self.revision, "revision", generation, 1)
        integer(self.bytes, "expanded bytes", 1 << 30, 1)
        integer(self.checksum, "checksum", 0xffffffff)
        _tag(self.label)

    def encode(self):
        header = _HEADER.pack(b"RVS1", self.revision, self.generation, self.bytes, self.checksum)
        return header + _tag(self.label)

    @classmethod
    def decode(cls, data):
        if type(data) is not bytes or not _HEADER.size <= len(data) <= _HEADER.size + 63:
            raise ValueError("invalid checkpoint decision record size")
        magic, number, serial, size, checksum = _HEADER.unpack_from(data)
        if magic != b"RVS1":
            raise ValueError("invalid checkpoint decision record")
        return cls(number, serial, size, checksum, data[_HEADER.size:].decode("ascii"))

    @classmethod
    def select(cls, catalog, revision=0):
        entry = catalog.lookup(revision)
        return cls(entry.number, catalog.generation, entry.expanded, entry.state, entry.label)


@dataclass(frozen=True, slots=True)
class Saved:
    """Durable revision information agreed by all ranks. Deferred cleanup is leader-local."""

    token: Token
    work: Footprint
    receipt: Receipt
    deferred: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Restored:
    """The selected revision and a newly allocated local shard."""

    token: Token
    delivery: Delivery

    @property
    def shard(self):
        return self.delivery.shard

    def retain(self):
        return type(self)(self.token, self.delivery.retain())

    def __copy__(self):
        return self.retain()

    def close(self):
        self.delivery.close()

    def __enter__(self):
        self.delivery.__enter__()
        return self

    def __exit__(self, *args):
        self.close()


class Published(RuntimeError):
    """The leader committed a revision, but announcement to all members failed."""

    def __init__(self, publication):
        self.publication = publication
        entry = publication.latest
        super().__init__(f"revision {entry.number} is durable but its group acknowledgement failed")


def _leader(group, rank, store):
    if group.rank == rank:
        instance(store, Store, "checkpoint store")
    elif store is not None:
        raise ValueError("only the leader supplies the checkpoint store")


def _selected(store, revision, generation):
    state = store.catalog()
    state.guard(generation=generation)
    token = Token.select(state, revision)
    # Identity is pinned to a revision number. A writer can compact
    # between these calls. A missing revision fails rather than reading
    # a newer tip or a subsequently reused label.
    with store.read(token.revision) as image:
        if image.info().checksum != token.checksum:
            raise ValueError("checkpoint selection and expanded image disagree")
        return token, image.retain()


@dataclass(frozen=True, slots=True, init=False)
class Checkpoint:
    """Canonical dense global storage with no world-size-dependent padding or rank IDs.

    A save collects logical values into one fresh pack on the leader's
    scratch lease. A restore reads the global image on the leader and
    expands directly into the requested placement in one all-to-all.
    """

    placement: Placement
    root: int
    collect: Exchange
    distribute: Exchange

    def __init__(self, placement, root=0, *, pairs=1 << 20, blocks=1 << 17):
        size = instance(placement, Placement, "placement").size
        leader = integer(root, "root", size - 1)
        collect = Exchange(placement, placement.root(leader), pairs=pairs, blocks=blocks)
        object.__setattr__(self, "placement", placement)
        object.__setattr__(self, "root", leader)
        object.__setattr__(self, "collect", collect)
        object.__setattr__(self, "distribute", collect.inverse())

    def save(self, group, source, *, expected, scratch=None, store=None, generation=None, label="",
             versions=None, incremental=True, budget=Budget(), call=Call()):
        """Publish an immutable global checkpoint only after all private uploads succeed.

        The leader supplies the store and scratch lease. Every member
        supplies the expected tip, optional generation and new label.
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = Transaction(group, comm, call, budget, self.placement.size)
            return self._save(tx, source, expected=expected, scratch=scratch, store=store,
                              generation=generation, label=label, versions=versions,
                              incremental=incremental)

    def _save(self, tx, source, *, expected, scratch, store, generation, label, versions, incremental):
        """Share the caller's transaction when checkpointing a compound operation."""
        group = tx.group
        _leader(group, self.root, store)
        if tx.rank == self.root:
            instance(scratch, Lease, "scratch lease")
        elif scratch is not None:
            raise ValueError("only the leader supplies the scratch lease")
        if type(incremental) is not bool:
            raise TypeError("incremental must be bool")
        number = integer(expected, "expected", _MAX - 1)
        request = struct.pack("<BBQ", self.root, incremental, number)
        tx.agree(b"SAVE", request, _guard(generation), _tag(label), self.collect.schedule.signature())
        tx.admit_root(_HEADER.size + len(label))
        work = self.collect.schedule.work(tx.rank)
        publication = None
        with self.collect._move(tx, source, scratch, versions, Packing(mapped=False)) as collected:
            if tx.rank == self.root:
                with collected.bundle() as bundle:
                    publication = store.capture(bundle, expected=number, generation=generation,
                                                label=label, incremental=incremental)
        try:
            payload = Token.select(publication.catalog).encode() if publication else b""
            token = Token.decode(tx.root(self.root, payload))
            if token.label != label or token.revision != number + 1:
                raise ValueError("leader announced a different checkpoint")
            if generation is not None and token.generation != int(generation) + 1:
                raise ValueError("unexpected checkpoint generation")
            tx.barrier("published")
            deferred = publication.deferred if publication else ()
            return Saved(token, work, tx.receipt(), deferred)
        except Exception as error:
            if publication is not None:
                raise Published(publication) from error
            raise

    def load(self, group, lease, *, store=None, revision=0, generation=None, packing=Packing(),
             budget=Budget(), call=Call()):
        """Restore one selected dense image into a new per-rank placement."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = Transaction(group, comm, call, budget, self.placement.size)
            return self._load(tx, lease, store=store, revision=revision, generation=generation,
                              packing=packing)

    def _load(self, tx, lease, *, store, revision, generation, packing):
        """Retain a single revision without releasing the caller's session reservation."""
        group = tx.group
        with ExitStack() as refs:
            _leader(group, self.root, store)
            tx.agree(b"LOAD", bytes((self.root,)), _selector(revision), _guard(generation),
                     self.distribute.schedule.signature())
            data = None
            payload = b""
            if tx.rank == self.root:
                selected, image = _selected(store, revision, generation)
                data = refs.enter_context(image)
                payload = selected.encode()
            local = self.distribute.source.local(tx.rank)
            source = refs.enter_context(local.bind(data))
            token = Token.decode(tx.root(self.root, payload))
            if generation is not None and token.generation != int(generation):
                raise ValueError("unexpected checkpoint generation")
            if isinstance(revision, str):
                if token.label != revision:
                    raise ValueError("checkpoint label mismatch")
            elif revision and token.revision != int(revision):
                raise ValueError("checkpoint number mismatch")
            result = refs.enter_context(self.distribute._move(tx, source, lease, None, packing))
            work = self.distribute.schedule.work(tx.rank)
            return Restored(token, Delivery(result.retain(), work, tx.receipt()))
