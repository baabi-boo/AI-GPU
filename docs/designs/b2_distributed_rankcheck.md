# Check a change in owner placement against a baseline

[Rankcheck](../../sw/ccl/python/aigpu_ccl/rankcheck) executes a
[rankbench study](b2_distributed_rankbench.md) alongside the study
recommended by [rankplan](b2_distributed_rankplan.md). Both sides
use the same model, optimizer schedule, inputs and process counts.
Only table ownership can change. The experiment checks whether a
candidate preserves the training results and reports what changed
in communication, logical work and host time.

By default each side uses fresh local Linux processes, native CCL AF_UNIX
sessions, software boards, CPU arithmetic and a private checkpoint
vault. Pairs run sequentially. File cache and machine load can
affect timings. A successful check establishes equivalence for the
observations in this experiment. It does not predict hardware
performance or automatically deploy the candidate.

For [native scoring](b2_distributed_nativebench.md) the archive also
records paired owner profiles and digests of the user-space binaries
used for the selections. The offline audit checks those observations
without loading the native libraries.

## Reproduce a fresh comparison

Use the environment and release libraries in
[rankbench](b2_distributed_rankbench.md#reproduce). Run the test
suite and then a three-worker training group followed by a
two-worker recovery probe. Rank zero can store 150 rows and rank
one has double the nominal service rate. Both the baseline and the
candidate must fit the supplied policy.

```sh
python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/rankcheck" -v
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
  "workers": [[{"rows": 150}, {"rate": 2}, {}], null]
}
EOF
python3 -B -m aigpu_ccl.rankcheck plan train.json sessions.txt --policy policy.json > p.json
python3 -B -m aigpu_ccl.rankcheck run train.json sessions.txt candidate --policy policy.json > r.json
pinned=$(sha256sum candidate/summary.json | cut -f1 -d' ')
python3 -B -m aigpu_ccl.rankcheck audit candidate sessions.txt --expected "$pinned" > a.json
cmp a.json r.json

python3 -B - <<'PY'
import json
from pathlib import Path
from aigpu_ccl import rankcheck

plan = json.loads(Path("p.json").read_text())
assert plan == json.loads(Path("candidate/plan.json").read_text())
assert plan["advice"]["phases"][0]["changed"]
report = rankcheck.audit("candidate", "sessions.txt")
data = report.as_dict()
assert report.passed and data["pairs"][0]["checkpoints_equal"]
print(report.sha256, data["pairs"][0]["phases"])
print(data["statistics"]["all"]["metrics"]["wire_bytes"])
PY
```

The CLI returns 0 on agreement, 3 for a completed comparison with
a disagreement, 1 for execution or input errors and 2 for invalid
command syntax. A disagreement still yields a report.

## Launch protocol

Pass an optional JSON object of up to 64 KiB with `--protocol`,
or use a `rankcheck.Protocol` in Python. Unknown keys are errors.

| Setting | Default | Purpose |
| --- | ---: | --- |
| `pairs` | 1 | Measured pairs, 1 through 64 |
| `warmups` | 0 | Preliminary pairs, 0 through 16 |
| `first` | `baseline` | First arm of pair zero, either `baseline` or `proposed` |
| `epoch` | 1 | Initial positive 64-bit session epoch |
| `processes` | 1024 | Total worker launches |
| `updates` | 1048576 | Total training steps across launches |
| `checkpoint_bytes` | 8589934592 | Sum of retained manifests and owner files |
| `report_bytes` | 67108864 | All canonical archive JSON including the summary |
| `arrays` | 268435456 | Logical array budget for a checkpoint comparison partition |
| `partitions` | null | Optional 1 through 128 comparison partitions |
| `samples` | 4 | Differences reported per field, 0 through 64 |

The first arm alternates on every pair, including warmups. Each
phase of each arm has a distinct session epoch. The plan counts
both sides of all pairs against launch, step and checkpoint
budgets. It reserves each manifest's exact size, each owner's
uncompressed file bound and the stored bytes of a shared starting
revision in every branch. These are file payload limits. Catalog
metadata, filesystem overhead, temporary worker files and the
original source are separate. The preflight checks the required
comparison outputs. Actual frame intersections, staging arrays,
worker limits and JSON sizes are checked as the experiment runs.
The default comparison layout is that of the proposed checkpoint.
Changing comparison partitions affects diagnostics and reads only.

In Python use `rankcheck.plan(study, corpus, policy=policy,
protocol=protocol)` to inspect the advice and storage envelope.
Call `plan.execute(new_directory)` or use `rankcheck.run` for a
combined preflight and run. A new archive requires an existing
parent and an unused directory name.

## Start both arms at a saved update

For a [checkpoint](b2_distributed_checkpoint.md), specify
`--source`, `--generation` and the positive `--updates` already
completed. Optionally specify a retained `--revision`, otherwise
the tip is selected. Supply `--state` and `--answers` together to
require the exact prior boundary digests. The Python equivalent
is `rankcheck.Restart(vault.snapshot(revision, generation=generation),
updates, boundary)`. Pass this same value as `start` to both
planning and execution. A changed source generation or training
definition is an error.

Every arm branches only the pinned revision, retaining its
original generation and revision numbers. New publications follow
that entry. The source remains untouched. Allocate output outside
the source vault and keep its contents private and unchanged
until the experiment completes. A run consisting entirely of
recovery probes requires a starting revision.

## Interpret the evidence

* `plan.json` includes the expanded inputs, predicted workloads,
  start cursor and sequence of launches. Each arm has a uniquely
  named rankbench report and vault such as `000-baseline.json` and
  `000-baseline/`.
* `000-comparison.json` compares observed owner work with planned
  bounds and performs a logical, bitwise comparison of every
  retained revision. This includes the starting revision and
  optimizer fields. Layout, compression and source file names can
  differ. Diagnostics include changed bytes, sample coordinates,
  comparison reads and peak logical array charges.
* `summary.json` records the canonical file sizes and digests,
  per-arm costs and phase checks. Compare `state`, `answers`,
  `quality` and `steps` to localize differing optimizer bits,
  held-out rankings, evaluation reports or update observations.
  The training observations include a digest of each phase's
  ordered loss, clipping, rate, count and touched-row records.
  A mismatch has no tolerance. `matches` requires exact paired
  trajectories and checkpoint equality. `reproducible` compares
  each arm's trajectory against its first execution. Both include
  warmups and both must hold for `passed`.

Statistics exclude warmups. The `all` group pools measured pairs
and `first` separates the two launch orders when present. Each
metric includes the two raw distributions, the paired difference
(proposed minus baseline) and the paired ratio (proposed over
baseline). A zero baseline contributes to the difference and
`zero_baseline`, and is omitted from the ratio. The median uses
the midpoint of the central pair. MAD is the unscaled median
absolute deviation and p95 uses nearest rank. Exact fractions
preserve integral clocks, byte counts and modeled work ratios.

The `elapsed_ns` and `job_sum_ns` fields use rankbench host
timings and exclude rankcheck's own branch copy and comparisons.
Training and evaluation times sum the maximum worker wall times
for those operations across phases. Native time sums all workers'
collective-call times and can exceed wall time. Network metrics
include socket bytes, payload bytes, frames and agreed call counts.
Restore reads, decoded bytes and publications are separate from
comparison reads. Owner request bytes, logical read bytes,
weighted work and peak normalized ticks use the rankplan model.

## Review a completed experiment

Use `rankcheck.audit(directory, sessions, expected=report.sha256)`
with the original sequence file or sessions object. The digest is
of the canonical summary bytes, excluding the CLI's final newline.
Keep it separately. Audit recomputes both placements and the launch
schedule, checks the recorded file digests, process receipts,
restoration estimates and vault contents and redoes the checkpoint
comparisons and statistics. It needs no original source vault or
worker launch. Preserve every measured vault and its identity.
Editing or copying a vault into a new directory can invalidate
the record. These checks assume trusted local processes and files.
They cannot establish the truth of fabricated timings or recover
the original training trace from its digest.

The writer syncs and publishes the summary last. An exception
during execution can leave partial measurements, complete
checkpoints or an uncertain final publication. Inspect the path,
failed stage, completed launch slots and cause on
`rankcheck.Interrupted`. Audit any visible summary before using it.
If it is absent the experiment is incomplete. Keep any useful
vaults and choose a fresh directory for a new experiment.
