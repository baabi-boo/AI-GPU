# Compressed DeepSeek attention in the B2 decoder

The [serving decoder](b2_serving.md) supports two storage choices for
DeepSeek V2 and V3 checkpoints. The default path expands each cached
token into per-head keys and values. `ModelOptions(latent_cache=True)`
stores a normalized low-rank vector and a rotated positional key once
per token per layer. It reuses the same transactional page allocator,
prefix index, spill format and grouped scheduling rules. Both paths
apply the checkpoint's query normalization, position mapping and
attention scale. Select the format when constructing the decoder.

## Storage and math

Let `R` be the latent rank, `P` the rotary width, `C` the non-rotary key
width, `V` the value width and `H` the number of heads. Expanded caching
requires `H * (C + P + V)` elements per token per layer. Compressed
caching requires `R + P`. For INT8 add two FP32 scales for each stored
pair of vectors. Use `LatentStorage.measure` to include the final unused
slots on each page. Storage can increase on toy models with large ranks.
The same dtype quantizes different values on the two paths. Do not
expect the same rounding error or exact outputs with reduced precision.

For a query with content `q` and position `p`, head-specific matrices
`K` and `V`, cached latent `z` and rotated position `r`, the score
before scaling is `(q K) dot z + p dot r`. The host backend applies
the existing paged online softmax to the shared keys `[z, r]` and
values `z`. The head output is `V` applied to its probability-weighted
average of the latent vectors. The matrices reside in `kv_b_proj`,
with content and value rows adjoining for each head.

The host processes bounded groups of heads. It joins positional keys
to one page tile at a time, retaining independent softmax lanes. The
score scale still uses the original key width `C + P`. The score
budget bounds each attention tile. The decoded weight read budget
can be smaller than one projection group. Individual output buffers
and one head's projection must fit the output budget. The returned
`LatentCost` counts projection multiply-accumulates separately from
the score and value operations in the attention kernel.

## Independent CPU comparison

Run from a configured build with the source root in `SRC` and
`PYTHONPATH="$SRC/python:$SRC/compiler:$SRC"`. The optional Transformers
comparison uses the same locally initialized model family, seeds and
tolerances as the [expanded check](b2_serving.md#independent-checks).
It runs the four DeepSeek variants with chunk sizes 11, 4 and 1,
greedy generation, a repeat prompt and a second sequence.

```sh
python3 -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_latent.py'
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  python3 "$SRC/tests/python/aigpu_serve/hf_reference.py" --latent-cache
```

## RV64 device execution

For `aigpu-b2-tile` with the RV64 driver and kernel library built,
compile the MLA variant of the native library. Run in a fresh process
with no other device session. Only trusted local libraries and matching
kernel modules may be used.

```sh
make -j1 -C tests/libs/aigpu_latent native
MLA=$PWD/tests/libs/aigpu_latent
LD_LIBRARY_PATH="$PWD/sw/runtime:${LD_LIBRARY_PATH:-}" VORTEX_DRIVER=simx \
  VORTEX_CP_POLL_TIMEOUT_S=60 \
  python3 "$SRC/tests/python/aigpu_serve/latent_simx.py" \
  "$MLA/libaigpu_flash_native.so" "$MLA/kernel.vxbin"
```

Construct `NativeLatentAttention` from `aigpu_serve.native_latent`
and pass it as the decoder's `attention` argument alongside
`ModelOptions(latent_cache=True)`. The cache stores the latent as
K and the position as V. Both arrays use the same compact page table
when staged into the native call. The full layer projection must fit
the launch budget in this mode. Payload accounting includes the
matrix for every submitted sequence because this interface does not
persist weights across launches.

The native layer supports causal attention with an optional sliding
window, split reduction and score cap. Query projection, latent
normalization, rotary preprocessing, cache quantization, final output
projection, experts and sampling run on the host. The comparison
uses small local fixtures. It provides no physical throughput or
large-model memory qualification.
