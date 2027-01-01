# Choosing row owners for a scheduled recommendation workload

[Rankplan](../../sw/ccl/python/aigpu_ccl/rankplan) searches for table
intervals for a [rankbench](b2_distributed_rankbench.md) experiment.
Use it before a run to account for popular items, different service
rates, idle owners or a change in worker count midway through training.
The output is an ordinary rankbench study. It preserves the item IDs,
optimizer, data order, number of processes and placement of input
examples on those processes.

The search uses the supplied session corpus and scans the scheduled
examples. No CCL or device library is needed to plan. The optional
live check below uses local CPU arithmetic, the private software
board and native CCL sockets. Estimated costs are in declared work
units. They cannot establish speedup or predict hardware timing.

When a phase selects [native scoring](b2_distributed_nativebench.md),
the capacity search also checks its product and engine array limits.
For the row-only bound it treats all prospective rows as eligible.
Final planning uses the chosen placement and accounts for padding.

## Run the example

Use the environment and release libraries from
[rankbench](b2_distributed_rankbench.md#reproduce).

```sh
python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/rankplan" -v
```

The first three workers perform three updates. Rank zero can hold at
most 120 rows, so the supplied equal split violates its optional row
ceiling. Rank one has twice the assumed service rate. The last two
workers restore and evaluate the checkpoint with equal service rates.
The command with `--recipe` emits just the executable study.

```sh
work=$(mktemp -d)
cd "$work"
cat > sessions.txt <<'EOF'
1 1 1 2 4 1
1 2 3 1 2 15 1
0 3 1 1
15 3 12 0 2 1 0 2
EOF
cat > train.json <<'EOF'
{
  "model": {"rows": 400, "width": 24, "dtype": "float16", "padding": 6},
  "phases": [{"workers": 3, "updates": 3}, {"workers": 2, "updates": 0}],
  "objective": {"batch_size": 5, "negatives": 4, "context": {"width": 3}},
  "cutoffs": [1, 4, 10]
}
EOF
cat > policy.json <<'EOF'
{
  "reorder": true, "grain": 4, "slack_bps": 100,
  "workers": [[{"rows": 120}, {"rate": 2}, {}], null]
}
EOF
python3 -B -m aigpu_ccl.rankplan train.json sessions.txt --policy policy.json > advice.json
python3 -B -m aigpu_ccl.rankplan train.json sessions.txt --policy policy.json --recipe > placed.json
python3 -B - <<'PY'
import json
from pathlib import Path
from aigpu_ccl import rankbench, rankplan

study = rankbench.load("train.json")
corpus = rankbench.sessions(study, "sessions.txt")
policy = rankplan.load("policy.json")
advice = rankplan.plan(study, corpus, policy=policy)
assert advice.proposed == rankbench.load("placed.json")
assert json.loads(advice.json()) == json.loads(Path("advice.json").read_text())
result = rankbench.run(advice.proposed, corpus, "chosen")
for phase, measured in zip(advice.phases, advice.measure(result), strict=True):
    rows = tuple(owner.rows for owner in phase.after.owners)
    print(rows, phase.before.peak, phase.minimum, phase.after.peak, measured.peak)
    assert measured.peak <= phase.after.peak <= phase.allowance
PY
```

The printed columns are rows per physical rank, baseline peak,
minimum feasible peak, chosen upper bound and measured peak using
the same prices. The last two columns can differ because only a
trained model can determine the winning negatives.

Use `--updates N` or `plan(..., updates=N)` when the next operation
will restore an existing checkpoint at update N. This keeps epoch
tails and shuffled windows in sync. Supply the same cursor to
`rankbench.resume`, including the saved generation and both boundary
values for a checked restore. The planner has no access to the
checkpoint directory and cannot attest to its contents.

## Workload model

A source owns queries. A table owner supplies rows. A process
performs both jobs, possibly with zero local queries or zero rows.
The forecast prices the owner side only. Each phase reports its
source facts, the supplied placement and the chosen placement.

For every training step the profiler uses the actual shuffled
ordinals and splits the global window exactly as the trainer does.
Each holdout prefix includes earlier clicks from that session.
Validation context assembly is one lookup per rank, even when
retrieval runs several rounds. A training phase validates before
and after its updates. A read-only phase validates once.

For each lookup the profiler counts the following independently.

- Every contributing item occurrence, including repeated clicks.
- One request per distinct item per source, per lookup.
- One fetch per distinct item across all sources at its owner.

The known lookup routes include the training contexts, all positive
labels and the validation contexts. The `routes` matrix records a
count per lookup class in owner-major order. Validation counts are
for one evaluation. Route bytes include every evaluation and all
training steps. A row appearing both as a positive and a context
item belongs to two lookups.

The number of selected negatives is exact. Training excludes padding,
each positive label and, when enabled, distinct retained history IDs.
For a training query take the lesser of the requested negatives and
the remaining items. An empty eligible set yields an unopposed query.
Validation skips the automatic positive exclusion. The sum of the
answer lengths at the largest cutoff gives the impression count.

The identities of the selected negatives depend on the weights.
Let N be the exact total number of selected negatives in this phase,
E the total eligible training query-item pairs and L the number of
such pairs in an owner interval. That owner must supply between
`max(0, N - (E - L))` and `min(N, L)` negative occurrences. Each
extra occurrence can introduce at most one extra request and one
extra fetch. The request bound also respects the active row count
times workers times steps. The fetch bound respects the active
row count times steps. Positive rows count against both caps.
A negative can already be present as another example's positive.
Consequently the known positive requests and reads are safe lower
bounds even when the lower occurrence bound is positive.

These are interval envelopes. Their upper bounds need not be
attainable simultaneously on all owners. The algorithm optimizes
the maximum of the individual upper bounds.

### Prices and units

Pass a `weights` object with any subset of the following integers.
Each is in 0 through 2³¹−1. At least one must be positive.

| Key | Default | Charge |
| --- | ---: | --- |
| `coordinate` | 1 | One scalar product term in the full dense scan |
| `fetch_byte` | 4 | One logical table byte from a sparse owner read |
| `request_byte` | 1 | One logical embedding request, reply or pullback byte |
| `reply_byte` | 1 | One packed retrieval candidate byte sent by an owner |
| `occurrence` | 32 | One item in a lookup before deduplication |

Products use all rows times width times queries, including positions
that a filter may suppress. A retrieval reply reserves one 16-byte
pair per query per slot. The slot count is the lesser of the search
depth and the number of non-padding rows at that owner. A slot can
carry the missing-answer sentinel. A sparse request costs eight
query bytes, four reply bytes per coordinate and, for training,
sixteen pullback bytes per coordinate. Sparse fetches cost the
actual forward element size times the width. All of these owner
prices include local requests.

`remote_bytes` is the portion of **known embedding** route bytes
crossing from a source to a different owner in either direction.
The matrix excludes any extra request created by negative mining.
This secondary criterion does not include query gathers, retrieval
candidate replies, checkpoint activity or native protocol overhead.
Actual measured socket bytes in the experiment include traffic for
all operations, including diagnostic collectives.

## Search and limits

Each `workers` group has one specification per physical rank.
`null` inherits defaults for a whole group. Use `rows` to impose
a ceiling including the optional padding row. The rank zero cap
accounts for its extra optimizer control field. The integral
`rate` defaults to one and cannot exceed 2²⁰. Each program is
preflighted against the same rankbench fixed storage and scan
limits as a live run. The baseline must pass those limits.
Extra policy ceilings apply to the proposed placement. Sparse
traffic, actual touched rows, native allocations and execution
timeouts remain runtime checks.

The cut grid includes zero, the end of the vocabulary, all original
owner boundaries and multiples of `grain`. Omit the grain for a
regular width chosen to fit the grid limits. Use a grain of one to
consider every integer cut. Coarser cuts can make a mathematically
possible partition infeasible. A rank may be assigned zero rows.
The default preserves the relative order of contiguous owners.
Set `reorder` to true to consider all orders for up to ten workers.
The solver returns lengths in row order and a permutation mapping
each process to its interval.

The primary score divides each owner's upper work by its service
rate and minimizes the largest exact ratio. Cost and capacity are
monotone under interval inclusion, including the capped retrieval
slots and bounded negative selections. At a fixed threshold the
longest legal prefix suffices. Earlier ranks can only reduce the
remaining suffix. With permutations enabled, the search keeps the
largest reach for each subset of assigned ranks. Binary search uses
an integer grid fine enough to distinguish all rational costs with
the supplied denominators.

At the optimum the secondary criterion maximizes guaranteed local
embedding bytes. Ties maximize row overlap with the supplied
placement for this phase. Overlap measures stability of the proposed
assignment. A fresh rankbench process still restores all its state.
For a fixed last worker, local bytes and overlap are differences of
prefix sums. A moving maximum over legal predecessor cuts computes
each layer in linear time. With permutations enabled the solver
combines the best predecessor for each possible last worker.

Optional `slack_bps` in 0 through 10000 allows additional peak work
to improve locality or overlap. The allowed peak is the exact
minimum times `1 + slack_bps/10000`. The optimum is retained if
neither secondary measure improves lexicographically.

The `limits` object applies the following independent bounds.
Counts cover the whole study unless the scope says otherwise.

| Key | Default | Scope |
| --- | ---: | --- |
| `queries` | 8388608 | Training plus one holdout traversal per phase |
| `contexts` | 67108864 | Retained history events visited |
| `distinct` | 524288 | Different rows in one lookup |
| `bins` | 16384 | Grid intervals in one phase |
| `cells` | 1048576 | Grid points times dynamic programming layers in one phase |
| `routes` | 32768 | Source-owner pairs summed over phases |
| `steps` | 131072 | Scheduled optimizer updates |

For W workers, fixed order has W layers. Permutation search has
W × 2^(W−1) predecessor choices across the subset lattice.
The profiler keeps histograms on the grid, three per source and
eleven shared, each with one 64-bit counter per grid point. It also
uses bounded dictionaries of distinct IDs, the rankbench shuffle
cache and temporary query coordinates. These limits bound work and
cardinality. They are separate from rankbench's live array budgets.

## Checking measurements

`advice.measure(result)` expects a successful rankbench result for
the proposed study. Use `optimized=False` for the supplied baseline.
It checks the corpus, optimizer, full input settings, cursors, source
counts, training and validation filtering, requests, owner accesses,
read bytes, scan products, candidate slots and final charge bounds.
Measured work substitutes the observed traffic and read counts while
retaining the declared dense scan convention. The reported slack is
the difference from the owner's upper work bound in raw work units.
Timing and call counts come from the process-group report.

These checks cover a trusted local experiment. They do not make
a hand-edited report trustworthy, prove numerical equivalence of two
different training runs or guarantee that a cheaper modeled placement
will execute faster.

For a placement that fits on both sides, use the
[paired comparison](b2_distributed_rankcheck.md) to check exact
state, training and validation observations and compare the
recorded costs of independent local process runs.
