# Run a ranking experiment across local worker changes

`aigpu_ccl.rankbench` launches the [next-item ranker](b2_distributed_ranker.md)
in independent Python processes. Each process owns one rank, one
software board and its portion of the training table. Every group
reads the same corpus. A group saves a [direct checkpoint](b2_distributed_checkpoint.md)
and shuts down before the next group starts. The next group can use
a new row layout, rank count or both.

The default experiment exercises local AF_UNIX collectives, optimizer and
retrieval arithmetic on the CPU, sealed software-board allocations
and Linux file storage. Run only with trusted workers and a private
local directory. The reported times include host work. They cannot
predict timing on a physical accelerator or a network.

For an optional compiled host or RV64 SimX owner, see
[native scoring across restarts](b2_distributed_nativebench.md).
Each phase can select a backend and verification policy separately.

## Reproduce

From a configured Linux build directory, set `SRC` to the checkout.
Use Python 3.10 or newer, NumPy and the
[local process prerequisites](b2_distributed.md#build-and-check).
The two native libraries are explicit dependencies of a live run.

```sh
make -j1 -C sw/ccl/capi DISTRIBUTED=1
make -j1 -C sw/runtime_b2/drm_api
export AIGPU_CCL_LIBRARY="$PWD/sw/ccl/capi/obj/release-dist/libaigpu_ccl_dist.so"
export AIGPU_DRM_LIB="$PWD/sw/runtime_b2/drm_api/obj/release/libaigpu_drm.so"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export PYTHONPATH="$SRC/sw/ccl/python:$SRC/sw/runtime_b2/python:$PYTHONPATH"
python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/rankbench" -v
```

The example performs four updates. The first group trains for one
complete epoch. The next has an idle table owner in the checkpoint
leader's group. A final single worker verifies the result without
writing another revision. The Python call then continues the schedule
at the last verified update.

```sh
work=$(mktemp -d)
cd "$work"
cat > sessions.txt <<'EOF'
1 4 3 8 2
2 3 4 9
99 299 1 5
9 9 1 1
EOF
cat > study.json <<'EOF'
{
  "model": {"rows": 300, "width": 13, "dtype": "float16", "initial_seed": 3, "padding": 0},
  "objective": {"batch_size": 3, "negatives": 4, "seed": 9, "context": {"width": 3, "decay": 0.8}},
  "optimizer": {"name": "AdamW", "clip": 0.02, "rate": 0.1, "method": {"amsgrad": true}},
  "phases": [
    {"workers": 2, "updates": 3},
    {"workers": 3, "updates": 1, "leader": 2, "lengths": [41, 0, 259], "permutation": [1, 2, 0]},
    {"workers": 1, "updates": 0}
  ],
  "encoding": {"frame": 4096},
  "cutoffs": [1, 3, 8]
}
EOF
python3 -B -m aigpu_ccl.rankbench plan study.json sessions.txt > plan.json
python3 -B -m aigpu_ccl.rankbench run study.json sessions.txt output --retain 1 > report.json
python3 -B -m aigpu_ccl.rankbench inspect output --audit
python3 -B - <<'PY'
from pathlib import Path
import json

from aigpu_ccl import checkpoint, rankbench

report = json.loads(Path("report.json").read_text())
assert json.loads(Path("plan.json").read_text()) == report["plan"]
one, two, probe = report["phases"]
assert one["after"]["boundary"] == two["before"]["boundary"]
assert two["after"]["boundary"] == probe["before"]["boundary"]
print(report["summary"])

study = rankbench.load("study.json")
corpus = rankbench.sessions(study, "sessions.txt")
tip = report["cursor"]
result = rankbench.resume(
    study, corpus, checkpoint.Vault("output"),
    updates=tip["updates"], generation=tip["generation"],
    boundary=rankbench.Boundary(**tip["boundary"]), epoch=10)
print(result.revision, result.updates)
PY
```

The first report has twelve training targets and two publications.
The second run ends at revision 4, update 8. With `--retain 1`, only
the most recent revision remains in the catalog. Review the private
directory named by `$work` after the run.

## Describe a workload

Each ASCII input line contains one nonempty chronological sequence of
decimal item IDs separated by whitespace. IDs have up to ten digits
and lie in the half-open range from zero to `model.rows`. One session
uses at most 1 MiB of text, including its line ending. Empty lines,
padding events and sessions shorter than the requested history plus
holdout are invalid. Keep at least one training example overall.
A training example predicts the item immediately after a prefix.
Every session contributes its final `holdout` targets to validation.

JSON settings use strict member names. Duplicate members, non-finite
numbers and unknown controls are rejected. The compact expanded settings
and the supplied document each have a 256 KiB cap. Use `rankbench.serialize`
to save a fully specified recipe or `rankbench.parse` to read one in
memory. The following table gives the main controls.

| Field | Meaning |
|---|---|
| `model` | Required `rows` and `width`. Optional `padding` excludes a catalog row. The default `minimum` and `holdout` are both 1. |
| `model.dtype` | One of `float32`, `float16`, `bfloat16`, `float8_e4m3fn`, `float8_e5m2`. The latter two need `ml_dtypes`. Masters remain FP32. |
| `model.initial_seed`, `model.radius` | Uniform initialization only for a fresh table. Resuming restores master bits directly. |
| `objective` | [Ranker options](../../sw/ccl/python/aigpu_ccl/ranker/settings.py) with optional `context` settings `width`, `decay`, `exclude_seen`. The optional `seed` controls epoch permutations. |
| `optimizer` | Select `name` from `AdaGrad`, `AdamW`, `Lion`, `SGD`. Put method-specific options under `method`. The shared policy accepts `rate`, `clip`, `decay`, `max_norm` and a `schedule` with `warmup`, `end`, `floor`. |
| `cutoffs` | Up to 32 strictly increasing positive depths. Default [1]. The greatest depth controls retained prediction bits. |
| `capacity`, `block_rows` | Global query count per validation batch and row count per retrieval tile. Defaults 128 and 512. |
| `encoding` | Frame bytes and compression level for each newly written owner file. Default `frame` 262144, `level` 1. |
| `phases` | Required ordered list of 1–128 independent groups. Each specifies `workers` from 1 to 128 and `updates` from 0 to 65536. |
| `limits` | Separate logical arrays, corpus and shuffle budgets, software-board pages and socket deadlines. |

A phase uses a balanced row split unless `lengths` supplies the
consecutive interval lengths. They must add to the catalog size.
The optional `permutation` assigns old interval `permutation[i]` to
new rank i. An empty owner still contributes queries and can own the
optimizer control record. The `leader` rank defaults to zero and holds
the vault lock. It needs no table rows. A phase with zero updates
validates an existing revision, so a fresh run must start by training.

`plan` computes source assignments, whole-owner storage, simultaneous
page demand for old and new states, epoch progress, per-owner search
product bounds and checkpoint frame counts. Add `--updates N` to plan
from update N. The planner opens no board or session. It checks fixed
budgets. Data-dependent routing, exclusion volume, sparse update
scratch, activation of numerical votes and packet admission still
need a live run.

The three byte caps `corpus_bytes`, `shuffle_bytes` and `arrays` each
default to 256 MiB. They limit the compact corpus, shuffle construction
and per-operation logical arrays respectively. Allow additional memory
for startup snapshots, Python objects, native I/O and temporary files.
`system_bytes` reserves up to the full 64 MiB system region on each
software board. The process launcher also needs sufficient file
descriptors and memory for the chosen worker count. `socket_bytes`
defaults to zero for kernel buffer sizing. `call_ms` defaults to 30000
per collective. `phase_ms` defaults to 300000 for the parent job wait.
Neither sets a deadline for parent-side planning or local filesystem
locks. `--epoch` selects the first group's positive session ID. Each
subsequent group increments it once.

## Continuity and recovery

Before training, each group validates the state and scores its held-out
prefixes. Training groups repeat both operations at their final update.
The state observation includes every rounded table bit, the optimizer's
FP32 master and statistics, per-row visit and last-update counters and
the control bytes. The prediction observation covers all held-out IDs
and binary64 scores in chronological order, including unused suffixes.
The recipe identity binds the corpus, split, shuffling and optimizer
definition. Storage ownership is independent of that identity.

Each observation uses a streaming SHA-256 digest of field descriptions
and the hashes of logical 8192-byte blocks. Aligned whole blocks travel
as digests. Workers exchange the original bytes of partial blocks as
bounded control records. A small field can travel entirely this way.
This is a consistency check between trusted processes. It provides
no authenticity guarantees. Calls for verification are reported
separately from learning and evaluation. A successful transition requires
identical observations on the two sides of each restart before another
update can begin. Arithmetic across different partitions can round
differently on *new* updates.

`run` creates an exclusive vault. `--retain` and `--bytes` control
revision count and total retained file bytes. To continue an existing
job from the command line, use `resume CONFIG SESSIONS VAULT --updates N
--generation G`. Supply both `--state` and `--answers` from a previous
report's `cursor.boundary` for a full comparison with that report.
The depth must then match. With no previous observation, the first
phase checks the checkpoint and its recipe and establishes new
observations. An update count of zero is permitted only if no revision
has been published.

A rejected update, worker failure or missed deadline aborts the
group. The launcher reaps all direct children. A failure can occur
after publication, including during verification. Check `inspect VAULT
--audit` and the revision label from `Study.trainer(corpus).label(N)`
before resuming. The catalog generation is the concurrency guard.
Use [explicit orphan collection](b2_distributed_checkpoint.md) to
reclaim unpublished candidates when appropriate. This runner never
deletes a live vault or retries a failed update.

## Read the report

Every successful command emits one JSON document on standard output.
A run includes the expanded study, deterministic plan, measured phases,
summary and resume cursor. Each phase checks the worker IDs against
the process exit report, checks contiguous native call receipts, compares
predicted frame reads with observed selections and verifies a complete,
disjoint assignment of checkpoint files to audit workers.

- `wire_bytes` counts all socket bytes sent once, including framing,
  agreement and diagnostic records. Total receives must match.
  `data_payload` counts only tensor data message bodies.
- Each operation reports summed native call times and the distribution
  of owner wall totals. Per-worker operation records show per-invocation
  nearest-rank p50 and p95 wall times. Calls overlap across owners.
  The phase `elapsed_ns` is the launcher's observed job duration.
  The summary timer covers staging through the last accepted report.
- `training.mean_loss` weights batch means by actual target counts.
  `owner_activity` separates source demand, selected negatives, owner
  fetches and full scan bounds. `quality` includes the overall cohort
  and separate new and repeated targets.
- `files` records selected input frames, owner index and payload bytes,
  extra decoded bytes due to partial reads, publication bytes including
  the manifest and any deferred cleanup count. Parent preflight reads,
  the catalog, re-verification, filesystem caching and durable-write
  overhead are outside these transfer counts.
