# SPDX-License-Identifier: Apache-2.0
"""Named proposal interchange. Request controls and hidden states are never inferred from each other."""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib

from .. import kv
from ..bundle import publish_new, read_file
from ..ir import InvalidIR
from ..ir.codec import decode_json, encode_json
from ..ir.types import MAX_ADDRESS, MAX_DIM, integer
from ..rv64 import repository
from ..training.data import signature
from .archive import collect, members, pin
from .prompt import Completion, Prompt, _counts
from .request import Request, Turn, place
from .schedule import Limits
from .state import Snapshot
from .verify import Policy


MANIFEST = "proposal.json"
FORMAT = "aigpu.decode.proposal.v1"
_REQUIRED = frozenset(("key", "adapter", "active"))
_ALLOWED = _REQUIRED | {"action", "parent", "position", "accept"}
_READ_BYTES = 256 << 20


@dataclass(frozen=True, slots=True)
class _Declaration:
    request: Request
    active: int
    accept: int

    @classmethod
    def parse(cls, value):
        if type(value) is not dict or not _REQUIRED <= set(value) <= _ALLOWED:
            raise InvalidIR("a request needs key, adapter, active and optional control fields")
        spec = dict(value)
        n = integer(spec.pop("active"), "proposed tokens", 0, MAX_DIM)
        accepted = integer(spec.pop("accept", n), "accepted prefix", 0, n)
        return cls(Request(**spec, tokens=None), n, accepted)


def _read(initial, model, spec, source, max_bytes, policy, limits, *, payloads=None):
    """Resolve the ownership edits, extents and transfer limits before opening any tensor."""
    if type(initial) is not Snapshot or type(policy) is not Policy or type(limits) is not Limits:
        raise InvalidIR("expected decoder snapshot, policy and schedule limits")
    integer(max_bytes, "hidden state byte limit", 1, MAX_ADDRESS)
    if type(spec) is not dict or set(spec) not in ({"requests"}, {"requests", "retire"}):
        raise InvalidIR("provide requests and optional retire list")
    plan = initial.plan
    plan.check_model(model)
    rows = spec["requests"]
    if type(rows) is not list or not 1 <= len(rows) <= plan.spec.batch:
        raise InvalidIR("provide one nonempty request list within the physical batch size")
    entries = tuple(_Declaration.parse(r) for r in rows)
    probe = Turn(model, [e.request for e in entries], spec.get("retire", ()))
    placement = place(plan, initial.lanes, probe)
    lengths = tuple((e.active, e.accept) for e in entries)
    _counts(plan, lengths, limits)
    ports = {}
    for i, view in enumerate(entries):
        if placement.starts[i]+view.active > kv.MAX_POSITION:
            raise InvalidIR("request crosses absolute position limit")
        if view.active:
            ports[view.request.key] = plan.token_type(view.active)
    if sum(t.nbytes for t in ports.values()) > max_bytes:
        raise InvalidIR("proposed hidden states exceed the read limit")
    if payloads is not None:
        if type(payloads) is not dict or set(payloads) != set(ports):
            raise InvalidIR("proposal pins differ from active request names")
        for key, digest in payloads.items():
            pin(digest, f"proposed hidden states of {key!r}")
    if bool(ports) != (source is not None):
        raise InvalidIR("supply a token checkpoint exactly when a request has active rows")
    tensors = {}
    if ports:
        from ..frontend import read_checkpoint
        tensors = read_checkpoint(signature(ports), source, max_bytes=max_bytes)
        if payloads is not None and {k: t.digest() for k, t in tensors.items()} != payloads:
            raise InvalidIR("proposal hidden states differ from the pinned checkpoint")
    requests = tuple(replace(e.request, tokens=tensors.get(e.request.key), accept=e.accept) for e in entries)
    return Prompt(initial, model, requests, probe.retire, policy, limits)


def read_prompt(initial, model, controls, tokens=None, *, max_bytes=_READ_BYTES,
                policy=Policy(), limits=Limits()):
    """Load a user-authored request document and optional exact safetensors checkpoint.

    The named payload of each active lane is [active, hidden_width].
    A paused request declares zero active rows and is absent from the checkpoint.
    """
    raw = read_file(controls, limit=repository.MAX_MANIFEST)
    spec = decode_json(raw, limit=repository.MAX_MANIFEST)
    return _read(initial, model, spec, tokens, max_bytes, policy, limits)


def _manifest(prompt):
    requests = []
    data = {}
    for req in prompt.requests:
        control = req.describe()
        digest = control.pop("tokens_sha256")
        requests.append(control)
        if digest is not None:
            data[req.key] = digest
    return encode_json({
        "format": FORMAT, "predecessor_sha256": prompt.before.digest,
        "model_sha256": prompt.model.digest, "plan_sha256": prompt.before.plan.digest,
        "controls": {"requests": requests, "retire": prompt.retire}, "token_sha256": data,
    })


def save_proposal(prompt, directory, *, max_shard_bytes=2 << 30):
    """Pin the request, accepted prefix and exact tensors to a resident image and predecessor.

    Policy and resource limits remain caller-controlled at load time. The
    digest of a native run additionally binds both of these settings.
    """
    if type(prompt) is not Prompt:
        raise InvalidIR("expected a checked prompt")
    integer(max_shard_bytes, "proposal shard size", 1, MAX_ADDRESS)
    raw = _manifest(prompt)
    if len(raw) > repository.MAX_MANIFEST:
        raise InvalidIR("proposal manifest exceeds size limit")
    root = repository.create(directory)
    tensors = {r.key: r.tokens for r in prompt.requests if r.active}
    if tensors:
        from ..frontend import write_checkpoint
        write_checkpoint(root/"tokens", tensors, max_shard_bytes=max_shard_bytes)
    publish_new(root/MANIFEST, raw)
    return hashlib.sha256(raw).hexdigest()


def load_proposal(initial, model, directory, *, expected_sha256, max_bytes=_READ_BYTES,
                  policy=Policy(), limits=Limits()):
    """Validate pinned request semantics before reading proposed tokens by sequence name."""
    if type(initial) is not Snapshot:
        raise InvalidIR("expected the decoder snapshot that preceded this proposal")
    initial.plan.check_model(model)
    root, meta = collect(directory, MANIFEST, expected_sha256)
    if (meta.get("format") != FORMAT or meta.get("model_sha256") != model.digest
            or meta.get("plan_sha256") != initial.plan.digest
            or meta.get("predecessor_sha256") != initial.digest):
        raise InvalidIR("proposal belongs to a different predecessor or model")
    payloads = meta.get("token_sha256")
    if type(payloads) is not dict:
        raise InvalidIR("proposal requires token pins")
    members(root, (MANIFEST, "tokens") if payloads else (MANIFEST,))
    source = root/"tokens" if payloads else None
    prompt = _read(initial, model, meta.get("controls"), source, max_bytes, policy, limits,
                   payloads=payloads)
    if hashlib.sha256(_manifest(prompt)).hexdigest() != expected_sha256:
        raise InvalidIR("proposal differs from canonical restoration")
    return prompt


def write_contexts(completion, directory, *, accepted_only=False, max_shard_bytes=2 << 30):
    """Publish verified named output tensors in [heads, tokens, values] order."""
    from ..frontend import write_checkpoint
    if type(completion) is not Completion or type(accepted_only) is not bool:
        raise InvalidIR("expected a prompt completion and a boolean prefix selector")
    output = completion.accepted() if accepted_only else completion.contexts
    if not output:
        raise InvalidIR("selected contexts contain no scored tokens")
    return write_checkpoint(directory, output, max_shard_bytes=max_shard_bytes, metadata={
        "completion_sha256": completion.digest, "predecessor_sha256": completion.prompt.before.digest,
        "successor_sha256": completion.after.digest, "selection": "accepted" if accepted_only else "all",
    })
