# Local LoRA adapters for B2 decoders

Use this host implementation to load, compose and compare low-rank updates
on top of an existing [local decoder](b2_serving.md). The base checkpoint
is read-only. Multiple overlays can share its decoded tile cache within the
same single-owner model worker. No model code runs at load time.
See [live multi-adapter batches](b2_serving_live.md) for mixed requests,
replacement, cancellation and cache isolation.

## Load an adapter and score tokens

Run from a fresh configured build with the [decoder import path](b2_serving.md#paged-grouped-query-attention).
Supply local directories in `MODEL` and `ADAPTER`. The checkpoint must
support the example token IDs. Set `base_model` on `load_peft` when the
deployment knows the exact name recorded by the trainer.

```python
import os
from aigpu_serve import Decoder, SafeWeights
from aigpu_serve.adapters import Blend, OverlayWeights, load_peft

with SafeWeights.open(os.environ["MODEL"]) as base:
    delta = load_peft(os.environ["ADAPTER"], base.config)
    print(delta.describe(detailed=True))
    blend = Blend.single(delta, coefficient=0.75)
    with Decoder(OverlayWeights(base, blend)) as model:
        logits = model.logits([1, 5, 3], chunk=2)
        print(logits[-1].argmax())
```

The decoder owns the overlay. The outer context owns the base. An overlay
can use the same attention backends as the original decoder. Weight
updates and storage management run on the host. The view builds each
requested tile once per cache miss. A separate `Storage` argument sets
its read, output and resident byte limits. By default the overlay uses
the base storage settings with caching disabled on the overlay itself.

### Input and output formats

Each directory contains `adapter_config.json` and one
`adapter_model.safetensors` file. The SDK also supports an
`adapter_model.safetensors.index.json` pointing to local shards.
Supply either one file or an index. Use `save_peft(new_path, delta)` to
publish an FP32 adapter in an absent directory. The exporter stages the
tensors, reopens them, checks the content fingerprint and renames the
directory. Serialize writers to a given destination. Setting `shard_bytes`
below the payload size selects the SDK's indexed form. Use the single
file for PEFT consumers.

* The loader accepts causal LM LoRA with FP16, BF16 or FP32 factors,
  standard or rank-stabilized scaling, literal module suffixes or
  `all-linear`, literal exclusions, layer indices and per-target rank
  and alpha overrides. Literal suffixes match at component boundaries.
  Ambiguous or unused overrides fail. It rejects regex selectors, DoRA,
  trainable biases, unrecognized PEFT extensions and extra tensors.
* Use PEFT's `save_embedding_layers=False` when saving the low-rank
  parameters alone. Base embedding rows must already match the vocabulary.
  A PEFT embedding update acts on the transposed weight. The loader
  transposes and swaps the two factors so every in-memory update uses
  output-major rows. Tied base embeddings and output projection retain
  independent updates. Adapting either creates distinct logical weights
  in the overlay. The underlying checkpoint stays tied.
* The adapter name for a Python `Factors` pair omits `.weight`. For a
  projection of shape `(out, in)`, supply `A` of shape `(r, in)` and
  `B` of shape `(out, r)`. A pair owns immutable, finite FP32 snapshots.
  The fingerprint includes factor contents, target names, shapes, scales,
  the decoder configuration and optional base model name. It identifies
  an update. It cannot establish provenance of a base checkpoint. Verify
  trainer and base revision separately.
* `AdapterLimits` bounds the module count, per-target rank, total decoded
  FP32 factor bytes, decoded read size, number of adapters in a blend and
  working buffer size. The loader checks all target shapes and capacities
  before reading any tensor payload. Decoding, serialization and validation
  can temporarily hold additional copies. The workspace setting bounds
  one FP32 product tile in the overlay and the estimated explicit arrays
  in the compression routine. NumPy and BLAS may use additional memory.

## Composition

`Blend([(a, 1.0), (b, -0.2)])` adds the first update and subtracts one
fifth of the second in declaration order. Each pair's own multiplier is
`alpha / r` or `alpha / sqrt(r)` for rank-stabilized LoRA. Targets may
differ across the members. Mismatched configurations or conflicting
declared base names fail. Zero coefficients are rejected. Omit those
terms entirely.

- `concatenate(blend)` combines input factors vertically and scaled
  output factors horizontally. Each module keeps the sum of its ranks.
  No singular directions are dropped. FP32 rounding can differ from
  adding the individual products. Concatenation rejects overflow or
  loss of a nonzero output factor to zero under a nonzero scale.
- `compress(blend, rank=8, max_relative_error=0.02)` computes two reduced
  QR factorizations, then a singular value decomposition of the smaller
  core. This avoids forming the full dense update for low-rank inputs.
  The result contains a new adapter and one estimate for each targeted
  matrix. If the estimated relative Frobenius error for *any* matrix
  exceeds the requested cap, compression fails. Estimates precede the
  final FP32 cast and concern the update alone. Evaluate model accuracy
  separately before deploying a reduction.

## Reproduction

```sh
export PYTHONPATH="$SRC/python:$SRC/compiler:$SRC"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_adapters.py'
HF_HUB_OFFLINE=1 python3 -B "$SRC/tests/python/aigpu_serve/peft_reference.py"
```

The first command checks tiled composition against explicit FP64 weight
updates, including routed experts, compressed latent attention, aliasing,
failure paths, checkpoint validation and singular value truncation.
The optional comparison uses CPU PyTorch 2.9.1, Transformers 4.57.6,
PEFT 0.18.0 and Accelerate 1.12.0. It creates small random Llama and
Qwen2 models locally, compares all logits with the PEFT forward pass,
then reloads the re-exported adapter in PEFT. PEFT can warn about the
test deliberately targeting both sides of a tied embedding.
