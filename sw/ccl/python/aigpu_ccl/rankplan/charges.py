# SPDX-License-Identifier: Apache-2.0
"""Owner-side scan, sparse routing and merged read forecasts."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction

from ..embedding.transport import Traffic
from ..retrieval.exchange import PAIR


def difference(values, start, stop):
    return values[stop] - values[start]


@dataclass(frozen=True, slots=True)
class Range:
    """An inclusive integer envelope."""

    minimum: int
    maximum: int

    def __post_init__(self):
        if self.minimum < 0 or self.maximum < self.minimum:
            raise ValueError("invalid resource envelope")

    def contains(self, value):
        return self.minimum <= value <= self.maximum


@dataclass(frozen=True, slots=True)
class Route:
    """Guaranteed distinct row requests from one source to one owner.

    Positive requests are a subset of the lookup that also serves
    the mined negatives. Context requests have no unknown suffix.
    """

    source: int
    owner: int
    context: int
    positive: int
    validation: int
    bytes: int


@dataclass(frozen=True, slots=True)
class Owner:
    """Predicted work on a process acting as a table owner."""

    rank: int
    start: int
    stop: int
    capacity: int
    rate: int
    retained: int
    training_products: int
    validation_products: int
    training_pairs: int
    validation_pairs: int
    context_items: int
    positive_items: int
    context_requests: int
    context_fetches: int
    positive_fetches: int
    negative_items: Range
    occurrences: Range
    requests: Range
    fetches: Range
    validation_items: int
    validation_requests: int
    validation_fetches: int
    training_slots: int
    validation_slots: int
    request_bytes: Range
    read_bytes: Range
    reply_bytes: int
    work: Range

    @property
    def rows(self):
        return self.stop - self.start

    @property
    def ticks(self):
        return Fraction(self.work.maximum, self.rate)


@dataclass(frozen=True, slots=True)
class Placement:
    """Owner and route facts. Rows retained count overlap with the supplied phase."""

    owners: tuple[Owner, ...]
    routes: tuple[Route, ...]

    @property
    def fits(self):
        return all(item.rows <= item.capacity for item in self.owners)

    @property
    def peak(self):
        return max(owner.ticks for owner in self.owners)

    @property
    def retained(self):
        return sum(item.retained for item in self.owners)

    @property
    def locality(self):
        return sum(route.bytes for route in self.routes if route.source == route.owner)

    @property
    def remote(self):
        return sum(route.bytes for route in self.routes if route.source != route.owner)

    @property
    def score(self):
        """The complete lexicographic objective. Smaller is better."""
        return self.peak, self.remote, -self.retained

    def as_dict(self):
        return {
            **asdict(self),
            "fits": self.fits,
            "peak": {"numerator": self.peak.numerator, "denominator": self.peak.denominator},
            "retained": self.retained,
            "local_bytes": self.locality,
            "remote_bytes": self.remote,
        }


def packet_bytes(width):
    """One source request plus its reply, with and without a training pullback."""
    packet = Traffic(1, 1, width)
    forward = packet.queries_received + packet.replies_sent
    return forward + packet.gradients_received, forward


def charge(weights, products, visits, incoming, reads, replies):
    return (weights.coordinate * products + weights.occurrence * visits
            + weights.request_byte * incoming + weights.fetch_byte * reads
            + weights.reply_byte * replies)


class Model:
    """Compute a monotone effort function on half-open intervals of the catalog."""

    def __init__(self, profile, weights):
        self.profile = profile
        self.weights = weights
        self.training_packet, forward = packet_bytes(profile.width)
        self.validation_packet = forward * profile.repetitions
        self.products = (profile.training + profile.validation * profile.repetitions) * profile.width
        self.total = profile.training
        self.held = profile.validation * profile.repetitions
        self._visits = profile.totals
        self._unique = profile.owner
        self._requests = profile.requests

    def _packets(self, active):
        p = self.profile
        return self.total * min(active, p.negatives) + self.held * min(active, p.top)

    def _occurrences(self, start, stop, extra):
        seen = self._visits
        return (difference(seen.context, start, stop)
                + difference(seen.positive, start, stop) + extra)

    def _fetches(self, start, stop, active, extra):
        # A lookup cannot fetch more unique rows per step than
        # there are active rows in this interval. A positive and
        # a context use two different tapes even for the same row.
        possible = active * self.profile.phase.updates
        direct = difference(self._unique.positive, start, stop)
        return difference(self._unique.context, start, stop) + min(possible, direct + extra)

    def _queries(self, start, stop, active, extra):
        possible = active * self.profile.phase.updates * self.profile.workers
        direct = difference(self._requests.positive, start, stop)
        return difference(self._requests.context, start, stop) + min(possible, direct + extra)

    def _request_bytes(self, training, validation):
        return training * self.training_packet + validation * self.validation_packet

    def _read_bytes(self, training, validation):
        p = self.profile
        return (training + validation * p.repetitions) * p.bytes_per_row

    def work(self, start, stop):
        """Upper cost. Every summand is monotone under interval inclusion."""
        p = self.profile
        cells = p.edges[stop] - p.edges[start]
        active = p.inside(start, stop)
        _, extra = p.bounds(start, stop)
        visits = self._occurrences(start, stop, extra)
        visits += p.repetitions * difference(self._visits.validation, start, stop)
        incoming = self._request_bytes(self._queries(start, stop, active, extra),
                                       difference(self._requests.validation, start, stop))
        reads = self._read_bytes(self._fetches(start, stop, active, extra),
                                 difference(self._unique.validation, start, stop))
        replies = self._packets(active) * PAIR.itemsize
        return charge(self.weights, cells * self.products, visits, incoming, reads, replies)

    def route(self, source, owner, start, stop):
        values = self.profile.origins[source]
        context = difference(values.context, start, stop)
        positive = difference(values.positive, start, stop)
        validation = difference(values.validation, start, stop)
        amount = self._request_bytes(context + positive, validation)
        return Route(source, owner, context, positive, validation, amount)

    def locality(self, source, stop):
        """Guaranteed local bytes if this source owned the entire prefix."""
        origin = self.profile.origins[source]
        return self._request_bytes(origin.context[stop] + origin.positive[stop],
                                   origin.validation[stop])

    def _summarize(self, rank, start, stop, worker):
        p = self.profile
        first, end = p.edges[start], p.edges[stop]
        old = p.phase.owners[rank]
        retained = max(0, min(old.stop, end) - max(old.start, first))
        active = p.inside(start, stop)
        least, extra = p.bounds(start, stop)

        def requests(additional):
            return self._queries(start, stop, active, additional)

        def fetches(additional):
            return self._fetches(start, stop, active, additional)

        hits = Range(self._occurrences(start, stop, least), self._occurrences(start, stop, extra))
        # A mandatory negative may already occur in a different
        # example as a positive, adding no request or row read.
        distinct = Range(requests(0), requests(extra))
        merged = Range(fetches(0), fetches(extra))
        known = difference(self._visits.context, start, stop)
        positives = difference(self._visits.positive, start, stop)
        validation = difference(self._visits.validation, start, stop)
        received = difference(self._requests.validation, start, stop)
        fetched = difference(self._unique.validation, start, stop)
        total_pairs = active * p.training - difference(p.totals.excluded, start, stop)
        holdout_pairs = active * p.validation - difference(p.totals.hidden, start, stop)
        products = p.training * (end - first) * p.width
        checks = p.validation * (end - first) * p.width
        minimum = self._request_bytes(distinct.minimum, received)
        maximum = self._request_bytes(distinct.maximum, received)
        read_min = self._read_bytes(merged.minimum, fetched)
        read_max = self._read_bytes(merged.maximum, fetched)
        replies = self._packets(active) * PAIR.itemsize
        total = products + checks * p.repetitions
        low = charge(self.weights, total, hits.minimum + validation * p.repetitions, minimum, read_min, replies)
        high = charge(self.weights, total, hits.maximum + validation * p.repetitions, maximum, read_max, replies)
        if self.work(start, stop) != high:
            raise RuntimeError("reported work disagrees with the partition search")
        return Owner(rank, first, end, worker.rows, worker.rate, retained,
                     products, checks, total_pairs, holdout_pairs,
                     known, positives, difference(self._requests.context, start, stop),
                     difference(self._unique.context, start, stop),
                     difference(self._unique.positive, start, stop),
                     Range(least, extra), hits, distinct, merged,
                     validation, received, fetched, p.training * min(active, p.negatives),
                     p.validation * min(active, p.top), Range(minimum, maximum),
                     Range(read_min, read_max), replies, Range(low, high))

    def placement(self, workers, intervals):
        owners = []
        routes = []
        p = self.profile
        for rank, ((start, stop), worker) in enumerate(zip(intervals, workers, strict=True)):
            owner = self._summarize(rank, start, stop, worker)
            owners.append(owner)
            first = len(routes)
            for source in range(p.workers):
                routes.append(self.route(source, rank, start, stop))
            base = sum(route.bytes for route in routes[first:])
            if base != owner.request_bytes.minimum:
                raise RuntimeError("the minimum request traffic does not match the routing matrix")
        if (sum(owner.training_pairs for owner in owners) != p.eligible
                or sum(owner.validation_pairs for owner in owners) != p.holdout_eligible):
            raise RuntimeError("eligible pair counts do not cover the profile")
        return Placement(tuple(owners), tuple(routes))
