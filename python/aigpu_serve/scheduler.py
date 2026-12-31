# SPDX-License-Identifier: Apache-2.0
"""Continuous admission and fair chunk scheduling for a bounded KV arena."""

from __future__ import annotations

from dataclasses import dataclass

from .errors import Conflict, NotFound, ResourceLimit, check, identifier, integer, state


@dataclass(frozen=True, slots=True)
class Limits:
    max_sequences: int = 16
    max_batch: int = 8
    token_budget: int = 256
    prefill_chunk: int = 64
    max_waiting: int = 256
    max_bypass: int = 8
    age_interval: int = 8
    decode_bonus: int = 2
    speculation: int = 0
    logit_bytes: int = 1 << 27

    def __post_init__(self):
        for key, low, high in (
            ("max_sequences", 1, 1 << 20), ("max_batch", 1, 1 << 20),
            ("token_budget", 1, 1 << 20), ("prefill_chunk", 1, 1 << 20),
            ("max_waiting", 1, 1 << 20), ("max_bypass", 0, 1 << 16),
            ("age_interval", 1, 1 << 20), ("decode_bonus", 0, 128),
            ("speculation", 0, 1024), ("logit_bytes", 8, 1 << 42),
        ):
            object.__setattr__(self, key, integer(getattr(self, key), key, low, high))


@dataclass(slots=True)
class Ticket:
    name: str
    pages: int
    priority: int
    serial: int
    submitted: int
    last_service: int
    bypasses: int = 0
    admitted: int | None = None
    chunks: int = 0
    processed: int = 0


@dataclass(frozen=True, slots=True)
class Demand:
    """A positive prompt remainder, or a decode token with optional lookahead."""

    prefill: int = 0
    lookahead: int = 0

    def __post_init__(self):
        integer(self.prefill, "prompt remainder")
        integer(self.lookahead, "draft window", 0, 1024)
        check(not (self.prefill and self.lookahead), "lookahead during prefill")

    @property
    def decode(self):
        return self.prefill == 0


@dataclass(frozen=True, slots=True)
class Grant:
    name: str
    tokens: int
    decode: bool
    predict: bool

    @property
    def rows(self):
        return self.tokens if self.decode else int(self.predict)


@dataclass(frozen=True, slots=True)
class Plan:
    epoch: int
    chunks: tuple[Grant, ...]

    @property
    def tokens(self):
        return sum(chunk.tokens for chunk in self.chunks)

    @property
    def rows(self):
        return sum(chunk.rows for chunk in self.chunks)

    @property
    def prefill(self):
        return sum(chunk.tokens for chunk in self.chunks if not chunk.decode)

    @property
    def names(self):
        return tuple(chunk.name for chunk in self.chunks)


class Scheduler:
    """Admission reserves the worst-case private page count until completion.

    A future prefix eviction or a simultaneous miss cannot invalidate a
    budget promise. Page sharing reduces physical use, but does not cause
    overcommit. This also bounds how long a bypassed large job can wait.
    """

    def __init__(self, limits, pages, vocab):
        check(isinstance(limits, Limits), "expected scheduler limits")
        self.limits = limits
        self.capacity = integer(pages, "physical pages", 1)
        self.vocab = integer(vocab, "vocabulary", 1)
        self.max_rows = limits.logit_bytes // (8 * self.vocab)
        check(self.max_rows > 0, "logit budget cannot contain one row", ResourceLimit)
        self.active = {}
        self.waiting = {}
        self.epoch = 0
        self.reserved = 0
        self.accepted = 0
        self.completed = 0
        self._serial = 0
        self._barrier = None

    def __len__(self):
        return len(self.waiting) + len(self.active)

    @property
    def available(self):
        return self.capacity - self.reserved

    def submit(self, name, pages, *, priority=0):
        name = identifier(name, "request id")
        pages = integer(pages, "reservation", 1)
        priority = integer(priority, "priority", -16, 16)
        check(name not in self.active and name not in self.waiting,
              f"duplicate request {name}", Conflict)
        check(pages <= self.capacity, f"request needs {pages} physical pages", ResourceLimit)
        check(len(self.waiting) < self.limits.max_waiting, "admission queue full", ResourceLimit)
        ticket = Ticket(name, pages, priority, self._serial, self.epoch, self.epoch)
        self._serial += 1
        self.waiting[name] = ticket
        self.accepted += 1

    def _order(self, ticket):
        waited = self.epoch - ticket.submitted
        boost = waited // self.limits.age_interval
        return -(ticket.priority + boost), ticket.serial

    def admit(self):
        """Admit in priority/age order with a bounded number of size bypasses."""
        slots = self.limits.max_sequences - len(self.active)
        if slots == 0 or not self.waiting:
            return ()
        order = sorted(self.waiting.values(), key=self._order)
        if self._barrier is not None:
            first = self.waiting[self._barrier]
            order.remove(first)
            order.insert(0, first)
        skipped = []
        admitted = []
        for ticket in order:
            if len(admitted) >= slots:
                break
            if ticket.pages > self.available:
                if ticket.bypasses >= self.limits.max_bypass or ticket.name == self._barrier:
                    self._barrier = ticket.name
                    break
                skipped.append(ticket)
                continue
            if any(other.bypasses >= self.limits.max_bypass for other in skipped):
                self._barrier = next(other.name for other in skipped
                                     if other.bypasses >= self.limits.max_bypass)
                break
            for other in skipped:
                other.bypasses += 1
                if other.bypasses >= self.limits.max_bypass and self._barrier is None:
                    self._barrier = other.name
            self.reserved += ticket.pages
            ticket.admitted = self.epoch
            ticket.last_service = self.epoch
            self.active[ticket.name] = self.waiting.pop(ticket.name)
            admitted.append(ticket.name)
            if ticket.name == self._barrier:
                self._barrier = None
            if self._barrier is not None:
                break
        return tuple(admitted)

    def remove(self, name):
        if name in self.active:
            ticket = self.active.pop(name)
            self.reserved -= ticket.pages
        elif name in self.waiting:
            ticket = self.waiting.pop(name)
            if name == self._barrier:
                self._barrier = None
        else:
            raise NotFound(f"unknown scheduled request {name}")
        self.completed += 1
        return ticket

    def _rank(self, ticket, demand):
        idle = self.epoch - ticket.last_service
        decode = self.limits.decode_bonus if demand.decode else 0
        # An oldest-first term grows on every missed round. Priorities
        # cannot indefinitely starve a runnable active sequence.
        return -(idle + decode + ticket.priority), ticket.last_service, ticket.serial

    def plan(self, demands):
        check(isinstance(demands, dict) and set(demands) == set(self.active),
              "missing or unexpected active demand")
        check(all(isinstance(d, Demand) for d in demands.values()), "invalid sequence demand")
        order = sorted(self.active, key=lambda key: self._rank(self.active[key], demands[key]))
        available = self.limits.token_budget
        row_limit = self.max_rows
        chosen = []
        # Reserve one token per selected request before allocating larger
        # prompt chunks. A prompt chunk can stop short of its prediction.
        for name in order:
            if len(chosen) >= min(available, self.limits.max_batch):
                break
            demand = demands[name]
            needs_row = demand.decode or demand.prefill == 1
            if needs_row and not row_limit:
                continue
            row_limit -= int(needs_row)
            chosen.append(name)
        extra = available - len(chosen)
        result = []
        for name in chosen:
            demand = demands[name]
            if demand.decode:
                speculative = min(demand.lookahead, self.limits.speculation, row_limit, extra)
                amount = 1 + speculative
                row_limit -= speculative
                result.append(Grant(name, amount, True, True))
            else:
                amount = min(demand.prefill, self.limits.prefill_chunk, 1 + extra)
                if amount == demand.prefill and amount > 1:
                    if row_limit:
                        row_limit -= 1
                    else:
                        amount -= 1
                result.append(Grant(name, amount, False, amount == demand.prefill))
            extra -= amount - 1
        plan = Plan(self.epoch, tuple(result))
        state(plan.tokens <= self.limits.token_budget and plan.rows <= self.max_rows,
              "scheduler exceeded iteration budget")
        state(plan.chunks or not self.active, "no progress for active requests")
        return plan

    def advance(self, plan, processed=None):
        state(isinstance(plan, Plan) and plan.epoch == self.epoch, "stale scheduling plan")
        processed = {} if processed is None else processed
        state(processed.keys() <= set(plan.names), "unexpected processed sequence")
        counts = [(grant, integer(processed.get(grant.name, grant.tokens), "processed", 0, grant.tokens))
                  for grant in plan.chunks]
        for grant, amount in counts:
            ticket = self.active.get(grant.name)
            if ticket is not None and amount:
                ticket.chunks += 1
                ticket.processed += amount
                ticket.last_service = self.epoch + 1
        self.epoch += 1

    def audit(self):
        state(0 <= self.reserved <= self.capacity, "KV admission overcommit")
        state(self.reserved == sum(item.pages for item in self.active.values()), "reservations disagree")
        state(self.accepted - self.completed == len(self), "request ledger imbalance")
        state(not self.waiting.keys() & self.active.keys(), "request in two queues")
        state(len(self.active) <= self.limits.max_sequences, "too many active sequences")
        state(len(self.waiting) <= self.limits.max_waiting, "too many waiting sequences")
        state(self._barrier is None or self._barrier in self.waiting, "stale admission barrier")
