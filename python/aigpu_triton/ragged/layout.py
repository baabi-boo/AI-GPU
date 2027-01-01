# SPDX-License-Identifier: Apache-2.0
"""Static launch partitioning for row-major data with ragged final dimensions."""

from __future__ import annotations

from array import array
from bisect import bisect_left, bisect_right
from collections import deque
from dataclasses import asdict, dataclass, field
from itertools import accumulate

from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.types import integer
from aigpu_cc.rv64.build import sha256

from ..contracts import ResourceError, require


_MAX_ROWS = 1 << 16
_MAX_BLOCK = 1 << 16
_MAX_CELLS = 1 << 22
_MAX_TOTAL = (1 << 31)-1
_INFINITY = 1 << 62


@dataclass(frozen=True, slots=True)
class Shape:
    """Compressed row pointers, with a single contiguous array of live elements."""

    lengths: tuple[int, ...]
    offsets: tuple[int, ...] = field(init=False, repr=False)

    def __post_init__(self):
        require(type(self.lengths) in (tuple, list) and 1 <= len(self.lengths) <= _MAX_ROWS,
                f"expected between one and {_MAX_ROWS} rows")
        lengths = tuple(integer(x, "row length", 0, _MAX_BLOCK) for x in self.lengths)
        offsets = tuple(accumulate(lengths, initial=0))
        integer(offsets[-1], "total elements", 1, _MAX_TOTAL)
        object.__setattr__(self, "lengths", lengths)
        object.__setattr__(self, "offsets", offsets)

    @classmethod
    def from_offsets(cls, offsets):
        require(type(offsets) in (tuple, list) and 2 <= len(offsets) <= _MAX_ROWS+1,
                "expected one more offset than rows")
        for x in offsets:
            integer(x, "offset", 0, _MAX_TOTAL)
        require(offsets[0] == 0, "first row offset must be zero")
        return cls(tuple(b-a for a, b in zip(offsets, offsets[1:])))

    @property
    def rows(self):
        return len(self.lengths)

    @property
    def elements(self):
        return self.offsets[-1]

    def row(self, index):
        integer(index, "row index", 0, self.rows-1)
        return slice(self.offsets[index], self.offsets[index+1])

    def locate(self, offset):
        integer(offset, "flat position", 0, self.elements-1)
        row = bisect_right(self.offsets, offset)-1
        return row, offset-self.offsets[row]


@dataclass(frozen=True, slots=True)
class Limits:
    """Static block choices, search complexity and physical staging limits."""

    widths: tuple[int, ...] = tuple(1 << i for i in range(3, 17))
    programs: int = 1024
    tile_elements: int = 1 << 18
    launches: int = 64
    padded_elements: int = 1 << 24
    transitions: int = 1 << 23
    staging_bytes: int = 64 << 20
    result_bytes: int = 128 << 20
    input_bytes: int = 128 << 20

    def __post_init__(self):
        require(type(self.widths) in (tuple, list) and 1 <= len(self.widths) <= 64,
                "expected up to 64 permitted block widths")
        widths = tuple(integer(k, "block width", 1, _MAX_BLOCK) for k in self.widths)
        require(tuple(sorted(set(widths))) == widths, "block widths must be strictly increasing")
        object.__setattr__(self, "widths", widths)
        for name, maximum in (
                ("programs", _MAX_ROWS), ("tile_elements", _MAX_CELLS), ("launches", 256),
                ("padded_elements", _MAX_TOTAL), ("transitions", 1 << 26),
                ("staging_bytes", _MAX_TOTAL), ("result_bytes", _MAX_TOTAL), ("input_bytes", _MAX_TOTAL)):
            integer(getattr(self, name), name, 1, maximum)


@dataclass(frozen=True, slots=True)
class Staging:
    """Dense input and output payload per cell, plus fixed metadata per program."""

    sample: int = 4
    row: int = 4

    def __post_init__(self):
        integer(self.sample, "bytes per cell", 1, _MAX_TOTAL)
        integer(self.row, "bytes per program", 0, _MAX_TOTAL)

    def bytes_per_program(self, width):
        integer(width, "row width", 1, _MAX_BLOCK)
        return width*self.sample+self.row


@dataclass(frozen=True, slots=True)
class Tile:
    """A physical batch of program IDs mapped back to original rows."""

    ordinal: int
    width: int
    rows: tuple[int, ...]
    live: int

    @property
    def programs(self):
        return len(self.rows)

    @property
    def geometry(self):
        return self.programs, self.width

    @property
    def cells(self):
        return self.programs*self.width

    @property
    def padding(self):
        return self.cells-self.live

    def describe(self):
        return {**asdict(self), "programs": self.programs, "cells": self.cells, "padding": self.padding}


@dataclass(frozen=True, slots=True)
class Position:
    row: int
    column: int
    offset: int | None
    tile: int
    program: int
    local: int


@dataclass(frozen=True, slots=True)
class Choice:
    """Minimum dense cell count at one exact number of launches."""

    launches: int
    cells: int

    def score(self, penalty):
        integer(penalty, "launch penalty", 0, _MAX_TOTAL)
        return self.cells+self.launches*penalty


@dataclass(frozen=True, slots=True)
class _Group:
    first: int
    stop: int
    width: int
    capacity: int

    def origin(self, count):
        return max(count-1, self.first+1-self.capacity)

    def work(self, count):
        return max(0, self.stop-self.origin(count))


def _groups(shape, order, limits, minimum, staging):
    """Collapse sorted row endpoints having equal charge and capacity."""
    groups = []
    for index, row in enumerate(order):
        length = max(shape.lengths[row], minimum)
        slot = bisect_left(limits.widths, length)
        if slot == len(limits.widths):
            raise ResourceError(f"row {row} needs at least {length} columns")
        width = limits.widths[slot]
        cap = min(limits.programs, limits.tile_elements//width,
                  limits.staging_bytes//staging.bytes_per_program(width))
        if not cap:
            raise ResourceError(f"cannot admit a single row with {width} columns")
        if not groups or groups[-1].width != width:
            groups.append(_Group(index, index+1, width, cap))
        else:
            last = groups[-1]
            groups[-1] = _Group(last.first, index+1, width, cap)
    return groups


def _relax(group, cost, prior, previous, count):
    """One pass over all feasible starts for this width and launch count.

    A rectangle of width w covering sorted rows [j,i) costs w*(i-j).
    Minimize prior[j]-w*j inside a sliding window of legal starts j.
    Equal prices keep the earliest start, making tie breaks independent
    of dictionary order and avoiding a quadratic predecessor table.
    """
    width = group.width
    start = group.origin(count)
    candidates = deque()
    for end in range(max(group.first+1, count), group.stop+1):
        while candidates and candidates[0][1] < end-group.capacity:
            candidates.popleft()
        while start < end:
            if prior[start] != _INFINITY:
                term = prior[start]-width*start
                while candidates and candidates[-1][0] > term:
                    candidates.pop()
                candidates.append((term, start))
            start += 1
        if candidates:
            score, head = candidates[0]
            cost[end] = score+end*width
            previous[end] = head


def _solve(shape, groups, limits):
    count = min(limits.launches, shape.rows)
    visits = sum(g.work(i) for g in groups for i in range(1, count+1))
    if visits > limits.transitions:
        raise ResourceError(f"row placement requires {visits} predecessor visits, limit {limits.transitions}")
    prior = [0]+[_INFINITY]*shape.rows
    choices = []
    routes = []
    for i in range(1, count+1):
        cost = [_INFINITY]*(shape.rows+1)
        previous = array("i", [-1])*(shape.rows+1)
        for group in groups:
            _relax(group, cost, prior, previous, i)
        prior = cost
        routes.append(previous)
        if cost[-1] <= limits.padded_elements:
            choices.append(Choice(i, cost[-1]))
    if not choices:
        raise ResourceError("no sorted row partition fits the launch and padded-element limits")
    return choices, routes, visits


def _materialize(shape, order, groups, parents, choice):
    tiles = []
    end = shape.rows
    cursor = len(groups)-1
    for count in range(choice.launches, 0, -1):
        while end <= groups[cursor].first:
            cursor -= 1
        band = groups[cursor]
        head = parents[count-1][end]
        require(0 <= head < end <= band.stop and end-head <= band.capacity,
                "inconsistent row placement backpointer")
        rows = order[head:end]
        live = sum(shape.lengths[row] for row in rows)
        tiles.append(Tile(count-1, band.width, rows, live))
        end = head
    require(end == 0 and sum(t.cells for t in tiles) == choice.cells,
            "placement differs from the estimated padded area")
    return tuple(reversed(tiles))


@dataclass(frozen=True, slots=True, init=False)
class Layout:
    """Optimize static padding plus one charge per launch over length-sorted rows."""

    shape: Shape
    limits: Limits
    minimum: int
    penalty: int
    staging: Staging
    tiles: tuple[Tile, ...]
    candidates: tuple[Choice, ...]
    selected: Choice
    visits: int
    placement: tuple[tuple[int, int], ...] = field(repr=False)

    def __init__(self, shape: Shape, *, limits=Limits(), minimum=1, penalty=128, staging=Staging()):
        require(type(shape) is Shape and type(limits) is Limits, "expected a ragged shape and limits")
        require(type(staging) is Staging, "expected a staging footprint")
        integer(minimum, "minimum row width", 1, _MAX_BLOCK)
        integer(penalty, "per-launch cost", 0, _MAX_TOTAL)
        order = tuple(sorted(range(shape.rows), key=shape.lengths.__getitem__))
        groups = _groups(shape, order, limits, minimum, staging)
        choices, parents, visits = _solve(shape, groups, limits)
        selected = min(choices, key=lambda c: (c.score(penalty), c.launches))
        tiles = _materialize(shape, order, groups, parents, selected)
        addresses = [None]*shape.rows
        for tile in tiles:
            for program, row in enumerate(tile.rows):
                addresses[row] = tile.ordinal, program
        require(all(addresses), "missing row owner")
        for name, value in (("shape", shape), ("limits", limits), ("minimum", minimum),
                            ("penalty", penalty), ("tiles", tiles), ("candidates", tuple(choices)),
                            ("selected", selected), ("visits", visits), ("placement", tuple(addresses)),
                            ("staging", staging)):
            object.__setattr__(self, name, value)

    def route(self, offset):
        """Locate a live flattened sample in a launch buffer."""
        row, column = self.shape.locate(offset)
        tile, program = self.placement[row]
        return self.position(tile, program, column)

    def position(self, tile, program, column):
        """Invert a physical coordinate. Padding has no flat source offset."""
        integer(tile, "tile index", 0, len(self.tiles)-1)
        group = self.tiles[tile]
        integer(program, "program index", 0, group.programs-1)
        integer(column, "column", 0, group.width-1)
        row = group.rows[program]
        index = self.shape.offsets[row]+column if column < self.shape.lengths[row] else None
        return Position(row, column, index, tile, program, program*group.width+column)

    @property
    def padding(self):
        return self.selected.cells-self.shape.elements

    @property
    def signatures(self):
        return tuple(dict.fromkeys(tile.geometry for tile in self.tiles))

    def describe(self):
        return {
            "format": "aigpu.ragged.layout.v1",
            "lengths": self.shape.lengths, "limits": asdict(self.limits),
            "staging": asdict(self.staging),
            "minimum": self.minimum, "penalty": self.penalty,
            "choices": [asdict(x) for x in self.candidates],
            "selected": asdict(self.selected), "cost": self.selected.score(self.penalty),
            "live": self.shape.elements, "padding": self.padding,
            "visits": self.visits, "signatures": self.signatures,
            "tiles": [t.describe() for t in self.tiles],
        }

    def digest(self):
        return sha256(encode_json(self.describe()))
