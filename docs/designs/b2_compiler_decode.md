# Adapter switching with sequence-owned KV history

Use `aigpu_cc.decode` when a batch contains sequences with different
low-rank adapters. A single TensorIR graph takes hidden states, adapter
tables, selection indices, rotary coefficients, prefix lengths and
explicit KV buffers. Each lane selects the same adapter for all its
projection sites. The graph returns unrotated Q, K and V, attention
contexts and the next cache. The host can inspect the projections even
when a rejected prefix leaves no trace in the committed state.

The program composes [per-example adapter routing and streaming attention](b2_compiler.md#incremental-grouped-query-attention).
The host manages sequence keys and sends all inputs on every call.
This interface assumes one trusted caller and a fixed precompiled
batch. It provides no process isolation, authentication or persistent
device-side cache.

## Score proposals and reconcile a slot replacement

Set `PYTHONPATH="$SRC/compiler:$SRC/python"` and run the following in
an empty directory. The first request scores six rows for `left` and
one for `right`. It publishes only the first two rows for `left`.
The replacement then resets `left` and continues `right` on the base
model. A change in physical row order has no effect on the identities.

```python
from pathlib import Path
import numpy as np
from aigpu_cc import Tensor, adapters, decode, kv, routing

spec = kv.Spec(batch=2, heads=4, kv_heads=2, width=2, values=2,
               chunk=2, capacity=3, rotary=kv.Rotary(2))
rng = np.random.default_rng(22)

def tensor(shape):
    return Tensor.from_array(rng.integers(-3, 4, size=shape)/8, dtype="fp32")

source = decode.linear(spec, tensor((16, 4)))
recipe = adapters.Recipe([adapters.Target("qkv_weight", 1)])
transform = adapters.Plan(source, recipe)

def factors():
    return transform.bind({k: tensor(t.shape) for k, t in transform.parameters.items()})

model = routing.Model.build({"news": factors()}, policy=routing.Policy("batch"))
program = decode.Plan(model.plan, kv.Plan(spec))
store = decode.Store(program, model)
start = store.prepare_prompt(store.read(), [
    decode.Request("left", "news", tensor((6, 4)), "start", accept=2),
    decode.Request("right", "base", tensor((1, 4)), "start", position=10),
])
scores = start.step.verify()
assert scores.trace("left", 0, 5).position == 5
assert scores.contexts["left"].type.shape == (4, 6, 2)
assert scores.accepted()["left"].type.shape == (4, 2, 2)
old = store.commit(start, scores)
assert old.state.cache.position == (2, 11)

pending = store.prepare_switch(old, {"news": factors()}, [
    decode.Request("right", "base", tensor((1, 4)), position=11),
    decode.Request("left", "news", tensor((1, 4)), "reset"),
])
assert pending.affected == ("left",)
assert store.read() is old
checked = pending.step.verify()
proof = decode.audit(checked)
assert proof.for_key("left")[0].predecessor is None
updated = store.commit(pending, checked)
assert updated.state.cache.position == (12, 1)
assert updated.needs_reset == ()

Path("layer.json").write_bytes(spec.dumps())
image = routing.Archive(model).write("deployment")
proposal = decode.save_proposal(start.step, "proposal")
Path("image.pin").write_text(image)
Path("proposal.pin").write_text(proposal)
```

The sequence key belongs to the application. Each saved owner also
records its slot label, exact bank identity, origin and absolute next
position. Base sequences depend on the frozen graph. A new payload
under the same label invalidates prior history for that slot. Two
labels remain distinct even if they currently hold equal tensors.

- `start` requires an unused key. `reset` requires a live one. Both
  begin with no tokens, at position zero or an explicit offset.
- `continue` inherits the key's exact prior binding. `fork` creates a
  new key inheriting the named parent's state. Parents always refer
  to the previous immutable snapshot, including when another request
  retires or resets the parent. On either operation, an optional
  position must match the predecessor.
- To pause a sequence, supply `None` for its tokens. Name every
  missing prior key in `retire`. `snapshot.retain` drops or reorders
  entries separately. `snapshot.rewind` refuses to recover evicted
  keys or invent an earlier origin.

A `Step` uses at most `chunk` rows per request. A `Schedule` can change
adapters, owners and acceptance decisions between such invocations.
A `Prompt` instead splits one longer proposal per request across a
fixed batch. When a rejected tail spans multiple chunks, later rejected
queries still need all earlier proposed keys. The compiler first
establishes the durable boundary and then advances a temporary copy to
score the remainder. `completion.after` is the durable snapshot.
`completion.results.final` is diagnostic and can include rejected rows.
Physical acceptance counts include temporary updates. The prompt
separately reports application-level commitment.

A `Store` publishes complete revisions under a lock. Preparation, native
execution and verification happen outside it. `prepare_switch` stages a
replacement plus its first reconciled prompt. `commit` publishes both
together only if the store still refers to the exact prior publication.
Retry a rejected `Stale` transaction from a new read. To publish a
replacement independently of requests, call `store.replace` and examine
`publication.needs_reset` before the next turn. Even a paused lane
requires explicit reconciliation of a stale binding.

## Inspect the file interface

Use the files written above.

```sh
run_routed_decoder() {
    action="$1"
    shift
    python3 -m aigpu_cc.decode "$action" deployment layer.json \
        --sha256 "$(cat image.pin)" "$@"
}
run_routed_decoder graph -o decode.json
run_routed_decoder plan --proposal proposal --proposal-sha256 "$(cat proposal.pin)"
run_routed_decoder check --proposal proposal --proposal-sha256 "$(cat proposal.pin)" \
    --audit --trace left 0 5 --contexts scored --cache-out durable > report.json
run_routed_decoder status --cache durable --cache-sha256 \
    "$(python3 -c 'import json; print(json.load(open("report.json"))["cache_sha256"])')"
```

Alternatively, author a JSON object with a `requests` array and optional
`retire` array. Each request requires `key`, `adapter` and integer `active`
and accepts optional `action`, `parent`, `position` and `accept`. Supply
`--requests controls.json --tokens rows` in place of the proposal pair.
The checkpoint must contain exactly one safetensor per active key with
shape `[active, hidden_width]` and the projection input dtype. Omit
`--tokens` if all requests are paused. `pack` binds these records to a
specific predecessor and model. `inputs` exports the full launch data
for a proposal requiring only one physical step.

The `--cache` and `--cache-sha256` pair selects a prior owner table and
compact cache checkpoint. The run report calls the digest needed for
reload `cache_sha256`. `after_sha256` identifies the in-memory snapshot.
Keep external pins with the application. Passing a digest obtained
from an untrusted source cannot establish provenance.

## Projection and verification limits

`decode.linear` accepts a packed output-major matrix or three matrices
named `query`, `key` and `value`, plus optional FP32 biases. A custom
projection takes one rank-three hidden input and must preserve each
batch and token position. The compiler rejects unproved independence,
including normalization over time. The default order is Q, K, V.
`Packing(grouped=True)` splits one concatenated record per KV head
with the corresponding query group. Select a nonstandard channel
order explicitly with `order` or `--order`.

Resource limits apply to graph work, per-slot reference work, transfer
volume, calls, lanes and visible attention scores. Host checks compare
the packed graph with per-slot projection and unpadded chronological
attention. Only the independent numerical context comparison has an
adjustable tolerance. Cache contents and projection bytes are exact.
`audit` separately executes each request without other clients' data
and checks its full context, projections and successor exactly.
Use `keys` to audit a subset of names or supply independent audit limits
through the Python API.

For RV64, compile the exported graph using a matching configured build
and the online Flash policy. A successful `run` needs both a native
module and a SimX session. `verify` checks the complete transcript against
the pinned prompt, prior state, module and numerical policy. All returned
tensors must agree byte for byte with scheduled replay. A native audit
uses host replay of that same schedule for isolated comparisons.
The native test below uses one FP16 module for prefix acceptance,
forking, replacement, long rejected tails and CLI replay.

```sh
cd "$APP_BUILD"
python3 -W error -m unittest discover -s "$SRC/tests/compiler" -p 'test_decode*.py'
python3 -u "$SRC/tests/compiler/test_decode_simx.py" --runtime "$SIM_BUILD"
```
