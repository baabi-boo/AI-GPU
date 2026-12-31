# B2 serving

The [Wave 30 plan](../project/b2-commercial-master-plan.md) calls for a
serving stack. This page describes the implemented interfaces and their
test boundaries. The NumPy implementation executes on the host. Its
numbers do not establish accelerator throughput, board measurements or
end-to-end qualification.

For adapted checkpoints, see [PEFT loading and composition](b2_serving_adapters.md)
and [live multi-adapter batches](b2_serving_live.md).
Use [paged beam search](b2_serving_beam.md) to rank several
continuations and stream the part of the answer they agree on.

## Paged grouped-query attention

Run from a configured build with `SRC` set to the source checkout.

```sh
export PYTHONPATH="$SRC/python:$SRC/compiler:$SRC"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_*.py'
```

The following example publishes a two-token prefix across requests. A
cache has one scheduler owner. One batch holds a reservation while the
model visits its layers. The context manager commits on success and rolls
back if a layer is missing or the body raises an exception.

```python
import numpy as np
from aigpu_serve import Cache, Geometry, attend_batch

geo = Geometry(layers=1, heads=2, key_width=8, value_width=4, page_size=2)
with Cache(geo, pages=8, vocab=64, context=16, prefix_pages=4) as cache:
    cache.create("q1", namespace="weights-A")
    with cache.begin({"q1": [17, 19, 31]}) as batch:
        q = np.ones((3, 4, 8), np.float32)
        k = np.zeros((3, 2, 8), np.float32)
        v = np.arange(24, dtype=np.float32).reshape(3, 2, 4)
        batch.write_batch(0, k, v)
        out, costs = attend_batch(q, batch, 0)
        assert out.shape == (3, 4, 4)
        assert out[2, 0, 0] == 8
    cache.release("q1", publish=True)
    ready = cache.create("q2", [17, 19, 33], namespace="weights-A")
    assert ready == 2
    cache.audit()
```

### Storage and ownership

`Geometry` specifies separate key and value widths and is constant across
layers. `Capacity.plan` accounts for the arena bytes and an explicit guard.
Model weights, Python objects, accelerator workspace, snapshots and
trigonometric tables require separate budgets. A slot stores one key and
one value vector per KV head per layer. Formats are FP32, FP16, BF16
(round to nearest even), or symmetric INT8 with separate FP32 scales
per vector. Zero vectors use a scale of one. Reading a tile widens only
that tile. Writes reject nonfinite values and overflow.

Page handles contain a slot and generation. The pool counts references
from live sequences, prefix entries and outstanding reservations.
`Cache.audit` reconciles all owners with that ledger, the free list and
the radix tree. The cache permits one append transaction at a time.
Readers of a committed sequence see its old length until commit. A
reservation can read a layer only after supplying it for the complete
suffix of that sequence. Batch packing follows the input mapping order.
Growth into a shared partial page first copies the visible portion.
The full batch must fit including any such copies. A failed reservation
can evict reusable prefixes, but leaves live sequences intact.

`fork` shares all covered pages. `truncate` releases whole discarded pages
and shortens the logical tail. `spill` makes a detached host checkpoint,
zeroes unused slots and releases the sequence. `restore` validates geometry,
namespace if supplied, shapes, types and scales before publishing the new
page table. A checkpoint is trusted local model state. Do not accept
checkpoints from clients. `View.tiles` yields borrowed arrays that must be
consumed before the next mutation. `materialize` and `gather` return
detached arrays with a caller-configurable byte limit.
See [moving KV state between local decoders](b2_serving_kv.md) for
page-by-page transfer, atomic restore and model identity requirements.
For scheduler integration, use [separate prefill and decode workers](b2_serving_prefill.md).

The prefix radix tree uses full pages of token IDs as edges. Lookups
normally leave the last prompt token for logits. The caller must
separate different model revisions, adapters, positional bases and
security domains by namespace. A shared name asserts identical KV values
for the same input prefix. Reuse is invalid for noncausal history or
request-dependent masks. Least recently used leaves lose their index
references first. Evicting the last prefix reference to an active page
does not release its live sequence reference.

### Computation and validation

Query heads form contiguous groups per KV head. `attend` tiles queries
and streams intersecting pages while maintaining per-row maxima, mass and
weighted sums in FP64. It supports causal or bidirectional windows,
retained initial positions, ALiBi, soft caps, boolean and additive masks
and independently merged key partitions. Fully masked rows have a zero
output and negative-infinite log partition. The score limit bounds the
number of elements in a score tile. It does not bound all NumPy
temporaries or an optional user-supplied dense mask.

`Rotary` stores a bounded set of FP32 sin/cos chunks. It supports split
and interleaved pairs, partial rotary dimensions, linear interpolation,
Llama 3 scaling, YaRN and fixed-target dynamic NTK scaling. The dynamic
basis uses the configured maximum context for every page. Reinitializing
that basis requires invalidating earlier entries.

Tests compare paged attention to a scalar loop oracle, including
non-contiguous physical pages, differential masks, mixed head widths and
empty rows. Other checks exercise 600 randomized ownership operations,
prefix reuse across namespaces, failure rollback, stale views, overflow,
checkpoint restore and frequency transforms against complex arithmetic.

## Continuous batching and decoding

`Engine` runs a single scheduler owner, a private KV arena and a causal
`Predictor`. Call `submit` between iterations for continuous service.
`step` returns a tuple of events. A prompt chunk with no sampled output
can yield an empty tuple even when work remains. `stream` drains the
queue. `generate` requires an idle engine and assembles results in caller
order. Cancellation and close return terminal events that the caller
should forward to the same collector as regular results.

The model supplies `vocab`, `geometry`, `context` and `forward(batch)`.
The model must be deterministic in evaluation mode, respect causal
prefixes, and keep all per-sequence KV state in the transaction. Packed
`batch.token_ids` and `batch.positions` include prefill and decode work,
including draft tokens. For each layer, call `batch.kv.write_batch` in the
same order and read only through materialized views. Project only
`batch.select(hidden)` into a floating-point array with shape
`(batch.rows, vocab)`. There may be zero prediction rows during prefill.
A model must return without committing or rolling back the transaction.

The following small host predictor exercises packing and streaming. Its
deterministic successor rule is an interface example, not a trained model.

```python
import numpy as np
from aigpu_serve import Engine, Filters, Geometry, Limits, Request, Sampling

class Successor:
    context = 24
    vocab = 8
    geometry = Geometry(1, 1, 1, 1, page_size=2)

    def forward(self, batch):
        x = batch.token_ids[:, None, None].astype(np.float32)
        batch.kv.write_batch(0, x, x)
        ids = (batch.token_ids[batch.logit_ids] + 1) % self.vocab
        return np.eye(self.vocab, dtype=np.float32)[ids]

options = Sampling(max_tokens=6, filters=Filters(temperature=0), eos=(7,))
limits = Limits(token_budget=4, prefill_chunk=2, speculation=2)
with Engine(Successor(), pages=16, prefix_pages=4, limits=limits) as engine:
    first, second = engine.generate([
        Request("one", (0, 1, 2), options),
        Request("two", (0, 1, 4), options),
    ])
    assert first.require_success().tokens == (3, 4, 5, 6)
    assert second.require_success().tokens == (5, 6)
    engine.audit()
```

### Admission, limits and failure handling

A request reserves private page capacity for the prompt and up to
`max_tokens - 1` further input positions. The last selected token never
needs another model call. Reuse cannot lead to overcommit. An older
large request can block smaller ones after a bounded number of bypasses.
Active jobs age on every missed round. Decode priority and request
priority provide a bounded initial preference. Each selected job gets a
token before any job gets a larger chunk. The row budget includes possible
bonus logits and uses eight bytes per score. Temporary arrays, model
workspace, sampling state, checkpoint pages and stored request objects
use additional host memory. The engine separately caps queued and active
prompt tokens.

The engine restores sampler and KV ownership after a failed forward or
logit transformation. It retries smaller groups for input-dependent
numerical, validation and resource errors, so an invalid row need not
fail its neighbors. A backend exception terminates the affected batch.
The model must support rollback and repeated evaluation with the same
committed prefixes. Deadlines are checked at scheduler boundaries. They
cannot interrupt a synchronous forward. The application owns any model
resource lifetime outside the engine.

### Probability and streaming contract

Each sequence owns its PCG64 stream. Per-token bias precedes repetition
penalty over prompt and generation history. Presence and frequency
penalties apply to generated tokens. Allowed IDs, forbidden suffixes,
no-repeat n-grams, minimum length and an optional finite token graph
constrain the remaining distribution. An empty intersection is an error.
The [guide compiler](b2_serving_guided.md) can derive that graph from
a text language and reserve enough tokens for a complete suffix.
Positive-temperature sampling applies top-k, relative and absolute
probability cutoffs, top-p, then typical mass. Ties favor lower token IDs.
Temperature zero selects the mode and reports scores under the untempered
constrained distribution. Caller-supplied seeds are reproducible within
the tested host environment.

Token stop sequences are matched only after `min_tokens`. A streaming
event withholds undecided suffixes until they are known to be printable
or form a stop. Stop matches and EOS count as generated tokens, and do
not appear in the published choices. A length finish flushes undecided
suffixes. `Collector` checks event order and published token counts.
`snapshot(trace=True)` returns counters, latency histogram upper bounds
and a bounded scheduling history without prompts, tokens or request IDs.
Time to first token measures selection, which may precede publication.

### Speculation

`Limits.speculation` defaults to zero. A positive maximum enables
prompt lookup or a supplied draft provider such as `ModelDraft`.
The target scores the last uncached token and every draft token in one
pass. A sampled draft token is accepted with probability
`min(1, target_probability / draft_probability)`. On rejection the
replacement is sampled from the normalized positive part of target minus
draft probabilities. Deterministic proposals use point masses. Greedy
verification compares the target mode. A fully accepted sequence receives
a bonus prediction unless it has terminated. Rejected KV slots are
truncated before the next round. The draft provider must report the
actual distribution used for each proposal. External draft model
inference is the caller's responsibility.

Tests cover 40-request interleaving against independent serial runs,
rejection with rollback, bounded queue bypass, timeout and cancellation,
ordered streaming, analytic reconstruction of the target distribution and
3,500 randomized rejection samples. These are host reference tests.

## Local model execution

`Decoder.open` accepts a local directory with `config.json` and either
`model.safetensors` or `model.safetensors.index.json` plus its shards.
It uses the SDK reader for file identity, range and header checks.
No remote code or credentials are needed. Model execution requires NumPy.
The following self-contained experiment writes a temporary SDK checkpoint,
generates tokens and scores multiple continuations against one cached prefix.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from aigpu_sdk.safetensors_io import make_deterministic_micro_llama_safetensors
from aigpu_serve import Decoder, Filters, ModelOptions, Request, Sampling, rank

with TemporaryDirectory() as tmp:
    path = Path(tmp) / "model.safetensors"
    make_deterministic_micro_llama_safetensors(path, n_kv_heads=1)
    with Decoder.open(path, micro_context=32, options=ModelOptions(page_size=4)) as model:
        prompt = [1, 3, 4, 6, 12, 10]
        options = Sampling(max_tokens=5, filters=Filters(temperature=0))
        with model.engine(pages=10, prefix_pages=4) as engine:
            first, = engine.generate([Request("first", prompt, options)])
            second, = engine.generate([Request("second", prompt, options)])
            assert first.require_success().tokens == second.require_success().tokens
            assert second.usage.cached_tokens == 4
        ranking = rank(model, prompt, [[2, 5], [2, 7], [4, 2, 7]], length_penalty=1)
        assert len(ranking.items) == 3
```

### Supported model layouts

| Configuration | Implemented evaluation path |
|---|---|
| `llama` | Llama-style dense SiLU, grouped heads, optional tied output, linear biases, partial and Llama 3 rotary scaling |
| `qwen2` | Qwen2 and Qwen2.5 dense gated layers, Q/K/V biases, per-layer full or sliding attention |
| `qwen2_moe` | Periodic sparse layers, selected and shared experts, shared sigmoid gate |
| `deepseek` | Standard grouped attention, periodic sparse layers and routed plus shared experts |
| `deepseek_v2` | Direct or low-rank queries, latent KV expansion, shared rotary keys, greedy or group-limited expert routing |
| `deepseek_v3` | Low-rank attention and grouped sigmoid routing with expert-selection correction, top-two group scores, optional normalization and scaling |

The implementation covers the tensor layouts above, without promising
every checkpoint extension. The latent path expands keys and values before
paging. Its cache budget uses the expanded geometry. Attention, normalization
and projections use floating-point host operations. No training loss, draft
model, tokenizer or accelerator is inferred from an architecture name.

The model inventory checks every required storage shape and dtype, including
the distinction between shared and gated experts. It accepts FP16, BF16
and FP32 weights. A block-scaled FP8 checkpoint additionally requires
`quant_method=fp8`, `weight_block_size`, E4M3FN matrices and matching
`weight_scale_inv` tensors. This path expands tiles to FP32 and does
not simulate activation quantization. Scale values and payload finiteness
are checked on use. Call `decoder.weights.audit(scan=True)` for a full scan.
When tied output weights are serialized twice, the copies must be identical.
The [packed checkpoint reader](b2_serving_lowbit.md) also accepts GPTQ
projections with 2, 3, 4 or 8 bits, including permuted group assignments,
and [four-bit AWQ GEMM](b2_serving_lowbit.md#awq-gemm-storage) projections.
It expands the requested rows on the host.

`Storage.chunk_bytes` bounds each decoded weight read. `cache_bytes` bounds
the retained row tiles. `output_bytes` limits individual output buffers,
including dense scoring. These limits do not include the process runtime,
temporary NumPy arrays, in-memory caller parameters or KV allocation.
Use `model.chunks` for bounded logits when scoring longer prompts.
`score_tokens` uses overlapping contexts, counting each target once and
resetting positions for each window. `perplexity` micro-averages across
independent documents. `rank` forks one common prompt, scores the first
suffix token from the last prompt row, then evaluates only the remaining
conditional probabilities. Set `length_penalty=1` for mean log probability.

### Independent checks

The ordinary tests compare dense SiLU/GQA logits to a separate complex
rotary and triangular-mask NumPy oracle. An optional comparison uses CPU
PyTorch 2.9.1 and Transformers 4.57.6 with eager attention. It locally
initializes and shards nine small two-layer models. No external model is
downloaded. Run with these optional packages available in the test environment.

```sh
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  python3 "$SRC/tests/python/aigpu_serve/hf_reference.py"
```

This compares full logits with chunk sizes 11, 4 and 1 and five greedy
tokens for each checkpoint. It repeats generation with prefix hits and
a second, reversed prompt in the first batch. The CPU reference covers
two Llama configurations, two Qwen2 configurations, Qwen2-MoE, two
DeepSeek-V2 and two DeepSeek-V3 configurations. The FP8 path is checked
separately with explicit block-scale fixtures.

## RV64 attention inside the decoder

With an RV64 `aigpu-b2-tile` build, the following command runs the same
locally generated model on both backends. Use a fresh process with no
other SimX context. Build the kernel, driver and native library from
the same source and profile.

```sh
make -j1 -C hw
make -j1 -C sw/kernel
make -j1 -C sw/runtime stub simx
make -j1 -C tests/libs/aigpu_paged native
PAGED=$PWD/tests/libs/aigpu_paged
LD_LIBRARY_PATH="$PWD/sw/runtime:${LD_LIBRARY_PATH:-}" VORTEX_DRIVER=simx \
  VORTEX_CP_POLL_TIMEOUT_S=60 \
  python3 "$SRC/tests/python/aigpu_serve/native_simx.py" \
  "$PAGED/libaigpu_flash_native.so" "$PAGED/kernel.vxbin"
```

Pass a `NativeAttention` context from `aigpu_serve.native_attention`
as the `attention` argument to `Decoder.open`. Use only trusted local
artifacts. On Linux the binding promotes libstdc++ into the global
dynamic load scope before binding the Vortex library. This avoids
Ramulator failing to parse the HBM channel width after a local NumPy
import. Validating a file path does not authenticate a native module.
Construction, execution and explicit close belong to one thread.

For each layer, a packed sequence contributes one causal query suffix.
The staging pass preserves physical page order within a compact buffer
and rewrites logical page indices. A sliding window can leave the first
page partially visible. All hidden bytes are zeroed. Separate per-head
key and value widths allow expanded latent attention. The device
evaluates the attention operation on FP32 inputs, including any
split-key reduction. Cache storage, dequantization, rotary embedding,
projections, expert routing, sampling and token scheduling remain on
the host. There is no implicit backend fallback.

`NativeCost.transfer_bytes` counts query, key, value, mapping and output
payloads. `host_bytes` bounds these buffers and the packed output per
sequence. `device_bytes` limits the C library's per-launch allocation
plan. They exclude interpreter overhead, transient cache conversion,
the loaded module, command queues and persistent reports. Inspect
`backend.calls`, `transferred` and `peak_device` after successful work.
Unsupported masks and budgets fail before any device launch in the layer.
If a later launch fails, the KV transaction rolls back but earlier
device work has already executed.
