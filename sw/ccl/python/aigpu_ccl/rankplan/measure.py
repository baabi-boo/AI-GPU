# SPDX-License-Identifier: Apache-2.0
"""Match a workload forecast to a measured rankbench execution."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction

from .. import rankbench
from .._util import instance
from ..rankbench.input import encode
from .charges import charge, packet_bytes


@dataclass(frozen=True, slots=True)
class Demand:
    """Actual owner charges computed from the same counters as the decision."""

    rank: int
    rate: int
    negative_items: int
    requests: int
    fetches: int
    request_bytes: int
    read_bytes: int
    work: int
    slack: int

    @property
    def ticks(self):
        return Fraction(self.work, self.rate)


@dataclass(frozen=True, slots=True)
class Measurement:
    """Owner costs and the measured native run duration for one process group."""

    ordinal: int
    owners: tuple[Demand, ...]
    calls: int
    wire_bytes: int
    elapsed_ns: int

    @property
    def peak(self):
        return max(item.ticks for item in self.owners)

    def as_dict(self):
        data = asdict(self)
        data["peak"] = {"numerator": self.peak.numerator, "denominator": self.peak.denominator}
        return data


def _require(condition, key):
    if not condition:
        raise ValueError(f"experiment differs from placement forecast in {key}")


def _match(row, **fields):
    for name, value in fields.items():
        actual = row[name]
        _require(type(actual) is int and actual == value, name)


def _count(row, name):
    value = row[name]
    _require(type(value) is int and value >= 0, name)
    return value


def _training(group, row, source, owner, routes, row_bytes):
    active = row["activity"]
    context_sent = sum(route.context for route in routes)
    context_received = owner.context_requests
    total_sent = sum(item.training_slots for item in group.owners)
    targets = sum(item.positive_items for item in group.owners)
    _match(active, targets=source.targets, context_items=source.context_items,
           negatives=source.negatives, learning_products=owner.training_products,
           candidates_sent=owner.training_slots,
           candidates_received=source.targets * (total_sent // targets if targets else 0),
           context_issued=context_sent, context_requests=context_received,
           context_occurrences=owner.context_items, context_fetches=owner.context_fetches)
    positive = sum(route.positive for route in routes)
    candidate = _count(active, "candidate_issued")
    _require(positive <= candidate <= positive + source.negatives, "candidate source deduplication")
    hits = _count(active, "owner_occurrences")
    fetches = _count(active, "owner_fetches")
    requests = context_received + _count(active, "candidate_requests")
    _require(owner.occurrences.contains(hits), "training owner occurrences")
    _require(owner.fetches.contains(fetches), "training owner reads")
    _require(owner.requests.contains(requests), "training owner requests")
    _match(active, logical_reads=fetches * row_bytes)
    return hits, requests, fetches


def _validation(group, row, source, owner, routes, repetitions):
    sent = sum(route.validation for route in routes)
    positions = sum(item.validation_slots for item in group.owners)
    count = sum(value["before"]["stop"] - value["before"]["start"] for value in row["workers"])
    _require(count > 0, "holdout size")
    observed = row["workers"][owner.rank]
    for key in ("before", "after") if repetitions == 2 else ("before",):
        local = observed[key]
        _match(local, products=owner.validation_products, impressions=source.impressions,
               context_items=source.holdout_items, context_issued=sent,
               context_requests=owner.validation_requests, context_fetches=owner.validation_fetches,
               context_occurrences=owner.validation_items, candidates_sent=owner.validation_slots,
               candidates_received=source.holdout * (positions // count))


def _actual(group, record, source, owner, decision, weights):
    rank = owner.rank
    worker = record["workers"][rank]
    _match(worker, rank=rank)
    routes = group.routes[rank::len(group.owners)]
    hits, requests, fetches = _training(group, worker, source, owner, routes, decision.row_bytes)
    n = decision.evaluations
    _validation(group, record, source, owner, routes, n)
    extra = hits - owner.context_items - owner.positive_items
    _require(owner.negative_items.contains(extra), "selected negative count")
    train, validate = packet_bytes(decision.width)
    incoming = requests * train + owner.validation_requests * n * validate
    reads = (fetches + owner.validation_fetches * n) * decision.row_bytes
    products = owner.training_products + n * owner.validation_products
    visits = hits + n * owner.validation_items
    total = charge(weights, products, visits, incoming, reads, owner.reply_bytes)
    _require(owner.request_bytes.contains(incoming), "logical lookup traffic")
    _require(owner.read_bytes.contains(reads), "table read bytes")
    _require(owner.work.contains(total), "weighted work")
    return Demand(rank, owner.rate, extra, requests, fetches, incoming, reads, total,
                  owner.work.maximum - total)


def _one(decision, row, placement, weights):
    sources = decision.sources
    _require(len(row["workers"]) == len(sources), "worker count")
    if decision.evaluations == 2:
        expected = {key: sum(getattr(s, key) for s in sources)
                    for key in ("targets", "context_items", "negatives", "repeated_targets", "unopposed")}
        _match(row["training"]["counts"], **expected)
    else:
        _require(row["training"] is None and "after" not in row, "read-only phase")
    repeats = sum(source.holdout_repeats for source in sources)
    for key in ("before", "after") if decision.evaluations == 2 else ("before",):
        repeat = row[key]["quality"]["groups"][2]
        _match(repeat, queries=repeats)
    owners = tuple(_actual(placement, row, source, owner, decision, weights)
                   for source, owner in zip(sources, placement.owners, strict=True))
    _require(sum(item.negative_items for item in owners) == sum(s.negatives for s in sources),
             "selected negatives across ranks")
    return Measurement(decision.ordinal, owners, row["calls"], row["wire_bytes"], row["elapsed_ns"])


def measure(advice, result, optimized):
    """Check a verified live experiment, including its recipe, placement and cursor."""
    if type(optimized) is not bool:
        raise TypeError("optimized must be bool")
    study = advice.proposed if optimized else advice.baseline
    plan = advice.prediction if optimized else advice.original
    report = instance(result, rankbench.Result, "rankbench result").as_dict()
    _require(encode(report["study"]) == encode(rankbench.record(study)), "experiment recipe")
    _require(encode(report["plan"]) == encode(plan.as_dict()), "corpus, ownership or updates")
    _require(len(report["phases"]) == len(advice.phases), "phase count")
    values = []
    for decision, row in zip(advice.phases, report["phases"], strict=True):
        placed = decision.after if optimized else decision.before
        values.append(_one(decision, row, placed, advice.policy.weights))
    return tuple(values)
