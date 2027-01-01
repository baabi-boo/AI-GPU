# Checkpoint snapshots

`aigpu_ccl.checkpoint` supports branching a training history, inspecting
specific embedding rows and comparing two independent runs. These are
local operations on a trusted Linux host with the same storage
assumptions as [sharded recovery](b2_distributed_checkpoint.md).
They require NumPy and the runtime and CCL Python packages. No runtime
library, collective session or device is required to read an existing
vault. The [checkpoint suite](b2_distributed_checkpoint.md#run-the-checks)
exercises these operations against live checkpoints, including sparse
optimizer branches continued in different groups of CPython workers.

## Try it on the matrix example

Add this block inside the temporary directory in the
[matrix example](b2_distributed_checkpoint.md#run-the-checks).
The row query includes a duplicate. The final comparison traverses
column partitions although both stored revisions are row partitions.

```python
    point = vault.snapshot("start", generation=1)
    selected = {"weight": (131, 0, 131, 8)}
    estimate = point.estimate_rows(selected)
    found = point.rows(selected)
    assert estimate == found.cost and estimate.unique == 3
    np.testing.assert_array_equal(found["weight"], data["weight"][[131, 0, 131, 8]])

    planned = point.select()
    copied = point.branch(Path(tmp) / "trial")
    assert copied.selection == planned
    assert copied.vault.identity != vault.identity
    rule = cp.Rules(cp.Tolerance(relative=1e-5, ulps=2))
    check = point.compare(copied.tip, placement=columns, rules=rule)
    assert check.equal and check.passed
    print(estimate.bytes, estimate.decoded, planned.bytes, copied.frames, check.arrays)
```

On the 256 by 96 example, the query decoded 8,192 of 98,304 logical
bytes. Publication of the copy verified all 24 frames. Compression and
the number of bytes read can vary with the encoded files.

## Select and branch a revision

`vault.snapshot(revision=0, generation=None)` looks up a revision number
or label, using zero for the latest revision. The returned immutable
`Point` stores its exact catalog observation and revision metadata.
It holds no file descriptor or lock between calls. Each operation pins
the directory again and checks the device, inode, repository UUID,
catalog generation and revision record. A concurrent save or a change
of retention invalidates old points, even for entries that survived.
Select again to acknowledge a new generation. `point.inspect()` reads
the manifest. `point.verify()` decodes the selected revision in full.

`point.select(history=1, policy=None)` plans a copy of exactly that
many consecutive revisions finishing at the selected entry. The
default policy matches the source's current retention. Missing
history or insufficient retention fails before destination creation.
`Selection.files` counts owner files and manifests. `bytes` and
`headroom` refer to the retention quota only. Check disk space
separately, allowing for catalog, staging and filesystem overhead.

`point.branch(path, history=1, policy=None)` requires an absent target
outside the source vault, directly under an existing private directory.
It takes a shared source lock, creates a new empty vault, then takes
its exclusive lock with expected generation zero. Keep the target
name private until the call succeeds. Each payload is an independent
file. Modifications or eviction in one vault cannot remove a file
from the other. The writer fsyncs every file and rereads all manifests
and payloads, checking the decoded owner streams before replacing
the target catalog. The new repository has a fresh UUID and preserves
the original revision numbers, labels, timestamps, nonces and
publication generations. Its current generation is the publication
generation of its tip. This can predate the selected source catalog.

On success use `branch.tip` for the copied snapshot or `branch.vault`
for subsequent collective saves. The result also contains the
selection and one verification per copied revision. If an error
precedes publication, an empty target may remain with orphan files.
Inspect its catalog before collecting with the observed generation.
Initialization errors can also leave a directory without a catalog.
A post-rename directory fsync error raises `CommitUncertain`. Inspect
the target before retrying or cleaning up. The source is read-only
throughout.

## Read selected rows

Pass a nonempty mapping of storage field names to nonempty sequences
of zero-based first-axis coordinates to `point.rows`. A scalar has a
single row numbered zero. Use `point.inspect().schema.storage` to find
the stored fields, including optimizer history. Row order and
duplicates survive the read. For example, four rows of shape
`(11, 3)` produce an independent contiguous array of shape
`(4, 11, 3)`. Use `bits=True` for storage words, including optional
low-precision types on hosts without a numerical dtype for them.

Within each field the reader sorts unique row IDs, intersects them
with the owner boxes and joins contiguous source and destination
rows. It opens only owners with intersections and reads each selected
frame once, even when several requests touch it. Other bytes within
that frame contribute to decoded and stored traffic. Duplicate rows
copy locally. The result does not attest to unread frames. Use
`verify()` for a complete integrity check.

`point.estimate_rows(request)` reads the selected file indices and
reports the same `RowCost` as the eventual successful read at the
same point. Its `bytes` includes those indices and the stored frames,
excluding catalog and manifest. `copied` counts unique logical output
bytes, `duplicates` counts bytes repeated within each output, and
`logical` is their sum. `RowLimits` bounds the total requests and
unique row-owner intersections, by default 65,536 and 131,072.
The managed budget checks individual tensor limits and charges
the output arrays plus decoder scratch. These bounds apply to
logical buffers, excluding interpreter objects and index metadata.

## Compare independent runs

`reference.compare(other)` holds shared locks on both vaults and
requires matching logical schemas and optimizer definitions. The
stored owner counts, axis choices, mapping, compression and file names
may differ. By default the comparison visits one partition of the
right-hand layout at a time. An explicit `placement` partitions
the logical storage schema independently. Finer partitions can
lower peak memory while increasing repeated frame reads. The
`Diagnostics` result exposes both sides' per-partition `reads`,
their byte sum `io`, and the maximum charge `arrays` including both
local payloads and the larger of decoder and comparison scratch.
Like row gathering, this is a logical buffer budget, excluding
metadata. The earlier `Vault.compare` remains available for simple
bitwise comparisons within a catalog.

By default every bit counts, including NaN payloads and boolean storage
patterns. `Rules(default=None, fields=None, samples=4)` accepts
a default floating-point tolerance and per-field overrides. Set an
override to `None` to require exact bits. Integer and boolean fields
always require exact bits. An unknown override or explicit tolerance
for an integer or boolean field fails.

For a numerical rule `Tolerance(absolute, relative, ulps)`, a finite
component passes if either of the following conditions holds.

* The absolute error is at most `absolute + relative * abs(reference)`.
* The distance in representable steps is at most `ulps`.

All three allowances default to zero. The first two are nonnegative
finite binary64 values. The comparison uses their exact integer ratios
and integer counts of the format's least subnormal unit. A difference
larger than the maximum finite value can therefore still be classified
accurately. Complex components are checked separately. Representable
steps treat signed zeros as equal. Set `signed_zero=True` to reject
a change of zero sign unconditionally. Infinities must agree in sign
and value. By default even identical NaNs fail a numerical rule.
`equal_nan=True` accepts any two NaNs. The decoder handles E4M3FN's
finite upper exponent separately from E5M2 and wider IEEE formats.

`equal` reports bitwise equality and `passed` reports rule compliance.
Either can hold without the other. Each field reports changed bytes,
changed elements, failed components and failed elements. Samples
show the first failing component at the lowest failing coordinates
in global C order, independent of comparison placement. Up to 64
samples per field are supported. Sample words use unsigned hex.
Finite component extrema include tolerated changes. Relative error
excludes zero references, with a zero maximum if no nonzero reference
was available. `from_zero` counts finite nonzero results from zero.
`nonfinite` counts pairs with at least one nonfinite component.
Boolean and entirely nonfinite fields have no numerical extrema.
Integer fields have no ULP measure. The JSON report encodes fractions
as exact numerator and denominator integers.

## Offline command line

With the Python paths set as in the checkpoint suite, use an existing
source vault and a new sibling destination. The example selects the
source tip and copies two revisions including that tip.

```sh
python3 -B -m aigpu_ccl.checkpoint verify model
python3 -B -m aigpu_ccl.checkpoint plan model --history 2
python3 -B -m aigpu_ccl.checkpoint branch model trial --history 2
python3 -B -m aigpu_ccl.checkpoint compare model trial --owners 3
python3 -B -m aigpu_ccl.checkpoint compare model trial --numeric --relative 1e-5 --ulps 2
```

Use `--revision` or `--label` and optionally `--generation` for the
source. The other vault accepts corresponding `--other-` options.
The numerical flags require `--numeric`. Repeat `--exact FIELD` for
fields needing bitwise checks. Each successful command writes one JSON
document to standard output. A completed comparison with failures also
writes JSON and exits with status 3. Argument errors exit with 2 and
execution errors with 1.
