# Measure a decoder change on held-out data

A [verified packed checkpoint](b2_serving_quantize.md) has readable
weights. Quantization can still change the next token a decoder chooses.
Use `aigpu_serve.quality` to replay the same inputs on two decoders and
measure those changes before rollout. Keep the evaluation documents
separate from calibration and parameter selection.

## Compare local models

Use the [serving environment](b2_serving.md). Set `MODEL` to the reference
directory and `CANDIDATE` to a packed or dense checkpoint with the same
token mapping. This example needs a vocabulary containing IDs 0 through
14 and a context of at least four.

```sh
python3 -B - <<'PY'
import json
import os
from aigpu_serve import Decoder
from aigpu_serve.evaluation import finite_json
from aigpu_serve.quality import CompareOptions, Document, compare

holdout = [Document([1, 7, 10, 4, 8, 6], prefix=2), [1, 3, 12, 14, 7]]
options = CompareOptions(top=5, examples=2, context=4, stride=1, chunk=2)
with Decoder.open(os.environ["MODEL"]) as ref, Decoder.open(os.environ["CANDIDATE"]) as alt:
    report = compare(ref, alt, holdout, options=options)
print(json.dumps(finite_json(report.describe()), allow_nan=False))
PY
```

A plain iterable of token IDs is shorthand for `Document(ids, prefix=1)`.
The prefix is input context including any BOS token. Supply it explicitly
in the IDs. Each document needs at least one target after its prefix.
Vocabulary length, BOS, EOS and padding IDs must match. The caller must
also verify that ordinary tokens map to the same content. Neither decoder
samples or feeds its predictions to the next step.

### Reading the report

- The reference and candidate sections report natural-log likelihood,
  mean cross-entropy, perplexity, top-1 accuracy and mean reciprocal rank
  for the actual next tokens. Perplexity can overflow for extreme scores.
- `mean_nll_delta` averages candidate loss minus reference loss on each
  target. Positive values indicate higher loss. `perplexity_ratio` is the
  exponential of this mean, which can stay finite even when both absolute
  perplexities overflow. The loss difference sums the target scores,
  respective peak scores and log-normalizers separately so close changes
  survive cancellation between two very large losses.
- `greedy_agreement` is the fraction of equal top predictions.
  `correct_lost` and `correct_gained` count changes in correctness.
  `top_overlap` is the mean fraction of reference top-k IDs retained by
  the candidate. Equal scores favor smaller IDs.
- `mean_kl` and `max_kl` use the reference as the first distribution.
  `reverse_kl` averages the reverse direction. `mean_js` is the mean
  Jensen–Shannon divergence with equal weights, in nats. `mean_variation`
  and `max_variation` use half the L1 distance between probability vectors.
  These measurements use all vocabulary entries, independent of `top`.
- `logit_rms` and `logit_max` compare raw scores before normalization.
  A row-wise additive offset can change both without changing probabilities.
- `examples` retains at most that many highest forward-KL positions. Equal
  scores favor earlier targets. Documents, positions and window starts are
  zero-based. These examples contain token IDs and reveal input content.
  The default report omits examples.

All means weight each target equally. Scores use finite FP16 or FP32
decoder rows and FP64 normalization. For very different distributions,
the calculation uses the log probabilities directly, including where an
exponential rounds to zero. For close distributions, it sums the
nonnegative generalized KL contributions using `expm1` near zero.
Compare results at identical tile sizes when investigating small numerical
differences. Changing matrix shapes can affect FP32 rounding.

### Context and memory

Use `plan(ref, alt, options)` to inspect the common layout. Both decoders
see the same window boundaries and reset positions. The smaller context
sets the default. The [scoring rule](b2_serving_cli.md#corpus-evaluation-and-batched-files)
counts every target once, even when windows overlap. Smaller strides can
substantially increase work. `forwarded` caps the input tokens including
replay **per decoder**. `tokens` limits the entire corpus including
prefixes and targets. `documents` sets a second limit on the iterable.
A limit violation aborts the comparison without returning a partial report.

`cache_bytes` applies to each decoder's KV cache. `row_bytes` budgets
the principal comparison arrays, including old and new logit pairs
during iteration and 24 FP64-width scratch vectors for one vocabulary
row. It excludes Python objects, decoder internals, one token document,
allocator overhead and independent storage caches. The tile is also
limited by each decoder's maximum batch and output budget. The comparison
retains aggregate scores plus only the requested examples. With a native
candidate, keep the reference on the host and use one simulator context
in the calling process.

## Verification

Run from a configured RV64 build. The reference check requires the
optional local PyTorch, Transformers and safetensors environment used for
[calibration](b2_serving_quantize.md#calibrate-on-token-sequences).
It creates seeded Llama, Qwen2 and Qwen2 MoE fixtures locally, fits
three-bit weights, unpacks the files independently using Python integer
operations and replays a separate corpus through eager Transformers.
The script compares nine metrics for each pair of checkpoints.

```sh
export PYTHONPATH="$SRC/python:$SRC/compiler:$SRC"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 HF_HUB_OFFLINE=1
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p test_quality.py
python3 -B -W error "$SRC/tests/python/aigpu_serve/quality_reference.py"
```

With the [RV64 attention library and matching module](b2_serving.md#rv64-attention-inside-the-decoder),
also set `VORTEX_DRIVER=simx`, choose the matching runtime library path,
and append `--simx "$LIBRARY" "$MODULE"` to the last command. Only the
candidate's attention runs in SimX. Weight expansion and score comparison
run on the host. Small random fixtures verify the implementation and do
not establish the quality of a trained model.
