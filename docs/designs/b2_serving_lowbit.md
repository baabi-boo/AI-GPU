# Streaming packed projections from a local checkpoint

The [local decoder](b2_serving.md#local-model-execution) reads a single
safetensors file or a sharded model directory. For GPTQ or AWQ, keep the
original `quantization_config` in `config.json`. The reader maps each
packed projection back to a logical `.weight`. It reads columns for
the requested output rows and expands them to FP32 on the host.
The same projection code, optional adapters and row cache handle
dense and packed parameters. Native attention remains optional.
This path does not run a packed device matrix multiply.
To create the physical arrays from FP32 rows, see the
[host calibration and packing guide](b2_serving_quantize.md).

## Try a local model

Use the [CLI environment](b2_serving_cli.md). Set `MODEL` to a trusted
supported checkpoint directory, or use this tiny test fixture with
`SRC` set to the source root. It has random local weights, so only
token IDs are meaningful. Run in a separate configured build directory.

```sh
root=$(mktemp -d)
export MODEL="$root/model"
PYTHONPATH="$SRC/tests/python/aigpu_serve:$PYTHONPATH" python3 -B - <<'PY'
import os
from pathlib import Path
from packed_fixture import data_for, write

data, packed, _ = data_for(bits=3, group=5, legacy=True, index=True)
write(Path(os.environ["MODEL"]), data, packed)
PY
python3 -B -m aigpu_serve inspect "$MODEL" --inventory
python3 -B -m aigpu_serve inspect "$MODEL" --scan
python3 -B -m aigpu_serve generate "$MODEL" --ids 1,5,3 --max-tokens 3
python3 -B - <<'PY'
import os
from aigpu_serve import Decoder, Storage

policy = Storage(chunk_bytes=256, cache_bytes=4096)
with Decoder.open(os.environ["MODEL"], storage=policy) as decoder:
    weights = decoder.weights
    print(weights.packing.describe())
    print(len(weights.packed_names), weights.audit(scan=True))
PY
```

`inspect` verifies physical names, shapes and dtypes. Its `packing`
record describes the format and number of packed projections.
`--inventory` also lists their logical names. The manifest counts
logical elements by format. `--scan` reads and validates the data,
including tensors generation might skip, such as inactive experts.
Read statistics count encoded bytes each time they are accessed,
including repeated reads of a shared word or group vector.

## GPTQ storage

For example, a symmetric four-bit checkpoint with the newer zero
convention can use the following object in `config.json`.

```json
{
  "quantization_config": {
    "quant_method": "gptq",
    "checkpoint_format": "gptq_v2",
    "bits": 4,
    "group_size": 128,
    "desc_act": false,
    "sym": true
  }
}
```

Let `N` be the logical output size, `K` the input size, `b` the width
in bits and `W(x) = ceil(x * b / 32)`. Allowed widths are 2, 3, 4 and 8.
A positive group size `S` gives `G = ceil(K / S)` groups. A size of
`-1` uses a single group. For `model.layers.0.self_attn.q_proj.weight`,
replace only the last component `weight` with these physical suffixes.

| Suffix | Shape | Contents |
|---|---|---|
| `qweight` | `W(K) × N` | Signed I32 words, low bits first along the input axis |
| `qzeros` | `G × W(N)` | Signed I32 words, low bits first along the output axis |
| `scales` | `G × N` | Positive finite F16, BF16 or F32 scales |
| `g_idx` | `K` | Optional I32 input-to-group map, required for `desc_act=true` |

Fields are contiguous, including three-bit codes that cross word
boundaries. Unused high bits must be zero. Without a group vector,
input `k` belongs to group `floor(k / S)`. With a vector, memberships
may be permuted but each group must retain its size, including the
last short group. Columns remain in logical input order.

For each output `n` and input `k` in group `g`, the decoded weight is
`(code[k,n] - zero[g,n]) * scale[g,n]`. Format `gptq_v2` stores the
actual zero point. Format `gptq` (the default) stores one less, so the
reader adds one and rejects overflow beyond the field range. The
optional `sym` field describes the quantizer. It does not override
the stored zero points. `format` and `checkpoint_format` must agree
when both are present.

The model may retain dense projections. It must have at least one
packed projection. A packed layer cannot also have a dense weight.
Biases, norms, embeddings and tied aliases stay dense. Per-module
format overrides, Marlin permutations and mixed FP8/GPTQ layouts
are unsupported.

## AWQ GEMM storage

The AutoAWQ GEMM layout packs eight **outputs** per I32 word. A
compatible checkpoint uses the following form.

```json
{
  "quantization_config": {
    "quant_method": "awq",
    "bits": 4,
    "group_size": 128,
    "version": "gemm",
    "zero_point": true,
    "backend": "autoawq"
  }
}
```

Each packed layer must have `N` divisible by eight. The group size
must divide `K` evenly, or be `-1` to use one group. Other layers may
remain dense.

| Suffix | Shape | Contents |
|---|---|---|
| `qweight` | `K × (N / 8)` | Signed I32 words holding unsigned four-bit codes |
| `qzeros` | `G × (N / 8)` | Same lane order, actual unsigned zero points |
| `scales` | `G × N` | Positive finite F16, BF16 or F32 scales in logical order |

From least to most significant, the nibbles in each word hold logical
outputs `0, 2, 4, 6, 1, 3, 5, 7` relative to the start of the block.
For example, the codes zero through seven in order pack as `0x75316420`.
The decoder unpacks only the requested output channels and keeps each
row contiguous. Expansion uses the same affine expression as GPTQ v2.
There is no group index. Other layouts such as GEMV, Marlin and the
`llm-awq` backend require different readers.

## Memory bounds

`Storage.chunk_bytes` must hold one decoded FP32 row of every
parameter. It limits the decoded tile and each individual
[checkpoint read](b2_weight_windows.md). A split zero point that
would require two words for one output is read in two steps. The
limit excludes temporary arrays such as group lookups and the
process working set. `Storage.cache_bytes` limits retained decoded
tiles separately. With caching disabled, repeated projections
repeat their reads and expansion.

## Independent checks

Run the host tests with NumPy. For an independent import check, use
PyTorch and the host library from the [weight kernels](b2_torch_weights.md).
For an end-to-end decode comparison use the matching RV64 simulator
library and image from [latent attention](b2_latent.md). Put the
corresponding runtime on `LD_LIBRARY_PATH` for both native calls.

```sh
suite="$SRC/tests/python/aigpu_serve"
python3 -B -W error -m unittest discover -s "$suite" -p test_gptq.py
python3 -B -W error "$suite/gptq_reference.py" "$WEIGHT_LIB"
VORTEX_DRIVER=simx python3 -B -W error "$suite/gptq_reference.py" "$ATTENTION_LIB" "$ATTENTION_IMAGE"
```

The import comparison uses signed PyTorch tensors, the C++ importer
and a dense expression. It checks every FP32 bit for both layouts
and all four widths, with and without a group permutation. The SimX
comparison uses local Llama and DeepSeek V2 checkpoints, checks
generated tokens and compares log probabilities with dense host
decoding. No downloaded checkpoint or remote code is needed.

The AWQ comparison reconstructs the packed words with PyTorch and
loads the results into eager Transformers modules. It compares all
position logits and token choices for Llama, Qwen2 and Qwen2-MoE.
Use the paged [attention build](b2_serving.md#rv64-attention-inside-the-decoder)
for the optional SimX run.

```sh
suite="$SRC/tests/python/aigpu_serve"
python3 -B -W error -m unittest discover -s "$suite" -p test_awq.py
python3 -B -W error "$suite/awq_reference.py"
VORTEX_DRIVER=simx python3 -B -W error "$suite/awq_reference.py" \
  --simx "$PAGED/libaigpu_flash_native.so" "$PAGED/kernel.vxbin"
```
