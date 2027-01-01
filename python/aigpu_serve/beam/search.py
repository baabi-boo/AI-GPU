# SPDX-License-Identifier: Apache-2.0
"""Single-owner beam decoding against the serving stack's paged Predictor."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
import time

from ..batch import Batch, Work
from ..cache import Cache
from ..engine import DeadlineExceeded
from ..errors import Closed, Conflict, check, number, state
from ..sampling import Sampler
from .frontier import Frontier, Path, extend, shared_prefix
from .policy import BeamOptions, BeamResult, BeamUsage, Progress, reserve


class BeamSearch:
    """One request, a shared prompt and a disposable paged search arena.

    Use as a context manager and call step() or finish() from one owner
    thread. A model or deadline error releases the whole arena. A partial
    round is never retried on potentially divergent backend state.
    """

    def __init__(self, model, request, options=BeamOptions(), *, adapters=None, clock=time.monotonic):
        check(callable(clock), "expected a search clock")
        self._clock = clock
        self._last = None
        self._started = self._time()
        self.request = request
        self.options = options
        self.model = model
        self.reservation = reserve(model, request, options)
        check(request.adapter is None or adapters is not None, "beam adapter requires a bank")
        self._resources = ExitStack()
        self._closed = self._busy = False
        self._prefilled = False
        self._complete = None
        self._published = ()
        self._finalized = []
        self._calls = self._tokens = self._rows = self._round = 0
        self._candidates = self._dead = self._completions = 0
        self._peak_width = 1
        self._session = None
        self.revisions = ()
        try:
            namespace = request.namespace
            if adapters is not None:
                from ..adapters.session import Session
                self._session = Session(model, adapters)
                self._session.acquire((request,))
                self._resources.callback(self._session.release, request.name)
                namespace = self._session.namespace(request.name)
                self.revisions = self._session.revisions(request.name)
            self._check_deadline()
            sampler = Sampler(request.prompt, model.vocab, request.sampling, graph=request.grammar,
                              limit=model.context + 1)
            self._paths = [Path("root", sampler)]
            self.cache = self._resources.enter_context(Cache(
                model.geometry, self.reservation.pages, vocab=model.vocab, context=model.context,
                max_sequences=2 * options.width, byte_limit=options.kv_bytes))
            self.cache.create("root", namespace=namespace)
        except BaseException:
            self._resources.close()
            raise

    def __copy__(self):
        raise TypeError("a live beam search owns its arena")

    def __deepcopy__(self, memo):
        return self.__copy__()

    def _time(self):
        now = number(self._clock(), "search clock")
        state(self._last is None or self._last <= now, "nonmonotonic beam search clock")
        self._last = now
        return now

    def _check_deadline(self):
        deadline = self.request.timeout
        if deadline is not None and self._time() - self._started >= deadline:
            raise DeadlineExceeded("beam search deadline exceeded")

    @property
    def closed(self):
        return self._closed

    @property
    def done(self):
        return self._complete is not None

    @property
    def prefix(self):
        """The visible tokens committed to the best answer so far."""
        return self._published

    @property
    def result(self):
        state(self.done, "beam search has no result")
        return self._complete

    @property
    def active(self):
        return len(self._paths)

    def usage(self):
        stats = self.cache.stats()
        return BeamUsage(len(self.request.prompt), self._tokens, self._rows, self._calls, self._round,
                         self._candidates, self._dead, self._completions, stats.forks,
                         stats.page_pool.copied_pages, stats.page_pool.high_water, self._peak_width)

    def audit(self):
        self.cache.audit()
        state({path.name for path in self._paths} == set(self.cache.names),
              "beam page-table ownership mismatch")
        for path in self._paths:
            path.sampler.audit()
            state(not path.sampler.done, "completed path is still active")
            state(path.sampler.generated == len(path.parents) == self._round, "beam depth mismatch")
            if self._prefilled:
                expected = (*self.request.prompt, *path.sampler.ids[:-1])
                state(self.cache.ids(path.name) == expected, "beam prefix does not match cache")
                visible = path.sampler.visible
                state(visible[:len(self._published)] == self._published, "beam prefix mismatch")
            else:
                state(not self.cache.length(path.name), "beam already has a prompt")
        if self.done:
            state(self._published == self.result.best.tokens, "published beam differs from result")
        else:
            for item in self._finalized:
                state(item.tokens[:len(self._published)] == self._published, "finalized beam prefix mismatch")

    @contextmanager
    def _exclusive(self):
        check(not self.closed, "beam search closed", Closed)
        check(not self._busy, "beam search already advancing", Conflict)
        self._busy = True
        try:
            yield
        except BaseException:
            self._release()
            raise
        finally:
            self._busy = False

    def _forward(self, work, frontier):
        self._check_deadline()
        with self.cache.begin({item.name: item.ids for item in work}) as transaction:
            batch = Batch(transaction, work)
            if self._session is None:
                logits = self.model.forward(batch)
            else:
                logits = self._session.forward(batch, shared=self.request.name)
            batch.split(logits, self.model.vocab)
            self._check_deadline()
            for row in logits:
                i = frontier.seen
                frontier.observe(self._paths[i], i, row)
        self._calls += 1
        self._tokens += batch.count
        self._rows += batch.rows

    def _expand(self):
        frontier = Frontier(self.options)
        if not self._prefilled:
            chunk = self.reservation.prefill_chunk
            prompt = self.request.prompt
            for start in range(0, len(prompt), chunk):
                end = start + chunk
                work = Work("root", prompt[start:end], prefill=True, predict=end >= len(prompt))
                self._forward((work,), frontier)
            self._prefilled = True
        else:
            size = self.reservation.decode_batch
            for first in range(0, self.active, size):
                work = tuple(Work(path.name, (path.sampler.choices[-1].token,), prefill=False, predict=True)
                             for path in self._paths[first:first + size])
                self._forward(work, frontier)
        self._candidates += len(frontier.edges)
        self._dead += frontier.dead
        return frontier

    def _advance(self):
        frontier = self._expand()
        continuing, finished, new = frontier.select(self._paths, self._finalized)
        self._completions += new
        self._round += 1
        self._finalized = finished
        names = []
        for i, edge in enumerate(continuing):
            name = f"beam.{self._round}.{i}"
            self.cache.fork(self._paths[edge.parent].name, name)
            names.append(name)
        for old in self._paths:
            self.cache.release(old.name)
        self._paths = extend(self._paths, continuing, names)
        self._peak_width = max(self._peak_width, self.active)
        self._check_deadline()
        if self.options.can_stop(finished, self._paths):
            items = tuple(finished[:self.options.results])
            state(items, "beam search produced no final candidates")
            self._complete = BeamResult(self.request.name, items, self.usage(),
                                        self.reservation, bool(self.active))
            suffix = items[0].tokens[len(self._published):]
            self._release()
        else:
            suffix = shared_prefix(self._paths, finished, len(self._published))
        self._published += suffix
        if self.options.audit:
            self.audit()
        return Progress(self._round, self.active, len(finished), suffix, self._complete)

    def step(self):
        """Perform one expansion and return only the newly stable output IDs."""
        with self._exclusive():
            return self._advance()

    def finish(self):
        while not self.done:
            self.step()
        return self.result

    def _release(self):
        if not self._closed:
            self._closed = True
            self._paths.clear()
            self._resources.close()

    def close(self):
        check(not self._busy, "cannot close while a round is running", Conflict)
        self._release()

    def __enter__(self):
        check(not self.closed, "beam search closed", Closed)
        return self

    def __exit__(self, *exc):
        self.close()


def beam_search(model, request, options=BeamOptions(), *, adapters=None):
    """Return the highest-ranked completions and measured cache usage."""
    with BeamSearch(model, request, options, adapters=adapters) as search:
        return search.finish()
