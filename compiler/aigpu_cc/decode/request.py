# SPDX-License-Identifier: Apache-2.0
"""Schedule named proposals against exact sequence histories, independently of physical row order."""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import kv, routing
from ..ir import InvalidIR, Tensor
from ..ir.types import check_name, integer
from ..kv.state import identity
from .plan import Plan
from .state import Conflict, Lane, _bank, _key, padded


@dataclass(frozen=True, slots=True)
class Request:
    """A scored prefix for one sequence. Supply no tokens to preserve a paused request."""

    key: str
    adapter: str
    tokens: Tensor | None = field(repr=False)
    action: str = "continue"
    parent: str | None = None
    position: int | None = None
    accept: int | None = None

    def __post_init__(self):
        _key(self.key)
        check_name(self.adapter, "adapter name")
        if type(self.action) is not str or self.action not in ("start", "continue", "fork", "reset"):
            raise InvalidIR("choose start, continue, fork or reset")
        if self.action == "fork":
            if check_name(self.parent, "source sequence") == self.key:
                raise InvalidIR("a fork requires a different sequence key")
        elif self.parent is not None:
            raise InvalidIR("only forks can specify a parent")
        if self.position is not None:
            integer(self.position, "proposed position", 0, kv.MAX_POSITION)
        x = self.tokens
        if x is not None and (type(x) is not Tensor or x.type.rank != 2 or not x.type.dtype.floating):
            raise InvalidIR("supply a floating [tokens, features] tensor or None")
        n = self.active if self.accept is None else integer(self.accept, "accepted prefix", 0, self.active)
        object.__setattr__(self, "accept", n)

    @property
    def active(self):
        return 0 if self.tokens is None else self.tokens.type.shape[0]

    def describe(self):
        return {
            "key": self.key, "adapter": self.adapter, "action": self.action, "parent": self.parent,
            "position": self.position, "active": self.active, "accept": self.accept,
            "tokens_sha256": None if self.tokens is None else self.tokens.digest(),
        }


@dataclass(frozen=True, slots=True)
class Turn:
    """Bind a resident revision and a complete list of next owners, plus explicit retirements."""

    model: routing.Model = field(repr=False)
    requests: tuple[Request, ...]
    retire: tuple[str, ...] = ()
    digest: str = field(init=False)

    def __post_init__(self):
        if type(self.model) is not routing.Model:
            raise InvalidIR("expected an immutable resident model")
        args = self.model.plan.original.inputs
        if len(args) != 1 or args[0].type.rank != 3:
            raise InvalidIR("decoder projection requires one rank-three input")
        batch, chunk, width = args[0].type.shape
        if (type(self.requests) not in (tuple, list) or not 1 <= len(self.requests) <= batch
                or not all(type(r) is Request for r in self.requests)):
            raise InvalidIR(f"place between one and {batch} named requests")
        if type(self.retire) not in (tuple, list) or len(self.retire) > batch:
            raise InvalidIR("retire sequences by name")
        for name in self.retire:
            check_name(name, "retired sequence")
        keys = tuple(r.key for r in self.requests)+tuple(self.retire)
        if len(set(keys)) != len(keys):
            raise Conflict("a sequence key can appear only once per turn")
        for r in self.requests:
            _bank(self.model, r.adapter)
            if r.tokens is None:
                continue
            spec = r.tokens.type
            if (r.active > chunk or spec.shape[1] != width or spec.dtype != args[0].type.dtype
                    or spec.layout.value != "row"):
                raise InvalidIR(f"{r.key}: expected row-major hidden states matching this model")
        object.__setattr__(self, "requests", tuple(self.requests))
        object.__setattr__(self, "retire", tuple(sorted(self.retire)))
        object.__setattr__(self, "digest", identity(self.describe()))

    def describe(self):
        return {
            "model_sha256": self.model.digest, "retired": self.retire,
            "requests": [item.describe() for item in self.requests],
        }


def _source(request, model, old, indices):
    key = request.key
    action = request.action
    if action in ("continue", "reset"):
        if key not in indices:
            raise Conflict(f"{key}: no sequence to {action}")
    elif key in indices:
        raise Conflict(f"{key}: existing sequence requires continue or reset")
    if action in ("start", "reset"):
        start = request.position or 0
        return None, start, start
    parent = request.parent if action == "fork" else key
    if parent not in indices:
        raise Conflict(f"{key}: missing parent {parent!r}")
    row = indices[parent]
    owner = old[row]
    owner.require(model, request.adapter)
    if request.position is not None and request.position != owner.position:
        raise Conflict(f"{key}: next token is {owner.position}, got {request.position}")
    return row, owner.origin, owner.position


def _visible(history, prior, queries):
    warm = min(queries, max(0, history-prior))
    growing = warm*(2*prior+warm+1)//2
    return growing+(queries-warm)*(history+1)


@dataclass(frozen=True, slots=True)
class Placement:
    """Bounded metadata needed to gather the predecessor and validate the returned counters."""

    parents: tuple[int | None, ...]
    starts: tuple[int, ...]
    lanes: tuple[Lane, ...]
    loads: tuple[int, ...]
    accepted: tuple[int, ...]
    evictions: int
    visible: int

    @property
    def labels(self):
        return padded([l.adapter for l in self.lanes], len(self.parents), routing.BASE)

    def describe(self):
        return {
            "parent_rows": self.parents, "start_positions": self.starts,
            "owners": [lane.describe() for lane in self.lanes], "evictions": self.evictions,
            "active": self.loads, "accepted": self.accepted, "visible_scores": self.visible,
            "adapters": self.labels,
        }


def place(plan: Plan, old: tuple[Lane, ...], turn: Turn) -> Placement:
    """Check every row before accessing its payload. All parents refer to the same old snapshot."""
    if type(turn) is not Turn:
        raise InvalidIR("supply a decoder turn")
    plan.check_model(turn.model)
    spec = plan.spec
    indices = {lane.key: i for i, lane in enumerate(old)}
    retire = set(turn.retire)
    if not retire <= indices.keys():
        raise Conflict("cannot retire an inactive sequence")
    missing = indices.keys()-retire-{r.key for r in turn.requests}
    if missing:
        raise Conflict(f"explicitly retire or carry paused sequences {sorted(missing)}")
    parents = []
    starts = []
    lanes = []
    evicted = visible = 0
    for request in turn.requests:
        row, origin, start = _source(request, turn.model, old, indices)
        if start+request.active > kv.MAX_POSITION:
            raise InvalidIR(f"{request.key}: absolute token limit exceeded")
        end = start+request.accept
        prior = min(spec.capacity, start-origin)
        visible += _visible(spec.history, prior, request.active)*spec.heads
        evicted += max(0, prior+request.accept-spec.capacity)
        parents.append(row)
        starts.append(start)
        lanes.append(Lane(request.key, request.adapter, _bank(turn.model, request.adapter), origin, end))
    return Placement(
        padded(parents, spec.batch, None), padded(starts, spec.batch), tuple(lanes),
        padded([r.active for r in turn.requests], spec.batch),
        padded([r.accept for r in turn.requests], spec.batch), evicted, visible,
    )
