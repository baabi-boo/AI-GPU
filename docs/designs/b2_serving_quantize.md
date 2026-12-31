# Fitting packed weight rows on the host

Use `aigpu_serve.quantize` to fit an output-by-input FP32 projection
and serialize the result in a [supported storage format](b2_serving_lowbit.md).
The fitter minimizes a group-wise reconstruction objective. GPTQ and
AWQ here name the on-disk layouts. This routine does not compute a
full inverse Hessian or change activation scales in neighboring layers.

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

## Check the fitter

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" \
  -p test_quantize.py
```

The tests compare FP16 candidate losses to a scalar enumeration, check
all three storage formats through sharded safetensors and verify
three-bit packing across word boundaries with arbitrary-precision
integers. They also cover tied energy ranks, unequal output splits,
zero channels, extreme FP32 values and invalid recipes.
