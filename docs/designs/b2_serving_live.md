# Serving multiple adapters in one decoder batch

Use an `AdapterBank` for independent [LoRA adapters](b2_serving_adapters.md)
that share a local base model and tokenizer. The [continuous batch engine](b2_serving.md#continuous-batching-and-decoding)
can schedule the base model, a single adapter and a mixture together.
This path supports `Decoder` with a host or native attention backend.
It rejects parallel and packed expert decoder subclasses. Standard
routed experts execute on the host. For model IDs and live reload in
the CLI and HTTP service see the [local manifest](b2_serving_manifest.md).

## Submit and replace

Start with a loaded `Decoder` named `model` and two adapters `a` and `b`
loaded against `model.config`. Choose enough pages for the longest
concurrently admitted prompts and generations.

```python
from aigpu_serve import Filters, Request, Sampling
from aigpu_serve.adapters import AdapterBank, Reference, Selection

sampling = Sampling(max_tokens=4, filters=Filters(temperature=0))
prompt = (1, 5, 3, 7, 2)
with AdapterBank(model.config, slots=4) as bank:
    first = bank.publish("news", a)
    bank.publish("short", b)
    mix = Selection((first.reference(coefficient=.75), Reference("short", -.25)))
    with model.engine(pages=32, prefix_pages=8, adapters=bank, audit=True) as engine:
        engine.submit_many([
            Request("base", prompt, sampling),
            Request("old", prompt, sampling, adapter="news"),
            Request("mix", prompt, sampling, adapter=mix),
        ])
        current = bank.publish("news", b, expected=first.version)
        engine.submit(Request("new", prompt, sampling, adapter="news"))
        assert engine.adapter_revisions("old") == (first,)
        assert engine.adapter_revisions("new") == (current,)
        for event in engine.stream():
            if event.error:
                raise event.error
            print(event.name, event.tokens)
        assert bank.snapshot().retired == 0
        print(engine.snapshot()["adapters"])
```

## Version and memory ownership

- Publish the first version with `expected=0`. A replacement or removal
  needs the current version. A mismatch raises `Conflict`. Use
  `bank.commit([Publication(...), ...])` for atomic changes spanning
  several names. The catalog validates the resulting resident set before
  publishing any version. Version numbers increase across removal and
  reinstallation. Failed transactions consume no versions.
- A plain name resolves at **engine submission**. All jobs in a submission
  resolve together. The dispatcher can buffer a group before submitting
  it on the model thread. For a specific version, pass an explicit
  `Selection` built from `Revision.reference()`, or resolve the selection
  before dispatch with `bank.resolve(selection)`. A concurrent replacement
  then causes a conflict instead of silently selecting different weights.
- Pinned versions remain valid through queuing, chunked prefill, generation,
  speculative rollback and cancellation. Closing the bank stops new adapted
  requests. Existing work drains. The engine releases each pin on exit,
  including errors and timeouts. The app owns both the decoder and bank.
  An engine does not close them. Use one owner thread per engine. The bank
  can be shared between owner threads.
- Capacity counts visible and retired versions, including each alias.
  Reserve a spare slot and enough bytes for the old and new versions to
  overlap during an active replacement. The byte limit accounts for
  immutable factors. External references, base weights, temporary arrays,
  Python bookkeeping and the KV arena are separate. `max_bindings` caps
  outstanding adapted requests across the bank.
- The cache namespace depends on the caller's namespace, the ordered names,
  versions and coefficients, plus factor identity. Reinstalling identical
  weights or changing the blend also starts a fresh domain. Base prompts
  have a separate domain even if the caller supplies an internal-looking
  name. Old prefix pages age out within the existing eviction bound.
  Treat this as a consistency mechanism. Application authorization and
  tenant assignment belong outside the engine.

## Execution

Every packed linear layer runs its base projection over the batch once.
A per-row map selects the additional rank projections. The operator
computes `X Aᵀ` and adds scaled products with `Bᵀ` to the matching row
ranges. Row and column tiling keeps the FP32 rank panel and product
within `AdapterLimits.workspace`. For embeddings, the panel comes from
gathering rows of `B`. Expert dispatch and logit selection permute the
same row map, including repetitions and speculative lookahead positions.

For compressed latent attention, the KV expansion matrix also enters
the attention kernel. If any sequence changes that matrix, the backend
receives one request at a time with its own updated projection. The
latent cache still contains only the normalized low-dimensional vector
and rotary component. Other layers keep the packed backend call.
The snapshot's `work` counters include product attempts before a batch
rollback. `forwards` and `rows` count completed model calls and the
adapted rows in them. `workspace_peak` covers FP32 adapter panels and
products in the row projections. Backend workspaces have their own
independent limits.

## Check the implementation

In a configured build, use the [decoder import path](b2_serving.md).
The host checks compare mixed batches to independent decoders with
explicitly updated weights. They also force atomic publication races,
queue timeouts, replacement, cancellation and a nonfinite output.

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_adapter*.py'
```

For native attention, use the [RV64 latent build](b2_latent.md) and the
matching runtime library directory. The comparison uses local Llama
and DeepSeek V2 fixtures. Base, single and mixed predictions must be
distinct. All three must agree with the reference on the selected
tokens and log probabilities. Repeating the mixed request must hit
four cached prompt tokens.

```sh
LD_LIBRARY_PATH="$PWD/sw/runtime:${LD_LIBRARY_PATH:-}" VORTEX_DRIVER=simx \
  VORTEX_CP_POLL_TIMEOUT_S=60 python3 -B "$SRC/tests/python/aigpu_serve/adapter_simx.py" \
  "$MLA/libaigpu_flash_native.so" "$MLA/kernel.vxbin"
```

Only the attention operations execute on simulated RV64. The host
performs the low-rank updates, weights, scheduling and sampling.
