# SPDX-License-Identifier: Apache-2.0
"""Exhaustive small-catalog oracle independent of the profile, solver and route model."""

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations_with_replacement, permutations

import numpy as np


def _groups(length, size):
    result = []
    for index in range(size):
        result.extend([index] * (length // size + (index < length % size)))
    return result


def _queries(items, study):
    train, test = [], []
    for history in items:
        for ordinal in range(study.model.minimum, len(history)):
            target = history[ordinal]
            start = max(0, ordinal - study.objective.context.width)
            row = (target, history[start:ordinal])
            if ordinal < len(history) - study.model.holdout:
                train.append(row)
            else:
                test.append(row)
    return train, test


def _shuffled(train, options, epoch):
    if options.seed is None:
        return train
    seed = (options.seed % 2**32, options.seed >> 32, epoch % 2**32, epoch >> 32)
    scores = np.random.PCG64(np.random.SeedSequence(seed)).random_raw(len(train))
    return [row for _, _, row in sorted(zip(scores, range(len(train)), train, strict=True))]


class Reference:
    def __init__(self, items, study, updates, phase, workers, prices):
        self.spec = study
        self.prices = prices
        self.phase = study.phases[phase]
        self.workers = workers
        self.size = self.phase.workers
        self.rows = study.model.rows
        self.width = study.model.width
        self.scalar = {"float16": 2, "float32": 4}[study.model.dtype]
        self.domain = set(range(self.rows)) - {study.model.padding}
        self.reps = 1 + int(self.phase.updates != 0)
        self.requests = defaultdict(Counter)
        self.fetches = Counter()
        self.held = Counter()
        self.holdout = Counter()
        self.seen = Counter()
        self.observations = Counter()
        self.labels = Counter()
        self.valid = Counter()
        self.negatives = 0
        self.training = 0
        self.queries = [Counter() for _ in range(self.size)]
        self._unique_labels = Counter()
        self.use = study.objective.context.exclude_seen
        self.k = min(study.objective.negatives, len(self.domain) - 1)
        self.depth = study.cutoffs[-1]
        self.train_bytes = 8 + 20 * self.width
        self.eval_bytes = 8 + 4 * self.width
        train, test = _queries(items, study)
        batch = study.objective.batch_size
        steps = (len(train) + batch - 1) // batch
        for step in range(updates, updates + self.phase.updates):
            epoch, offset = divmod(step, steps)
            ordered = _shuffled(train, study.objective, epoch)
            self._batch(ordered[batch * offset:batch * (offset + 1)], False)
        self.validation = len(test)
        self._batch(test, True)
        self.targets = sum(self.valid.values())
        base = self.phase.table(study.model)
        self.prior = [set(range(*base.interval(rank))) for rank in range(self.size)]
        self.saved = {}

    def _batch(self, batch, held):
        context = [set() for _ in range(self.size)]
        targets = [set() for _ in range(self.size)]
        for rank, (item, history) in zip(_groups(len(batch), self.size), batch, strict=True):
            rows = self.queries[rank]
            context[rank].update(history)
            unseen = self.domain.difference(history) if self.use else self.domain.copy()
            if held:
                self.holdout.update(history)
                self.held.update(unseen)
                rows.update(holdout=1, holdout_items=len(history), holdout_repeats=int(item in history),
                            impressions=min(self.depth, len(unseen)))
            else:
                self.training += 1
                targets[rank].add(item)
                self.labels[item] += 1
                self.observations.update(history)
                unseen.discard(item)
                count = min(self.k, len(unseen))
                self.negatives += count
                self.valid.update(unseen)
                rows.update(targets=1, context_items=len(history), repeated_targets=int(item in history),
                            unopposed=int(count == 0), negatives=count)
        if held:
            self.seen.update(set.union(*context))
        else:
            self.fetches.update(set.union(*context))
            self.fetches.update(set.union(*targets))
            self._unique_labels.update(set.union(*targets))
        for rank in range(self.size):
            self.requests["context" if not held else "validation", rank].update(context[rank])
            if not held:
                self.requests["positive", rank].update(targets[rank])

    @staticmethod
    def volume(rows, counter):
        return sum(counter[row] for row in rows)

    def route(self, rank, rows, kind):
        return self.volume(rows, self.requests[kind, rank])

    def _one(self, rank, low, high):
        rows = set(range(low, high))
        price = self.prices
        active = len(rows & self.domain)
        positions = self.volume(rows, self.valid)
        extra = min(self.negatives, positions)
        visits = self.volume(rows, self.observations) + self.volume(rows, self.labels) + extra
        checks = self.volume(rows, self.holdout)
        train = valid = local = 0
        for src in range(self.size):
            issued = self.route(src, rows, "context") + self.route(src, rows, "positive")
            held = self.route(src, rows, "validation")
            train += issued
            valid += held
            if src == rank:
                local = self.train_bytes * issued + self.reps * self.eval_bytes * held
        labels = sum(self.route(src, rows, "positive") for src in range(self.size))
        label_reads = self.volume(rows, self._unique_labels)
        missing_requests = min(extra, active * self.phase.updates * self.size - labels)
        missing_fetches = min(extra, active * self.phase.updates - label_reads)
        joined = self.volume(rows, self.fetches) + missing_fetches
        fetched = joined + self.reps * self.volume(rows, self.seen)
        dots = len(rows) * self.width * (self.training + self.validation * self.reps)
        wire = self.train_bytes * (train + missing_requests) + self.reps * self.eval_bytes * valid
        sent = self.training * min(active, self.k) + self.reps * self.validation * min(active, self.depth)
        work = (price.coordinate * dots + price.occurrence * (visits + self.reps * checks)
                + price.request_byte * wire + price.fetch_byte * self.scalar * self.width * fetched
                + price.reply_byte * 16 * sent)
        remote = self.train_bytes * train + self.eval_bytes * valid * self.reps - local
        return Fraction(work, self.workers[rank].rate), remote, -len(rows & self.prior[rank])

    def consider(self, rank, low, high):
        if (rank, low, high) not in self.saved:
            self.saved[rank, low, high] = self._one(rank, low, high)
        return self.saved[rank, low, high]

    def enumerate(self, reorder, grid):
        if self.phase.permutation is not None:
            order = sorted(range(self.size), key=self.phase.permutation.__getitem__)
        else:
            order = list(range(self.size))
        for ranks in permutations(order) if reorder else (order,):
            for cuts in combinations_with_replacement(grid, self.size - 1):
                bounds = (0, *cuts, self.rows)
                if any(bounds[i + 1] - bounds[i] > self.workers[rank].rows
                       for i, rank in enumerate(ranks)):
                    continue
                costs = [self.consider(rank, bounds[i], bounds[i + 1]) for i, rank in enumerate(ranks)]
                yield max(t for t, b, o in costs), sum(b for t, b, o in costs), sum(o for t, b, o in costs)
