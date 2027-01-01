# Keep selected decoder projections dense under a byte budget

Choose a single [packing recipe](b2_serving_quantize.md) and let the
host fit each eligible projection once. The planner then chooses which
matrices to pack to fit the **tensor payload** cap. Headers, configuration,
tokenizers and temporary storage are separate. Dense tensors retain
their original bytes. A checkpoint uses one packed representation
throughout, even when other layers stay dense.

## Choose a byte cap

Use a local dense model in `MODEL` with token IDs below 15, a context of
at least six and compressible projections. Work from the
[configured serving environment](b2_serving.md). This example chooses a
cap halfway between the dense payload and the smallest predicted packed
payload. It writes into a private temporary directory, then checks
held-out predictions.

```sh
work=$(mktemp -d)
printf '%s\n' '{"ids":[1,2,3]}' '{"ids":[1,6,3,10,7,2]}' > "$work/fit.jsonl"
python3 -m aigpu_serve calibrate "$MODEL" "$work/fit.jsonl" --output "$work/measure.bin"
python3 -m aigpu_serve pack-weights "$MODEL" --bits 3 --group-size 8 --reorder \
  --plan > "$work/layout.json"
limit=$(python3 -c 'import json,sys; d=json.load(sys.stdin)["layout"]; print((d["source_bytes"]+d["output_bytes"])//2)' < "$work/layout.json")
python3 -m aigpu_serve pack-weights "$MODEL" --bits 3 --group-size 8 --reorder \
  --profile "$work/measure.bin" --target-bytes "$limit" --plan
python3 -m aigpu_serve pack-weights "$MODEL" --bits 3 --group-size 8 --reorder \
  --profile "$work/measure.bin" --target-bytes "$limit" --output "$work/mixed" --details
printf '%s\n' '{"document":[1,3,9,7,4,8]}' '{"document":[1,14,5,8]}' > "$work/held-out.jsonl"
python3 -m aigpu_serve compare "$MODEL" "$work/mixed" "$work/held-out.jsonl" --ids-only --top 3
```

A normal `--plan` inspects layout without fitting. Adding
`--target-bytes` runs a measured search even in planning mode. No output
checkpoint is created in that mode. The target must be smaller than
the original payload. `--max-packed` sets an additional cap on packed
matrix count. The optional `--exclude` list keeps individual weights
dense. `--include-head` makes an untied output projection eligible.
The planner rejects `--only` and `--allow-growth` because those select
a fixed list or permit growth independently of byte savings.

The [profile](b2_activation_archive.md) must cover every eligible
projection, even ones the planner later leaves dense. It is optional
for recipes without reordering. `--max-error` or `--max-rms` excludes
an alternative whose decoded weights exceed the corresponding limit.
When the dense weight also exceeds `--shard-bytes`, the planner reports
an infeasible conversion. Tensor and shard limits always apply.

The SDK uses the same ordered shard partition and metadata serialization
for planning and writing. `layout.checkpoint_bytes` includes the
safetensors headers and index. It excludes `config.json` and filesystem
overhead. The payload cap also respects the aggregate capacity of the
allowed shards. The survey checks the most compact layout. Allocation
checks the selected layout separately. If greedy shard boundaries or
metadata limits make that choice impossible, the operation fails before
writing. The optimizer does not search other subsets with different
shard boundaries. In this case review the per-shard size limit.

## Reuse a survey

The Python interface can answer several budget queries without reading
weights again. An allocation stores the chosen names and fit results.
Publication can use another shard arrangement of the same dense model.
The writer checks the source payload digest, selected names, predicted
bytes, error measurements and decoded weight digests before publishing.

```sh
export DESTINATION=$(mktemp -d)
python3 -B - <<'PY'
import os
from pathlib import Path
from aigpu_serve.quantize import Recipe, survey

source = Path(os.environ["MODEL"])
report = survey(source, Recipe(bits=4, group_size=8))
print(report.describe())
saving = report.source_bytes - report.minimum_bytes
for share in (1, 2, 3):
    cap = report.source_bytes - max(1, saving * share // 4)
    selection = report.allocate(cap)
    print(cap, selection.output_bytes, selection.penalty, len(selection.measurements))
result = selection.publish(source, Path(os.environ["DESTINATION"]) / "model")
print(result.verify())
PY
```

The report includes the minimum feasible size. When every packed
alternative violates a quality limit, that size can be the full dense
size. A smaller target then raises `ResourceLimit`. Conversion reads
the source again, fits only selected weights and performs the normal
independent readback. Use a new destination and a stable source with
no concurrent writers.

## Objective and work limits

The uncalibrated objective adds squared reconstruction error across all
packed weights. Calibrated fits multiply each squared residual by the
observed mean square of that input channel. The estimate ignores
cross-channel correlations and downstream layer amplification. It
is a proxy for changes in projection outputs. Use [held-out comparisons](b2_decoder_comparison.md)
for the resulting model.

The search finds the exact minimum of the **measured additive costs**
under the byte and count limits. Equal costs favor larger savings, then
fewer matrices, then the smaller bitset with ascending names assigned
from the low bit. Costs are represented internally as integers with a
shared power-of-two denominator. This preserves differences smaller than
one unit in the last place of the total. Reported costs round to FP64.

Equal-size savings form one group. Its cheapest prefixes suffice for all
possible selection counts. Across groups the planner drops states when
another choice saves at least as many bytes, has no higher cost and,
if constrained, uses no more matrix slots. The search retains only
the resulting tradeoffs. It can still require many states for models
with widely differing shapes.

`--search-states` limits a single search table. `--search-transitions`
limits attempted combinations. `--search-masks` limits the logical byte
payload of selection bitsets in the input, increment and result tables.
These limits exclude Python object overhead, input weights and fitting
scratch. A limit failure stops without an approximate answer. The
Python `SearchLimits` object also caps the number of eligible items.
One survey can be expensive on a large checkpoint. Start with the
metadata-only plan and review the available disk and memory first.

## Verification

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p test_frontier.py
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p test_allocation.py
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p test_quantize_cli.py
```

The tests compare random small option sets to exhaustive enumeration,
measure real dense and packed tensors, exercise partial output words and
confirm that changed source weights or fit records prevent publication.
