# Fused B2 experts in the local decoder

[Decoder setup](b2_serving.md) and [local CLI](b2_serving_cli.md)
cover the checkpoint formats and engine options. For a sparse checkpoint
you can replace the NumPy routed expert stage with a single native
operation per token tile. The C++ host library and the RV64 SimX path
share the [gated expert implementation](b2_kernels.md). Both paths use
FP32 arrays and include grouped selection, capacity, dispatch, three
projections per selected expert and the weighted sum.

## Build and exercise

Start in a configured RV64 tile build with the matching kernel and
runtime libraries. Set `SRC` to the source root. The combined image
and shared library must be a trusted, matching pair. All paths below
are local.

```sh
make -j1 -C tests/libs/aigpu_experts experts-host all
dir="$PWD/tests/libs/aigpu_experts"
export AIGPU_MOE_LIBRARY="$dir/libaigpu_flash_native.so"
export AIGPU_MOE_MODULE="$dir/kernel.vxbin"
export PYTHONPATH="$SRC/python:$SRC/compiler:$SRC"
export LD_LIBRARY_PATH="$PWD/sw/runtime"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python3 -B -W error "$SRC/tests/python/aigpu_serve/test_expert_plan.py"
python3 -B -W error "$SRC/tests/python/aigpu_serve/moe_reference.py"
export VORTEX_DRIVER=simx VORTEX_CP_POLL_TIMEOUT_S=180
VORTEX_DRAM_MODEL=bank python3 -B -u "$SRC/tests/python/aigpu_serve/moe_device.py" \
    "$AIGPU_MOE_LIBRARY" "$AIGPU_MOE_MODULE"
```

The first two scripts cover shape limits, cumulative packed sizes,
failure isolation, eviction, 216 independent routing comparisons,
thread ownership, text service and CLI execution. The device test
submits a masked, capacity-limited operation and runs small local
Qwen2 MoE, DeepSeek V2 and DeepSeek V3 checkpoints. Each model uses
one sparse layer, five positions and two chunks. The two DeepSeek
fixtures store compressed KV vectors. `VORTEX_DRAM_MODEL=bank` selects
the bank simulator for this test. No board or silicon claim follows.

The [optional Transformers comparison](b2_serving.md#independent-checks)
checks the native host library against five locally initialized sparse
decoders, then checks four of them with compressed KV.

```sh
python3 -B "$SRC/tests/python/aigpu_serve/hf_reference.py" --host-experts "$AIGPU_MOE_LIBRARY"
python3 -B "$SRC/tests/python/aigpu_serve/hf_reference.py" --host-experts "$AIGPU_MOE_LIBRARY" --latent-cache
```

## Select the backend

Set `MODEL` to a small sparse checkpoint. The standard engine remains
available without native artifacts. Requesting a native path makes an
unavailable symbol, mismatched image or device failure an error.

```sh
python3 -m aigpu_serve generate "$MODEL" --ids 1,4,6,7 --max-tokens 3 \
    --host-experts "$AIGPU_MOE_LIBRARY" --expert-workers 3 --expert-chunk 4

python3 -m aigpu_serve generate "$MODEL" --ids 1,4,6,7 --max-tokens 3 \
    --native-library "$AIGPU_MOE_LIBRARY" --native-module "$AIGPU_MOE_MODULE" \
    --native-experts --expert-chunk 4 --expert-alignment 2
```

With `--host-experts`, attention uses the NumPy decoder and the
expert kernel runs in C++ on the host. With `--native-experts` the
kernel borrows the decoder's native attention session, limiting both
to the owning thread. For DeepSeek, add `--latent-cache` for native
compressed attention. The host always computes the router projection
and any shared expert branch, including the separate sigmoid gate for
Qwen2 MoE. It passes that contribution as the residual in the fused
operation. Embeddings, remaining projections, normalization, sampling
and scheduling still run on the host. The [parallel decoder](b2_parallel.md)
owns its expert exchange and cannot use this execution mode.

Generation with raw IDs includes an `experts` record in the final JSON
object. `native.calls` counts completed invocations across all sparse
layers. `native.requests` counts selected token-expert pairs. `padding`
counts unused aligned rows. `elapsed_ns` measures time spent inside
the native operation, excluding loading, host projection and Python
validation. A failure aborts the enclosing decoder transaction. Totals
still include kernel work already completed.

## Placement and memory limits

- `--expert-chunk` limits input tokens per call. The score table,
  batch bound and host projection limit may reduce it further.
- `--expert-alignment` sets the dispatch row multiple for each expert.
  Empty experts do not occupy dispatch rows.
- `--expert-cache` bounds an LRU of completed FP32 layer stacks.
  Set it to zero to release each stack after the layer returns. This
  cache is separate from `--weight-cache` for decoded checkpoint tiles.
- `--expert-staging` limits the modelled host array footprint per
  invocation. The device mode inherits `--host-staging` as its ceiling.
  The calculation includes all parameter and call arrays, unpublished
  output, routing storage and either the host workspace or a conversion
  arena for the device. The native planning call returns the device
  footprint and the individual scratch extents. These are tensor
  budgets, excluding allocator overhead, interpreter, driver, decoder
  activations and model data outside the operation.
- `--device-staging` limits device arena, routing, workspace and any
  mask storage per invocation. The library uploads the entire routed
  stack, including inactive experts. Weights do not persist on device.
- `plan` computes the model-derived array shapes and cache capacity
  without loading a library. It reports `workspace_validated: false`.
  Opening the decoder checks the actual native workspace for the
  largest configured tile before issuing the first call.

The loader reads projection rows from the existing weight source.
A short read, incompatible tile or missing bias prevents publishing a
partial stack. For local models declaring `mlp_bias: true`, gate, up
and down biases are required on every feed-forward projection,
including shared and routed experts. An ordinary sparse model can
leave the field absent. The host and device decoder always use
lossless routing with capacity disabled. Scaling and group correction
come from the checkpoint.

## Direct NumPy API

```python
import os
import numpy as np
from aigpu_serve.moe import Gate, NativeExperts, Network, Operation

gate = Gate(experts=4, top=2, capacity=1, priority="choice", normalize="accepted")
op = Operation(Network(gate, inputs=3, intermediate=5, outputs=3), tokens=3)
rng = np.random.default_rng(9)
data = {k: rng.normal(size=shape).astype("f") for k, shape in op.inputs().items()}

with NativeExperts(library=os.environ["AIGPU_MOE_LIBRARY"]) as engine:
    sizes = engine.requirements(op)
    answer = engine.execute(op, **data)
    assert answer.load.requests == 6
    assert answer.load.dropped >= 2
    assert answer.y.shape == (3, 3)
```

The same code accepts `NativeExperts(session=attention)` inside a
live `NativeAttention` or `NativeLatentAttention` context. Closing the
expert object leaves its borrowed session open. Inputs must be finite
FP32, except the optional binary `uint8` mask. Contiguous arrays can
be borrowed for the synchronous call. Strided arrays are staged after
checking sizes. Do not modify borrowed arrays during execution.

The optional corrected-pair ranking uses sigmoid scores plus the
correction vector for selection. Original gate scores determine
mixing weights. Ties prefer lower IDs. `indices` keeps the selected
expert even when capacity rejects the assignment. Disabled tokens
use `UINT32_MAX` for every choice. Rejected and disabled entries both
have zero mixing weight. Valid underflowed coefficients can also be
zero, so inspect `counts` and `load` to measure accepted work.
