# Fitting packed weight rows on the host

Use `aigpu_serve.quantize` to fit an output-by-input FP32 projection
and serialize the result in a [supported storage format](b2_serving_lowbit.md).
The fitter minimizes a group-wise reconstruction objective. GPTQ and
AWQ here name the on-disk layouts. This routine does not compute a
full inverse Hessian or change activation scales in neighboring layers.

For a complete conversion, [run the local commands](b2_serving_cli.md#calibrate-and-pack-a-local-checkpoint).
To retain sensitive layers, [select matrices under a byte budget](b2_quantize_budget.md).
Then [compare held-out predictions](b2_decoder_comparison.md) against the dense checkpoint.

## Fit a tile

Follow the [serving environment setup](b2_serving.md). This example
fits a 40-output projection with a partial final input group, checks
the encoded byte count and compares the result to the original FP32
matrix. Calibration only needs NumPy.

```sh
python3 -B - <<'PY'
import numpy as np
from aigpu_serve.quantize import Recipe, encode

rng = np.random.default_rng(14)
weight = rng.standard_normal((40, 81)).astype(np.float32)
sample = rng.standard_normal((32, 81))
diagonal = np.mean(sample ** 2, axis=0)
policy = Recipe(format="gptq_v2", bits=3, group_size=16, reorder=True)
result = encode(weight, policy, energy=diagonal)
physical = result.physical("projection.")
stored = sum(a.nbytes for a in physical.values())
assert stored == policy.byte_count(*weight.shape)
restored = result.decode()
rms = np.mean((restored.astype(float) - weight) ** 2) ** .5
np.testing.assert_allclose(rms, result.error.rms)
print(weight.nbytes, stored, result.error.describe())
print(policy.metadata())
PY
```

`physical` returns I32 words, F16 or F32 scales and, for reordered
input groups, an I32 group vector. `metadata` gives the matching
`quantization_config`. Both the input and the fitted tile occupy
memory during the fit. To bound peak storage, pass consecutive output
rows with the same calibration vector. To concatenate physical blocks
directly, align every interior boundary on a whole zero-point word
(32 outputs for three-bit weights, otherwise 32 divided by the bit
width). AWQ needs blocks of eight. Retain the group vector only once.

## Calibration and numerical behavior

For one row and group, let `x` be its input weights and `h` the
optional mean of squared input activations. The selected codes `q`,
integer zero point `z` and stored scale `s` minimize the following
score **over the candidates examined**.

```text
sum_i h[i] * (x[i] - FP32((q[i] - z) * s))²
```

Energy must be finite and nonnegative, with at least one positive
entry. Ranking uses the original values. The fit divides each group's
entries by that group's maximum. The reported errors use one common
maximum for the entire input vector. A group with only zero
importance uses equal weights to avoid a degenerate fit. Its
contribution to the reported weighted error remains zero. Without
a vector, every input has unit weight. With `reorder=True`, a stable
descending energy sort partitions input channels into groups. Codes
stay in original input order.

The unmodified range always participates. `clip_steps` adds narrower
ranges down to `min_range` times the original span. For asymmetric
fits the range includes zero and the search tests the rounded zero
point and its neighbors up to `zero_radius`. For symmetric fits the
zero point is fixed at the midpoint. The legacy GPTQ layout cannot
represent a zero point of zero.

Every trial rounds the scale to storage precision, rounds signed
values to nearest with ties to even, adds the zero point and clamps
codes to their unsigned range. `refinements` bounds repeated
least-squares scale updates with fixed integer offsets, followed
by another assignment. A row retains its best candidate across all
steps. Ties favor the first. Finite scale bounds keep the decoded
FP32 expression representable. Extreme input magnitudes can still
incur large error, especially with FP16 scales.

The `error` object reports maximum absolute reconstruction error,
sum of squares, squared input norm, weighted error, energy mass and
both RMS values. Adding errors aggregates their sums and counts.
With separate input vectors, mass reflects normalization per vector.
These metrics describe weights. Compare decoded outputs separately
on representative prompts before using a new checkpoint.

## Convert a dense checkpoint

Use a supported local model directory with `config.json` and a single
or sharded safetensors checkpoint. The source must be dense. Here is
a reproducible example with a small random model. Run it in a configured
build directory, with `SRC` set to the repository root.

```sh
root=$(mktemp -d)
export MODEL="$root/dense" OUTPUT="$root/packed"
PYTHONPATH="$SRC/tests/python/aigpu_serve:$PYTHONPATH" python3 -B - <<'PY'
import os
from pathlib import Path
from model_fixture import base, export

config = base(hidden_size=16, num_attention_heads=2, vocab_size=32,
              intermediate_size=24)
export(Path(os.environ["MODEL"]), config, max_shard_bytes=4096)
PY
python3 -B - <<'PY'
import os
from aigpu_serve import Decoder, Storage
from aigpu_serve.quantize import Conversion, Recipe, convert, preview

source, target = os.environ["MODEL"], os.environ["OUTPUT"]
recipe = Recipe(format="awq_gemm", group_size=8)
settings = dict(options=Conversion(max_shard_bytes=2048, max_rms=.05),
                storage=Storage(chunk_bytes=768))
layout = preview(source, recipe, **settings)
print(layout.source_bytes, layout.output_bytes, len(layout.selected))
result = convert(source, target, recipe, **settings)
print(len(result.weights.shards), result.verify())
with Decoder.open(target) as decoder:
    print(decoder.logits((1, 3, 4)).shape)
PY
```

The example packs 14 projections. Inspect `layout.describe()` for
each selection, retained projection and reason. The default skips
incompatible shapes, the output head and projections with no byte
saving. `only` selects an exact set of eligible weight names and
requires each to be convertible. `exclude` omits named weights.
`include_head=True` includes an untied output projection. Explicitly
listing an untied head in `only` also selects it. `allow_growth=True`
permits a packed projection at or above its original byte size.

For activation-weighted fitting, pass `energy` to `convert` as a
mapping from selected logical weight names to input energy vectors.
When reordering is enabled, every selected projection requires one.
The result reports error statistics, tile count and a digest of the
decoded FP32 rows per packed projection. `max_rms` and `max_error`
bound per-projection RMS and maximum absolute error, respectively.
An exceeded limit rejects the conversion.

### Resource limits

The plan accounts for tensor payloads. Its scratch and output estimate
is twice the output payload. Budget separately for headers, the model
configuration, an optional shard index and filesystem overhead.
No tensor is split across shards.
Set `max_shard_bytes` to fit the largest physical tensor. Storage
limits apply to both the source and converted checkpoint.

`Storage.chunk_bytes` bounds a decoded source tile, each raw copy
chunk and each verification read. It must fit the largest decoded
weight row and each one-dimensional parameter. The converter uses
whole words when possible. With a smaller budget it retains up to
one partial I32 word per zero-point group and, for AWQ, per input
channel. A three-bit zero point can straddle two adjacent words.
Consecutive tiles can contribute fields to the same word.
Only the last physical word can have padding. The converter disables
the retained weight cache. The fitter uses additional temporary arrays
for a tile and a group, including FP64 search values. Other costs
include calibration vectors, headers and the plan. The two payloads
are disk files. Neither needs to fit in memory.

### Verification and publication

Use a trusted private destination parent, with no concurrent writers
to either location. The output directory must be new. The converter
fills a temporary file with packed word columns and copies retained
tensors in their original dtype. It verifies retained byte digests
during sharding. It then checks the staged tensor receipts, reopens
the result through the serving reader and compares every recovered
packed row with the fit. A final configuration check precedes the
directory rename. A failed check leaves the target unpublished.
`result.verify()` repeats verification after publication.

The output contains the model configuration, tensor files and any
required shard index. It preserves common safetensors metadata.
Supply the original tokenizer separately for text input. Tokenizer
assets, custom code, extra index fields and per-shard metadata are
outside this conversion.

## Calibrate on token sequences

Use the original `MODEL` directory from the dense conversion example.
This run evaluates three independent sequences. It retains per-input
moments and sample digests. It omits the token sequences themselves.

```sh
python3 -B - <<'PY'
import os
from pathlib import Path
from aigpu_serve.quantize import Recipe, SamplingLimits, calibrate, convert

model = Path(os.environ["MODEL"])
documents = [(1, 8, 3, 5, 1, 7), (1, 13, 17, 21, 3), (15, 8, 14, 1)]
profile = calibrate(model, documents, limits=SamplingLimits(chunk=3))
print(profile.describe())
recipe = Recipe(bits=3, group_size=8, reorder=True)
result = convert(model, model.parent / "measured", recipe, calibration=profile)
print(len(result.reports), result.layout.output_bytes)
PY
```

Each document uses a new KV cache. The host decoder observes inputs to
ordinary attention projections, feed-forward blocks and the untied
vocabulary head. It also measures shared and selected routed experts.
The latent attention path must expand keys and values so the decoder
can observe the input to the expansion projection. A linear call
contributes its input rows once, independent of the number of output
tiles. Each selected expert records only the rows routed to it.

Set `names` to a list of logical weight names to measure a subset.
`SamplingLimits` bounds the input document count, total tokens,
per-document KV bytes, score chunk length and total moment payload.
The statistics use two FP64 values per input channel, the sum of
squares and the largest absolute value. The immutable snapshot,
an active input chunk, the decoder and temporary arrays need
additional memory. `profile.describe(detail=True)` reports layer
coverage, counts, peaks and RMS values.

`a.merge(b)` combines compatible profiles by adding sums and counts
and keeping elementwise maxima. Repeating a sample counts it again.
Use [calibration archives](b2_activation_archive.md) to reuse exact
measurements across processes or save combined profiles.
Profiles identify the decoded model configuration and exact tensor
bytes independently of sharding. They also record a digest of execution
options, including score tiling and NumPy version. Merging requires
the same selection and execution settings. Conversion rechecks the
model digest and requires every selected layer to be present.

By default an unused expert or an all-zero channel vector stops
conversion. Use `missing="uniform"` to apply unit weights to these
projections. The affected fit reports set `calibrated=False`. This
option never fills a projection omitted from the selection. Even
though the profile excludes raw prompts, treat the statistics and
digests as data derived from the calibration set.

## Check the fitter

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" \
  -p test_quantize.py
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" \
  -p test_conversion.py
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" \
  -p test_fragmented_conversion.py
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" \
  -p test_calibration.py
```

The tests compare FP16 candidate losses to a scalar enumeration, check
all three storage formats through sharded safetensors and verify
three-bit packing across word boundaries with arbitrary-precision
integers. They also cover tied energy ranks, unequal output splits,
zero channels, extreme FP32 values and invalid recipes.

With CPU PyTorch, safetensors and Transformers installed, compare the
per-channel results against forward hooks on local models. This check
also converts and verifies each of the three measured checkpoints.

```sh
python3 -B -W error "$SRC/tests/python/aigpu_serve/calibration_reference.py"
```
