# Sizing a prefix inventory

Choose which [precomputed prompts](b2_serving_prefill.md) to keep when
the full catalog is too large. The planner maximizes the number of
additional prompt tokens that a local decoder can reuse, given a
budget for stored KV files and an optional file count limit. It accounts
for overlapping prefixes, repeated requests, namespace separation and
the tokens that the in-memory cache would already cover.

## Try a one-file inventory

Run from a configured build with `PYTHONPATH` pointing at the repository,
its `python` directory and its `compiler` directory. Set `MODEL` to a local
decoder directory with vocabulary size at least ten and at least nine
input positions.

```sh
work=$(mktemp -d)
python3 -m aigpu_serve prefill "$MODEL" --ids 1,4,3,6 --output "$work/short.kv"
python3 -m aigpu_serve prefill "$MODEL" --ids 1,4,3,6,5,3,7 --output "$work/long.kv"
python3 -m aigpu_serve prefix-index "$work/all.json" short.kv long.kv
cat > "$work/trace.jsonl" <<'PROFILE'
{"ids":[1,4,3,6,5,3,9],"frequency":9}
{"ids":[1,4,3,1]}
PROFILE
python3 -m aigpu_serve prefix-plan "$work/all.json" "$work/trace.jsonl" \
  --budget 4GiB --slots 1 --algorithm exact --inventory --output "$work/chosen.json"
python3 -m aigpu_serve generate "$MODEL" --ids 1,4,3,6,5,3,9 --max-tokens 3 \
  --prefix-index "$work/chosen.json"
```

Retaining the three-token file saves 30 input positions across ten
requests. The six-token file saves 54 across nine requests. The latter
wins under the one-file limit. It leaves 13 of 67 input tokens for local
prefill. With space for both, the shorter file can save three more.
The planner selects existing files. It never deletes or moves them.

## Calibration input

Keep the JSON Lines file private. It contains actual prompt tokens.
Each record has an `ids` array of vocabulary IDs including any BOS,
chat markers and final prompt token. Optional fields are as follows.

| Field | Meaning |
|---|---|
| `frequency` | Number of requests represented by this row. Defaults to one. |
| `cached_tokens` | Number of positions an in-memory hit would cover. Defaults to zero. Must leave at least one token. |
| `namespace` | Original caller namespace for an unadapted request. Defaults to `default`. |
| `scope` | Encoded scope from the producer receipt, including any selected adapters. Mutually exclusive with `namespace`. |

Use `--prefix-saving N` to match the minimum additional token threshold
of the target deployment. It defaults to one. A saved prefix must match
the beginning of the prompt exactly and still leave at least one input.
The caller supplies RAM hits as fixed observations. Changes to RAM
residency, page eviction order and request scheduling can change actual
reuse. Validate the chosen files on a separate sample before deployment.

`--line-bytes` bounds individual records. `--max-rows` limits the sample
to the first specified number of nonblank rows. The aggregate profile
defaults to at most 1,048,576 rows, 67,108,864 input positions before
frequency weighting and 4,096 candidates. The reader discards the input
IDs after processing each row. It retains per-candidate histograms of RAM
hits. See `ProfileLimits` for programmatic control.

## Costs and optimization

Each archive costs its verified byte size, charged once. `--budget` omits
the small index file, filesystem allocation overhead, decoder memory,
weight fingerprints and any storage duplicates on other hosts.
For a retained match of length `L` and an original RAM hit of `H`, the
benefit per request is `L - H` if it meets the configured minimum and
zero otherwise. Each request uses only the longest eligible selected
match. The projection reports additional cached tokens, remaining
prefill tokens, file reads and bytes read over the weighted trace. The
read count describes admission. Startup verification reads are separate.

Three algorithms are available.

- `exact` uses a tree knapsack. Each prefix subtree keeps solutions
  conditioned on the nearest retained ancestor. Selecting a node resets
  the inherited hit for its children. Siblings share only the file and
  byte budgets. The planner drops states that cost at least as much
  with no greater benefit on either constrained resource. Among equal
  optima it prefers fewer bytes, then fewer files, then the smaller
  selection mask in deterministic prefix order.
- `greedy` recomputes marginal gains lazily in descending benefit per
  byte, using exact rational ratios. It discards unused parents and
  compares with the best single archive. The upper bound combines a
  fractional storage relaxation, a file-count relaxation and full
  inventory coverage. Each relaxation ignores some constraints, so
  the result can overstate attainable savings.
- `auto` starts with exact search. If a computation or state limit is
  reached it records the reason and runs the bounded greedy planner.
  `--combinations` controls the exact search work budget. Python
  `SearchLimits` also bounds total states, frontier width and greedy
  demand visits. Exhaustion of a required strategy returns a resource
  error without publishing a partial inventory.

`optimal_saving` is true when the reported upper bound equals the
selected saving. This certifies the objective on the supplied sample.
Elapsed time, device utilization and savings on other workloads require
independent measurements. To avoid double counting, the planner also
replays the chosen set against all demand groups before publication.

## Publication and replay

Use `--inventory` for per-file attribution by digest. The report omits
paths and prompt IDs. `--index-sha256` pins the source index. Without
`--output` the command only reports the plan. With `--output FILE` it
reopens and verifies every selected archive against its pinned digest
before creating a new index in the same directory. An empty selection
is a valid report but cannot be published. Existing output paths are
never replaced. `--durable` syncs the new index and its directory.

To install elsewhere, copy the new index and its named archives into
a private directory. Verify the copied inventory with `prefix-index
FILE --verify --index-sha256 DIGEST` using `published_sha256`. Configure
the service with the same digest and savings threshold. Old inventories
remain usable while their referenced files are available.

## Python API and verification

```python
from aigpu_serve.prefill import PrefixCatalog
from aigpu_serve.prefix_plan import Budget, Observation, Workload, plan

library = PrefixCatalog.open(index_path)
samples = [Observation.from_ids([1, 4, 3, 6, 5, 3, 9], frequency=9),
           Observation.from_ids([1, 4, 3, 1])]
profile = Workload.collect(library, samples)
result = plan(profile, Budget(4 << 30, slots=1), algorithm="exact")
assert result.optimal and result.saved_tokens == 54
assert result.materialize(library).shape.entries == 1
```

The tests enumerate all subsets of a nine-file library under randomized
RAM hits, token thresholds, sample frequencies and budgets. A live host
decoder comparison checks projected file reads, byte counts and saved
positions against admission counters and compares generated IDs with
ordinary generation.

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p test_prefix_plan.py
```
