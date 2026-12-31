# SPDX-License-Identifier: Apache-2.0
"""Named Cartesian meshes over private process groups with independent progress."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from itertools import product
from math import prod
import re
import struct

from . import _abi, _transport as abi
from ._util import instance, integer, sequence
from .group import Group, _topology
from .request import Options
from .session import Session, _epoch
from .transport import Call, Report


def _name(item):
    if type(item) is not str or re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,30}", item) is None:
        raise ValueError("expected a short ASCII mesh axis name")
    return item


def _coordinates(index, shape):
    terms = []
    for extent in reversed(shape):
        index, part = divmod(index, extent)
        terms.append(part)
    return tuple(reversed(terms))


def _linear(coordinates, shape):
    value = 0
    for item, extent in zip(coordinates, shape, strict=True):
        value = value * extent + integer(item, "mesh coordinate", extent - 1)
    return value


@dataclass(frozen=True, slots=True)
class Line:
    """A subset of axes in caller order, with the other coordinates held fixed."""
    axes: tuple[str, ...]
    members: tuple[int, ...]
    color: int
    key: int


@dataclass(frozen=True, slots=True)
class MeshLayout:
    """Row-major logical coordinates mapped to a permutation of session ranks."""
    axes: tuple[str, ...]
    shape: tuple[int, ...]
    ranks: tuple[int, ...] | None = None

    def __post_init__(self):
        axes = tuple(_name(v) for v in sequence(self.axes, "mesh axes", _abi.MAX_DIMENSIONS, 1))
        if len(axes) != len(set(axes)):
            raise ValueError("repeated mesh axis")
        terms = sequence(self.shape, "mesh dimensions", len(axes), len(axes))
        shape = tuple(integer(v, "dimension", _abi.MAX_RANKS, 1) for v in terms)
        number = integer(prod(shape), "mesh size", _abi.MAX_RANKS, 1)
        ranks = tuple(range(number))
        if self.ranks is not None:
            values = sequence(self.ranks, "mesh permutation", number, number)
            ranks = tuple(integer(v, "rank", number - 1) for v in values)
            if len(set(ranks)) != number:
                raise ValueError("mesh must include every rank exactly once")
        object.__setattr__(self, "axes", axes)
        object.__setattr__(self, "shape", shape)
        object.__setattr__(self, "ranks", ranks)

    @property
    def size(self):
        return len(self.ranks)

    def dimension(self, axis):
        return self.shape[self.axes.index(_name(axis))]

    def coordinates(self, rank):
        index = self.ranks.index(integer(rank, "rank", self.size - 1))
        return _coordinates(index, self.shape)

    def rank(self, coordinates):
        values = sequence(coordinates, "coordinates", len(self.shape), len(self.shape))
        return self.ranks[_linear(values, self.shape)]

    def _axes(self, selection):
        if isinstance(selection, str):
            values = (selection,)
        else:
            values = sequence(selection, "selected axes", len(self.axes), 1)
        names = tuple(_name(value) for value in values)
        if len(names) != len(set(names)) or not set(names).issubset(self.axes):
            raise ValueError("expected distinct axes in this mesh")
        return names

    def line(self, rank, axes):
        """Vary selected coordinates in the specified order, last axis fastest."""
        selected = self._axes(axes)
        positions = tuple(self.axes.index(name) for name in selected)
        fixed = tuple(i for i in range(len(self.axes)) if i not in positions)
        local = self.coordinates(rank)
        color = _linear((local[i] for i in fixed), (self.shape[i] for i in fixed))
        varying = tuple(self.shape[i] for i in positions)
        key = _linear((local[i] for i in positions), varying)
        members = []
        for coordinates in product(*(range(length) for length in varying)):
            current = list(local)
            for position, value in zip(positions, coordinates, strict=True):
                current[position] = value
            members.append(self.rank(current))
        return Line(selected, tuple(members), color, key)

    def _agreement(self, axes, epoch):
        result = bytearray(struct.pack("<4sQBB", b"MSH1", epoch, len(self.axes), len(axes)))
        for name, extent in zip(self.axes, self.shape, strict=True):
            result.extend((len(name), extent))
            result.extend(name.encode("ascii"))
        result.extend(self.ranks)
        for selection in axes:
            result.append(len(selection))
            result.extend(self.axes.index(name) for name in selection)
        return bytes(result)


@dataclass(frozen=True, slots=True)
class AxisGroup:
    line: Line
    group: Group
    split: Report

    @property
    def session(self):
        return self.group.session


def _split(layout, parent, handle, topology, selection, epoch, options, call, cleanup):
    line = layout.line(parent.rank, selection)
    split = parent._split(handle, epoch, line.color, line.key, call)
    child = cleanup.enter_context(split.child)
    if child.rank != line.key or split.members != line.members:
        raise ValueError("subgroup membership differs from the Cartesian layout")
    with topology.subset(line.members) as graph:
        group = cleanup.enter_context(Group(child, topology=graph, options=options))
    return AxisGroup(line, group, split.report)


class ProcessMesh:
    """One rank's set of named, independently ordered child groups.

    The parent communicator remains caller-owned and usable after creation.
    Close only when local child operations have finished. An exception on
    scope exit aborts the children before releasing them.
    """

    def __init__(self, session, layout, epoch, *, axes=None, topology=None, options=Options(),
                 call=Call()):
        parent = instance(session, Session, "session")
        with parent._active() as handle, ExitStack() as cleanup:
            try:
                self._initialize(parent, handle, layout, epoch, axes, topology, options,
                                 call, cleanup)
                self._lifetime = cleanup.pop_all()
            except BaseException:
                parent._api.Abort(handle)
                raise

    def _initialize(self, session, comm, layout, epoch, axes, topology, options, call, cleanup):
        self._layout = instance(layout, MeshLayout, "layout")
        self._rank = session.rank
        if layout.size != session.size:
            raise ValueError("Cartesian mesh size differs from parent group")
        instance(options, Options, "options")
        selected = layout.axes if axes is None else sequence(axes, "mesh groups", maximum=32,
                                                            minimum=1)
        keys = tuple(layout._axes(line) for line in selected)
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate mesh group")
        start = _epoch(epoch)
        stop = start + len(keys)
        if stop - 1 > abi.MAX_U64 or start <= session.epoch < stop:
            raise ValueError("mesh requires a fresh range of child epochs")
        identity = layout._agreement(keys, start)
        metadata = session._gather(comm, identity, call)
        if any(item != identity for item in metadata.records):
            raise ValueError("ranks disagree on Cartesian mesh placement")
        self._groups = {}
        with _topology(session, topology) as graph:
            for offset, key in enumerate(keys):
                self._groups[key] = _split(layout, session, comm, graph, key, start + offset,
                                           options, call, cleanup)
        self._ready = session._barrier(comm, call)

    @property
    def layout(self):
        return self._layout

    @property
    def rank(self):
        return self._rank

    @property
    def coordinates(self):
        return self.layout.coordinates(self.rank)

    @property
    def groups(self):
        return tuple(self._groups)

    @property
    def ready(self):
        return self._ready

    @property
    def closed(self):
        return self._lifetime is None

    def _check(self):
        if self.closed:
            raise _abi.CollectiveError(_abi.Status.INVALID_HANDLE, "mesh closed")

    def __getitem__(self, axes):
        self._check()
        return self._groups[self.layout._axes(axes)]

    def abort(self):
        self._check()
        for entry in self._groups.values():
            if not entry.session.closed:
                entry.session.abort()

    def close(self):
        if not self.closed:
            cleanup, self._lifetime = self._lifetime, None
            cleanup.close()

    def __enter__(self):
        self._check()
        return self

    def __exit__(self, kind, *args):
        try:
            if kind is not None and not self.closed:
                self.abort()
        finally:
            self.close()
