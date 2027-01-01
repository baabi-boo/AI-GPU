# SPDX-License-Identifier: Apache-2.0
"""Exact size and distortion tradeoffs for dense versus packed projections."""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
import math

from ..errors import InvalidRequest, ResourceLimit, boolean, check, integer, number, state


@dataclass(frozen=True, slots=True)
class Option:
    """A positive saving with the measured distortion cost of one projection."""

    name: str
    saved_bytes: int
    penalty: float
    required: bool = False

    def __post_init__(self):
        check(isinstance(self.name, str) and self.name, "missing projection name")
        object.__setattr__(self, "saved_bytes", integer(self.saved_bytes, "saved bytes", 1))
        object.__setattr__(self, "penalty", number(self.penalty, "projection penalty", 0.))
        boolean(self.required, "required option")


@dataclass(frozen=True, slots=True)
class SearchLimits:
    """Resource limits on the exact search. Exhaustion never returns a partial answer."""

    items: int = 65536
    states: int = 65536
    transitions: int = 5000000
    mask_bytes: int = 64 << 20

    def __post_init__(self):
        for key in ("items", "states", "transitions", "mask_bytes"):
            object.__setattr__(self, key, integer(getattr(self, key), "search " + key, 1))


@dataclass(frozen=True, slots=True)
class Selection:
    saved_bytes: int
    penalty: float
    names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _State:
    saved: int
    cost: int
    count: int
    mask: int

    def plus(self, other):
        return _State(self.saved + other.saved, self.cost + other.cost,
                      self.count + other.count, self.mask | other.mask)


_EMPTY = _State(0, 0, 0, 0)


@dataclass(frozen=True, slots=True)
class Frontier:
    """Nondominated solutions ordered by increasing saved bytes and penalty."""

    options: tuple[Option, ...]
    max_count: int
    transitions: int
    peak_states: int
    _scale: int
    _points: tuple[_State, ...]

    def __len__(self):
        return len(self._points)

    @property
    def max_savings(self):
        return self._points[-1].saved

    def _selection(self, point):
        names = tuple(item.name for i, item in enumerate(self.options) if (point.mask >> i) & 1)
        state(len(names) == point.count, "inconsistent selection count")
        return Selection(point.saved, point.cost / self._scale, names)

    def solutions(self):
        """Iterate one optimal configuration for each useful payload size."""
        for point in self._points:
            yield self._selection(point)

    def choose(self, minimum_saving):
        need = integer(minimum_saving, "minimum byte saving")
        index = bisect_left(self._points, need, key=lambda point: point.saved)
        check(index < len(self), f"need to save {need} bytes but at most {self.max_savings} can be saved",
              ResourceLimit)
        return self._selection(self._points[index])


def _units(items):
    # IEEE finite values share a power-of-two denominator. Exact integer
    # costs keep a small but decisive improvement alongside a much larger
    # mandatory cost. The final report alone rounds back to binary64.
    ratios = [item.penalty.as_integer_ratio() for item in items]
    scale = max((denominator for _, denominator in ratios), default=1)
    costs = [numerator * (scale // denominator) for numerator, denominator in ratios]
    try:
        total = sum(costs) / scale
    except OverflowError as exc:
        raise InvalidRequest("aggregate projection penalty overflows") from exc
    check(math.isfinite(total), "nonfinite aggregate projection penalty")
    return scale, costs


def _group_choices(group, limit, options, costs):
    # For projections with equal byte savings any optimum selecting t of
    # them can take the t cheapest. Prefixes avoid enumerating 2**n subsets.
    yield _EMPTY
    if limit <= 0:
        return
    total = _EMPTY
    for index in sorted(group, key=lambda i: (costs[i], i))[:limit]:
        total = total.plus(_State(options[index].saved_bytes, costs[index], 1, 1 << index))
        yield total


def _reduce(candidates, *, limited, maximum):
    """Remove states dominated by a cheaper solution saving at least as much.

    With a count constraint, an otherwise inferior state can retain more
    slots for subsequent groups. Query only solutions using no more slots.
    The prefix minimum tree is indexed by the selection count plus one.
    """
    ranked = sorted(candidates, key=lambda point: (-point.saved, point.count, point.cost, point.mask))
    if not limited:
        best = None
        result = []
        for point in ranked:
            if best is None or point.cost < best:
                result.append(point)
                best = point.cost
        return result
    prefix = [None] * (maximum + 2)
    result = []
    for point in ranked:
        slot = point.count + 1
        while slot:
            previous = prefix[slot]
            if previous is not None and previous <= point.cost:
                break
            slot -= slot & -slot
        if slot:
            continue
        result.append(point)
        slot = point.count + 1
        while slot < len(prefix):
            if prefix[slot] is None or point.cost < prefix[slot]:
                prefix[slot] = point.cost
            slot += slot & -slot
    return result


def _options(values, limits):
    check(isinstance(limits, SearchLimits), "expected search limits")
    try:
        iterator = iter(values)
    except TypeError as exc:
        raise InvalidRequest("projection options must be iterable") from exc
    table = {}
    for item in iterator:
        check(len(table) < limits.items, "too many projection options", ResourceLimit)
        check(isinstance(item, Option), "expected a projection option")
        check(item.name not in table, f"repeated projection {item.name}")
        table[item.name] = item
    result = tuple(table[key] for key in sorted(table))
    integer(sum(item.saved_bytes for item in result), "total possible saving")
    return result


def frontier(values, *, max_count=None, limits=SearchLimits()):
    """Find the exact Pareto frontier for a bounded additive distortion model.

    Among equal-cost solutions prefer larger savings, then fewer selected
    projections, then the smallest bitset using names in ascending order.
    """
    options = _options(values, limits)
    maximum = len(options) if max_count is None else min(len(options), integer(max_count, "maximum selections"))
    limited = maximum < len(options)
    scale, costs = _units(options)
    groups = defaultdict(list)
    mandatory = _EMPTY
    for i, item in enumerate(options):
        if item.required:
            mandatory = mandatory.plus(_State(item.saved_bytes, costs[i], 1, 1 << i))
        else:
            groups[item.saved_bytes].append(i)
    check(mandatory.count <= maximum, "required projections exceed count limit", ResourceLimit)
    current = [mandatory]
    work = 0
    peak = 1
    width = (len(options) + 7) // 8
    check(width <= limits.mask_bytes, "search mask budget too small", ResourceLimit)
    for saving in sorted(groups, reverse=True):
        group = groups[saving]
        # Only a prefix of the cheapest options can be feasible. Omit it
        # entirely when mandatory projections have used the available slots.
        bound = min(len(group), maximum - mandatory.count)
        if not bound:
            continue
        check(len(current) + bound + 1 <= limits.mask_bytes // width,
              "group mask budget exceeded", ResourceLimit)
        check(bound + 1 <= limits.states, "group state budget exceeded", ResourceLimit)
        increments = tuple(_group_choices(group, bound, options, costs))
        combined = {}
        for original in current:
            last = min(bound, maximum - original.count)
            work += last + 1
            check(work <= limits.transitions, "search transition budget exceeded", ResourceLimit)
            for i in range(last + 1):
                point = original.plus(increments[i])
                key = (point.saved, point.count) if limited else point.saved
                other = combined.get(key)
                if other is None:
                    check(len(combined) < limits.states, "search state budget exceeded", ResourceLimit)
                    check(len(combined) + len(current) + len(increments) < limits.mask_bytes // width,
                          "search mask budget exceeded", ResourceLimit)
                elif (other.cost, other.count, other.mask) <= (point.cost, point.count, point.mask):
                    continue
                combined[key] = point
        peak = max(peak, len(combined), len(increments))
        current = _reduce(combined.values(), limited=limited, maximum=maximum)
        del combined, increments
    # Count ceases to be a resource after the last group. Collapse any
    # equal savings using the cheapest feasible count before final pruning.
    winners = {}
    for point in current:
        incumbent = winners.get(point.saved)
        if incumbent is None or (point.cost, point.count, point.mask) < (
                incumbent.cost, incumbent.count, incumbent.mask):
            winners[point.saved] = point
    points = _reduce(winners.values(), limited=False, maximum=maximum)
    return Frontier(options, maximum, work, peak, scale, tuple(reversed(points)))
