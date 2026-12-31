# Parallel decoder execution over B2 CCL

The [decoder](b2_serving.md) can run on a logical tensor, expert and
pipeline mesh. NumPy executes rank-local arithmetic. The C++ B2 CCL
library executes communication on host buffers, including reductions,
gathers, expert exchanges and stage transfers. A single scheduler
thread visits ranks and stages in dependency order. Weights come from a
shared parameter source. KV updates share the scheduler's transaction.
This exercises real collective operations with logical ranks. It does
not measure inter-device bandwidth, overlapping device kernels or
pipeline speedup.

## Run it

From a fresh configured RV64 tile build, use the matching CCL library
and the source paths below. These are host tests. Set `SRC` to the source
checkout and `MODEL` to a local sharded decoder.

```sh
make -j1 -C tests/ccl/capi check
export PYTHONPATH="$SRC/sw/ccl/python:$SRC/python:$SRC/compiler:$SRC"
export AIGPU_CCL_LIBRARY="$PWD/sw/ccl/capi/obj/release/libaigpu_ccl.so"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 -W error "$SRC/tests/python/aigpu_serve/ccl_reference.py"
python3 -m aigpu_serve generate "$MODEL" --ids 1,5,3 --max-tokens 4 \
    --tensor-parallel 2 --pipeline-parallel 2 --verify-ccl
```

Raw generation includes the operation counters and last pipeline
schedule. Use `--expert-parallel 2` with a model containing routed
experts. Add `--latent-cache` for compressed DeepSeek attention.
The same flags configure `plan`, `serve` and `batch` in the
[command-line interface](b2_serving_cli.md). Native attention can be
selected independently using a compatible library and image. Only the
attention operation moves to the requested SimX device in this mode.

```sh
python3 -m aigpu_serve plan "$MODEL" --context 2048 --kv-budget 4GiB \
    --tensor-parallel 2 --pipeline-parallel 2 --expert-parallel 2 \
    --rank-order 0,1,4,5,2,3,6,7 --microbatches 3
```

Planning works without loading CCL. Text service planning needs a
matching tokenizer. Execution requires the actual library. An explicit
`--ccl-library` path takes precedence over the environment variable.
Use a trusted shared object built from the same sources.

## Placement

`Mesh(tensor=T, expert=E, pipeline=P)` has `P * E * T` ranks. The last
coordinate varies fastest. A rank permutation maps these logical
indices to communicator members. Tensor groups share a stage and expert
owner. An expert group fixes stage and tensor lane. Pipeline transfers
use the ordered group of stage coordinators. Communicators are induced
subgraphs of a common topology. The default synthetic link costs are
inputs to the planner and do not represent measured hardware timing.

`Layout` maps each layer to one contiguous interval of the pipeline.
Binary search minimizes the maximum stage cost, requiring every stage
to receive at least one complete layer. Costs default to expanded
parameter bytes plus logical KV allocation. The Python interface accepts
a vector of measured costs or explicit stage lengths. The vocabulary
table belongs to the first stage. The head and final normalization
belong to the last. A tied embedding is charged once on a single stage
and again at the last stage if the two stages differ. On-disk bytes
remain shared.

The first expert owner executes attention and dense or shared feed-forward
layers. The model spreads routed experts evenly by count. With a
per-layer token histogram, it places high-demand experts first on the
least loaded eligible rank. Obtain one histogram using
`ParallelDecoder.expert_history()` and supply it as `history` to a new
parallel decoder. Existing workers never migrate live KV pages.

`Layout.slices(name)` returns nonempty fragments with a world rank,
source tensor and exact row or column range. `Layout.local(rank)`
enumerates that rank's independent fragments. The rank capacity test
charges FP32 weights, quantized or floating KV data and associated
scales. The stage coordinator owns the logical KV slice for its layers.
Compressed KV projection matrices stay with that coordinator. This is
a logical residence estimate. Actual host use includes the bounded
weight cache and work buffers, and the checkpoint reader can decode
a full row before slicing its columns.

## Execution

* Vocabulary lookup masks token IDs outside each shard and sums the
  resulting partial embedding matrices. The head computes local logits.
  A caller can gather all logits or use `topk` on normalized states to
  merge rank-local candidates with global ID tie breaking.
* Query, key and value transforms gather output-channel partitions.
  The paged kernel runs on the complete ragged attention input. Output
  projection reduces rank-local contractions, adding bias once.
* MLP ranks use the same intermediate-channel interval for gate,
  activation, up projection and the corresponding down-projection
  columns. They reduce output partials. Intermediate activations remain
  local to the logical rank.
* Routed layers scatter contiguous token spans to expert sources. The
  gate and routing metadata are computed centrally. B2 CCL sends active
  rows to expert owners, which run the selected MLPs in bounded chunks.
  A second all-to-all returns outputs for stable weighted combination.
  Gather restores original token order before the shared path and
  residual. Source ranks with no input rows still participate.
* Each microbatch contains complete sequence suffixes. Assignments
  balance token counts across contiguous sequence intervals. Very large
  batches above 4,096 sequences use equal sequence counts. Each tick
  advances ready parts through independent stages. A stage transfer sends
  the activation matrix to the next coordinator. A failed transfer
  prevents publication of every suffix in the enclosing KV transaction.
  Previously executed work remains in counters.

A layer observer sees one packed activation matrix per layer, in order,
even if several microbatches contributed. The observer scratch limit
covers retained partial matrices. Retaining a completed matrix in the
callback consumes memory outside that limit.

## Diagnostics

`ParallelDecoder.counters(trace=True)` includes a bounded trace of recent
collectives and aggregate statistics across the lifetime of the model.
A receipt includes the group order, operation, selected algorithm,
actual transfer and payload counts, plan workspace estimate, modeled
route bytes, synthetic estimated time and host elapsed time. The host
timer includes input packing and combination for the expert exchange.
`scheduled_utilization` is the ratio of occupied wavefront slots to all
logical stage slots. It is independent of measured host runtime.

Compiled plans for fixed-shape operations are retained in an LRU by
rank order and request descriptor. The expert route matrix changes with
the input and uses two temporary plans. `--verify-ccl` verifies reused
plan templates on compilation and checks identical replicas on gathers
and reductions. Native status, numeric overflow and capacity failures
propagate to the decoder. No failed collective is silently retried on a
different implementation.

## Reference checks

The default suite checks small placement optima against exhaustive
enumeration and reassembles every checkpoint fragment. The opt-in CCL
suite tests real native buffers, nontrivial world permutations,
empty shards, transfer failure and retry, prefills, repeated decoding,
expert dispatch, streamed HTTP and CLI output. The optional CPU
Transformers comparison requires the versions in the
[decoder reference instructions](b2_serving.md#independent-checks).

```sh
python3 -u "$SRC/tests/python/aigpu_serve/hf_reference.py" --parallel
python3 -u "$SRC/tests/python/aigpu_serve/hf_reference.py" --parallel --latent-cache
```

Both runs construct random local checkpoints. The dense model layouts
use six logical ranks. Routed ones use twelve. Each comparison checks
all logit rows for three chunk sizes and greedy token IDs, including
a repeated prefix and a concurrent request. Accuracy on a real corpus
and physical multi-GPU execution remain separate work.
