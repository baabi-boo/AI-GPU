# B2 local decoder commands

`python3 -m aigpu_serve` opens local checkpoints and emits JSON Lines.
The standalone command routes native driver diagnostics to standard
error. Python callers of `cli.main()` retain their own file descriptors.
The [decoder](b2_serving.md) uses CPU NumPy by default. Point `SRC` to
the source tree and `MODEL` to a local checkpoint. Run from a fresh
configured build.

```sh
export PYTHONPATH="$SRC/python:$SRC/compiler:$SRC"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 -m aigpu_serve inspect "$MODEL" --inventory
python3 -m aigpu_serve inspect "$MODEL" --scan --weight-cache 64MiB
python3 -m aigpu_serve generate "$MODEL" --ids 1,5,3 --max-tokens 8 --logprobs 2
```

A decoder directory needs `config.json` and one safetensors file or an
indexed shard set. For SDK micro checkpoints, pass `--micro-context` with
the intended position limit to read the embedded architecture. Inspection
checks tensor names, dtypes, shapes, aliases, lengths and geometry.
`--scan` additionally reads and decodes each logical weight. Exact tied
aliases can require byte comparisons even without scanning. `--allow-unused`
permits extra tensors. Unknown architectures are rejected.

## Calibrate and pack a local checkpoint

Start with a supported dense model directory in `MODEL`. This example
needs IDs 1 through 9, at least one projection that shrinks with
three-bit GPTQ v2 packing and a private writable temporary directory.
Run the commands in one shell. The plan predicts tensor layout before
fitting. The final command opens the published model and uses its weights.

```sh
work=$(mktemp -d)
printf '%s\n' '{"ids":[1,3,5,7]}' '{"ids":[1,2,3]}' > "$work/a.jsonl"
printf '%s\n' '{"ids":[1,4,5,9]}' > "$work/b.jsonl"
for batch in a b
do
  python3 -m aigpu_serve calibrate "$MODEL" "$work/$batch.jsonl" \
    --output "$work/$batch.bin" --chunk 2
done
python3 -m aigpu_serve calibration-merge "$work/a.bin" "$work/b.bin" \
  --output "$work/all.bin" > "$work/receipt.json"
digest=$(python3 -c 'import json, sys; print(json.load(sys.stdin)["archive"]["sha256"])' < "$work/receipt.json")
python3 -m aigpu_serve calibration-info "$work/all.bin" --profile-sha256 "$digest" --details
python3 -m aigpu_serve pack-weights "$MODEL" --plan --bits 3 --group-size 8 --reorder
python3 -m aigpu_serve pack-weights "$MODEL" --output "$work/packed" \
  --bits 3 --group-size 8 --reorder --profile "$work/all.bin" \
  --profile-sha256 "$digest" --details
python3 -m aigpu_serve generate "$work/packed" --ids 1,2,7 --max-tokens 2
```

Each nonblank JSON line contains only `ids` (an array of token IDs)
or `text` (a string). Pass `-` to read standard input. `--bos` prepends
the checkpoint BOS for either field. Text uses the same tokenizer
options as plain generation. `--documents`, `--tokens` and `--line-bytes`
are hard limits. The command rejects overlong documents. Adjust
`--moment-bytes`, `--header-bytes` and `--kv-budget` for the
[measurement and archive budgets](b2_activation_archive.md).

Use `--only NAME` repeatedly for a subset of logical projections during
calibration and conversion. With `--profile`, every selected projection
must be present in the archive. To give unobserved experts in the
profile equal channel weights, explicitly pass `--missing uniform`.
Preserve the archive digest separately if it crosses a trust boundary.

For layout only, use `--plan` without an archive. It reports expected
byte savings and leaves `verified` false. To choose which layers to
keep dense, [plan against a target size](b2_quantize_budget.md).
Adding `--target-bytes` fits candidate weights and accepts a profile.
For export, choose a new directory and allow
space for both temporary and final data. Set `--shard-bytes` to limit
the tensor payload in a shard. `--max-rms` and `--max-error` bound
per-projection weight reconstruction errors. A failed bound prevents
publication. `verified` confirms a successful readback, including
decoded packed weight digests. Evaluate model quality separately.
See [fitting controls and storage formats](b2_serving_quantize.md).
Use `--tokenizer` for text on the new model, since conversion writes
only model configuration and weights.

## Text and IDs

Plain text uses a local `tokenizer.json` in the checkpoint directory or
the override `--tokenizer`. Install the optional Tokenizers Python package
as in [tokenizer handling](b2_serving_text.md). Use `--byte-offset 3`
only for checkpoints explicitly trained or initialized with bytes in
slots 3 through 258. Raw `--ids` generation uses the entire decoder
vocabulary and its EOS set. It bypasses tokenizer controls and does not
insert BOS. Use `--bos` to prepend the checkpoint BOS to plain text.
For chat use the matching built-in template. No remote tokenizer or
checkpoint code is executed.

```sh
python3 -m aigpu_serve tokenize "$MODEL" --prompt "A short question" --bos
python3 -m aigpu_serve tokenize "$MODEL" --ids 1,5,3
python3 -m aigpu_serve generate "$MODEL" --prompt "The largest planet is" \
  --temperature 0.7 --seed 17 --top-p 0.95 --max-tokens 32 --stream
python3 -m aigpu_serve generate "$MODEL" --messages chat.json \
  --template chatml --guided-choice yes --guided-choice no --max-tokens 8
```

The chat file is a single UTF-8 JSON object such as
`{"messages":[{"role":"user","content":"Is Mars a planet?"}]}`.
The client supplies a format that matches the checkpoint. `--template auto`
selects from the model family and checks marker availability. Use
`--template plain` for simple byte-level tests. Text and chat generation
use the [same planner and response format as HTTP](b2_http.md). CLI
generation defaults to greedy sampling. A streamed CLI response uses
one complete JSON value per line, including final usage, without SSE
framing. Raw generated scores correspond to visible tokens only.

## Reuse a local prompt

Use [separate prefill and decode workers](b2_serving_prefill.md) when
several continuations share the same input. The following commands use
an empty private directory, a model with at least nine vocabulary entries
and enough context for eight generated tokens.

```sh
work=$(mktemp -d)
python3 -m aigpu_serve prefill "$MODEL" --ids 1,5,3,8,6,4 \
  --output "$work/prompt.kv" --leave 2 --compression 3 --durable > "$work/receipt.json"
digest=$(python3 -c 'import json, sys; print(json.load(sys.stdin)["ticket"]["sha256"])' < "$work/receipt.json")
python3 -m aigpu_serve prefix-info "$work/prompt.kv" --prefix-sha256 "$digest"
python3 -m aigpu_serve generate "$MODEL" --ids 1,5,3,8,2,7 --max-tokens 8 \
  --prefix-archive "$work/prompt.kv" --prefix-sha256 "$digest" --stream
```

The first four tokens match. The last two can change. `prefill` accepts
the same raw IDs, text, built-in chat templates and adapter variants as
`generate`. Pass the full prompt for both commands. `--leave` controls how
many trailing prompt tokens to omit, with a minimum and default of one.
Leave at least one token to export as well. Tokenization near a boundary
can differ when a text suffix changes. The receiver checks the actual IDs.

`prefill` creates a new regular file. Publication fails if that path
already exists. Use `--durable` to sync it and the containing directory.
The receipt reports computation separately from publication. Adjust
`--pages`, `--kv-budget` and `--prefill-chunk` for this one prompt.
Use `--archive-bytes` to cap the total stored bytes during writing,
inspection or generation. The default is 1 GiB plus 16 MiB.

`prefix-info` reads and verifies the entire record without opening a
decoder. It reports dimensions, compressed pages, sizes and the digest.
Both diagnostics omit the prompt IDs. Store the file privately and
use a trusted channel to pass the digest. Without `--prefix-sha256`,
generation pins the first verified version it reads. The engine checks
it again on admission. Ordinary generation does no extra weight scan.
Only the local decoder supports file handoff. Use the same model,
attention backend, adapter selection, page size and precision throughout.

For automatic selection, [index saved prefixes](b2_serving_prefill.md#automatic-prefix-selection)
and pass `--prefix-index FILE` to `plan`, `generate`, `batch` or `serve`.

## Ranked generation

Use `beam` to [rank possible continuations](b2_serving_beam.md) of a
single prompt. Raw IDs, text and chat use the same input flags as
`generate`. Search defaults to a width of four, one returned path,
unit temperature and a unit length penalty. The command is deterministic.
`--stop-ids` adds single-token stops. Use token IDs for termination.
There is no string stop matcher or random seed in beam mode.

```sh
python3 -m aigpu_serve beam "$MODEL" --ids 1,5,3 --max-tokens 8 \
  --width 4 --results 3 --length-penalty 0.7 --logprobs 2 --stream
```

Each `delta` lists the new stable token IDs of the best answer. A text
or chat request also includes the newly decoded `text`, which can be
empty while the tokenizer buffers a partial character. The last
`result` contains the full ranking, including the complete winning
answer. Concatenate only the deltas when displaying a stream. Discard
unfinished streams if the process fails.

The `tokens` and `text` fields omit stop markers. Each item's `parents`,
`scored_tokens`, cumulative `logprob`, normalized `score` and optional
`scores` cover the entire generated path, including `stop_tokens`.
See `usage` for actual model calls, pages, forks and candidates and
`reservation` for the preflight memory budget. `--decode-batch` can
reduce the size of individual forwards without changing beam width.
`--score-bytes` and `--history-items` limit search scratch and logical
history. `--kv-budget` limits the private arena. Temperature zero uses
untempered log probabilities and requires default probability filters.

`beam-batch` keeps a decoder and its text constraints open while reading
one text or chat request per JSON line. A row may include a `search`
object with `width`, `results`, `length_penalty` and `stopping`.
Width and result count cannot exceed the command-line values. Supply
one prompt per row and leave `n` at one. Use `--template` if any row
contains messages. The following example assumes a byte model with
the first byte at vocabulary position 3.

```sh
cat > questions.jsonl <<'JSONL'
{"prompt":"Select a colour","guided_choice":["red","blue"],"search":{"width":2}}
{"prompt":"Ready?","guided_json":{"type":"boolean"},"stream":true}
JSONL
python3 -m aigpu_serve beam-batch "$MODEL" questions.jsonl \
  --byte-offset 3 --width 4 --results 2 --max-rows 2
```

Request rows carry the original one-based line number. Every result
includes usage. Omit `stream_options` and `seed`. A final summary
aggregates successful work and peak page count. With `--keep-going` a
request error produces an error record and a nonzero final status.
Invalid JSON framing or an internal execution error stops the file.
There is no cross-row KV reuse. The optional collective or expert
`model_counters` cover the lifetime of the loaded model.

## Budgets and speculative decoding

```sh
python3 -m aigpu_serve plan "$MODEL" --context 2048 --cache-dtype bf16 \
  --max-sequences 4 --kv-budget 2GiB --kv-guard 64MiB --prefix-pages 32
python3 -m aigpu_serve generate "$MODEL" --prompt "A short question" \
  --speculate 4 --draft "$DRAFT" --draft-kv-budget 512MiB --draft-prefix-pages 8
```

`plan` checks the text configuration, checkpoint metadata and KV sizing
without allocating pages or launching native code. It can check the
requested draft geometry and special IDs. Ensure the same ID-to-token
mapping for both models. Equal vocabulary sizes do not establish this.
A plan is a memory estimate. Peak activation sizes, tile reads, scratch
allocations, file mappings, queue overhead and optional device buffers
have independent limits. KV data includes encoded K and V plus quantizer
scales. The scheduler reserves the worst-case private page count for
each admitted request. A full-size sequence must fit. When `--pages` is
omitted, the target allocates up to the configured sequence count plus
the prefix allowance, subject to the KV byte budget. Lower the requested
context to serve a smaller window. No prompt is silently truncated.

`--speculate K` enables prompt lookup. Supplying `--draft` replaces lookup
with a second local host decoder. This decoder keeps one active history
and can also publish full pages to its own bounded prefix cache. Before
each proposal, the cursor compares exact IDs and either extends the active
history, rolls back a rejected suffix or reattaches a longer cached prefix.
A complete history hit returns a fresh copy of the final prediction.
A failed forward cannot commit the partial KV transaction. The target
alone verifies proposals and decides what to publish. Sampling with a
draft can change individual draws for a fixed seed.

## Corpus evaluation and batched files

```sh
python3 -m aigpu_serve score "$MODEL" --ids 1,5,3,8,6 --prefix 2 --top 3 --examples 2
python3 -m aigpu_serve rank "$MODEL" --prompt "The answer is" \
  --choice " yes" --choice " no" --length-penalty 1
python3 -m aigpu_serve evaluate "$MODEL" questions.jsonl --ids-only --chunk 32
python3 -m aigpu_serve batch "$MODEL" requests.jsonl --keep-going --prefix-pages 16
```

An evaluation file contains one of these records per line.

```json
{"id":"story","document":[1,5,3,8,6],"prefix":2}
{"id":"question","prompt":[1,5,3],"choices":[[8,6],[9]],"answer":0}
```

Omit `--ids-only` to enable text documents, prompts and choices. When
`--bos` is set for evaluation, it adds one token to the document or
prompt before applying the prefix count. Use `--choice-ids` for raw
suffixes with `rank`. Text prefix and suffix are tokenized separately.
Choose exact token arrays when a tokenizer would merge across a boundary.
Document likelihood uses sliding windows with reset positions and one
score per target after the prefix. `--stride 1` retains the longest
available history for every late target. `--examples` limits retained
target scores. Ranking prefills the prompt once and forks one active
suffix at a time. Candidates sort by descending total log probability
divided by token count to the power `--length-penalty`, with input order
breaking ties. Labels are zero-based. Final document totals are token
weighted and exclude ranking questions. Accuracy covers labelled
questions only. Infinite scores use the strings `Infinity` and `-Infinity`.

The `batch` command processes local HTTP-style request objects in order
using one long-lived worker. The model field defaults to `--name`. Lines
with `messages` use chat. For streams the line number accompanies every
chunk. `--keep-going` emits per-request errors and returns a nonzero exit
status if any occurred. Invalid JSON framing still stops the job. Pass
`-` to either file command to read standard input. Blank lines do not
count towards `--max-rows`. The byte limit applies to each individual
record excluding its line ending.

## Compare checkpoints

Use `compare` to [measure changes in next-token predictions](b2_decoder_comparison.md)
on the same held-out examples. Set `MODEL` to a reference and `CANDIDATE`
to a second checkpoint with the same token mapping. Use an application
corpus that is separate from calibration. The example needs IDs 0 through
14. Its only requirement is a minimum of eight scored targets.

```sh
work=$(mktemp -d)
cat > "$work/check.jsonl" <<'JSONL'
{"document":[1,7,10,4,8,6],"prefix":2}
{"document":[1,3,12,14,7]}
JSONL
python3 -m aigpu_serve compare "$MODEL" "$CANDIDATE" "$work/check.jsonl" \
  --ids-only --top 5 --context 4 --stride 1 --chunk 2 --min-targets 8
```

Pass the document form of `evaluate`, with optional `id` and `prefix`.
The command reads the whole input or fails. `--documents`, `--tokens`
and `--forwarded` limit record count, total input IDs and total tokens
processed per decoder including window replay. `--token-limit` sets the
maximum length of one document and `--line-bytes` limits each JSON record.
Use `-` for standard input. For text, omit `--ids-only` and supply a
tokenizer for the reference. The candidate always receives the same
IDs. `--bos` adds one token before the prefix is counted, including
for raw ID arrays.

The reference uses host execution with expanded FP32 KV data.
`--cache-dtype`, `--latent-cache`, native attention and expert execution
flags select candidate behavior. Context, page size and other storage
limits apply to both. Budget for two independent decoder instances.
The result includes the selected backends and `corpus_sha256` to help
check whether two runs used the same IDs. The digest starts with
ASCII `aigpu-serve-comparison-v1` followed by one zero byte, then the
prefix count, length and token IDs of every document in order. Those
integers use unsigned 64-bit little-endian encoding. Labels, whitespace
and file names have no effect. Treat this digest and any `--examples`
as private corpus information.

All quality limits are optional and inclusive. Choose values for your
own model and held-out data. `--min-agreement` and `--min-top-overlap`
take fractions. `--max-mean-kl`, `--max-single-kl`, `--max-mean-js`
and `--max-nll-delta` take nats. A negative loss limit requires improvement.
`--max-mean-variation` limits average total variation. `--max-logit-rms`
and `--max-logit-error` constrain raw scores. With no limits,
`decision.passed` is null and successful measurement returns status
zero. A completed comparison that violates any limit returns status
three and still emits all results and violations on standard output.
Input and execution errors use the normal error path on standard error.

## Native attention and serving

For a constrained continuation use the
[guided regex option](b2_serving_guided.md#guided-regular-expressions)
in text or chat generation.
For [structured JSON](b2_serving_json.md) pass `--json-schema` with a
local schema file.

The optional [adapter manifest](b2_serving_manifest.md) applies to
`plan`, `generate`, `batch` and `serve`. Use `--variant` in `generate`
or the request's `model` field in the batch and HTTP interfaces.

Use only trusted, matched local shared libraries and device images.
Reconfigure before building the native code. For expanded KV see
[RV64 attention](b2_serving.md#rv64-attention-inside-the-decoder).
For compressed DeepSeek use [the latent module](b2_latent.md) with
`--latent-cache`. This example assumes the Vortex SimX runtime is
configured as in those instructions.

```sh
DIR="$PWD/tests/libs/aigpu_latent"
python3 -m aigpu_serve generate "$MODEL" --ids 1,5,3 --max-tokens 4 \
  --latent-cache --native-library "$DIR/libaigpu_flash_native.so" \
  --native-module "$DIR/kernel.vxbin" --native-partitions 2
python3 -m aigpu_serve serve "$MODEL" --name local/b2 --template chatml \
  --port 8000 --api-key-env AIGPU_LOCAL_KEY --grace 5
```

The second command assumes `AIGPU_LOCAL_KEY` is already set and uses
host attention. Pass the same native flags to `serve` for native attention.
The service opens device resources in its scheduler thread. Other decoder
work and the draft remain on the host. The listener binds a numeric
loopback address. A JSON record reports readiness and the selected port.
`SIGINT` or `SIGTERM` stops admission, drains active handlers up to the
configured grace period and requests cancellation. A bounded additional
window allows error bodies to finish. An ongoing backend call can delay
worker teardown. See [listener limits](b2_http.md) before using real data.

## Verification

```sh
python3 -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_*.py'
```

The default suite uses locally initialized small models and checks a
separate CLI process over authenticated loopback HTTP, including shutdown.
Tests compare speculative greedy results with ordinary decoding, incremental
draft logits with fresh predictions, candidate scores with full-sequence
scoring, and corpus totals with independent document accumulation.
The native and optional dependency checks are separate.
