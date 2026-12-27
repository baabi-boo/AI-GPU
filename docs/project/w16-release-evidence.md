# Check the integrity of a proposed Wave 16 evidence packet

Wave 16 remains in progress. The existing `b2_wave_gates.py --validate-evidence`
checks the historical summary schema. For a proposed W16 completion, use
the separate reader below to check the five ledger gates against the
candidate, a predeclared test population and an independent review.

A successful check establishes agreement between the files and the three
supplied digests. The reader does not run tests, interpret the contents
of arbitrary tool logs, authenticate a reviewer, approve a wave, modify
the ledger or grant publication authority. A reviewer must inspect the
actual transcripts and the suitability of the test plan. The
[program plan](b2-commercial-master-plan.md) and
[review policy](../review/code-review-policy.md) still apply, including
native verification, Beacon, applicable formal and parity evidence and
maintainer approval. A paired-tile demonstration alone cannot close W16.

## Run the reader

Start at a clean, complete checkout of the exact tested commit. Use a
separate absolute packet directory on Linux. Obtain the plan digest from
the agreed test plan, the summary digest from the submitted run and the
review digest from a trusted independent reviewer. Calculating all three
from an untrusted directory would let its author substitute all the files.

```sh
python3 -I -S -B ci/project/b2_release_evidence.py \
  --directory "${PACKET:?}" --revision "${TESTED_COMMIT:?}" \
  --plan-sha256 "${PLAN_PIN:?}" --summary-sha256 "${SUMMARY_PIN:?}" \
  --review-sha256 "${REVIEW_PIN:?}"
```

Supply each option exactly once. A repeated option is an invocation error
even if both values agree. Exit zero returns a JSON inventory, immutable
source IDs, the existing ledger status and explicit limits. A missing file
or invalid proof returns nonzero. A documentation-only child needs its
tested parent's clean checkout. The reader rejects short IDs, `HEAD`,
dirty files, hidden index entries and an unavailable or unrelated ADR-007
base. It reads the program ledger committed to the tested tree. There is
no ledger override.

## Build the packet in dependency order

All JSON files share exactly these identity fields in addition to the
fields specified below.

| Field | Required value |
| --- | --- |
| `schema_version` | Integer 1 |
| `wave_id` | `W16` |
| `source_commit`, `source_tree` | Full lowercase Git object IDs for the candidate and its tree |
| `ledger_sha256` | SHA-256 of the committed `docs/project/b2_program_ledger.json` bytes |

Use UTF-8 JSON with unique keys. Each digest covers the exact file
bytes, including any trailing newline. No self-referential digests are
needed. The four measured gates are `verilator_lint_clean`,
`rtlsim_unit_pass`, `sva_zero_failures` and `yosys_synth_clean`.

1. In `plan.json`, put the distinct author identifiers in `implementers`
   and a map of the four measured gates in `populations`. Author and reviewer
   IDs must identify people or agents. The reader rejects template markers
   such as `REPLACE_WITH_REVIEWER` and pending identities. Each gate maps
   named units, cases, assertions or synthesis tops to their planned,
   positive integer check counts. Declare the expected population before
   running. A count of zero, a missing member or a skipped case fails.
2. For each gate retain a UTF-8 transcript `<gate>.log` with no NULs and
   at least one printable non-whitespace character. If the tool uses a
   different encoding, retain the original bytes and digest alongside a
   lossless UTF-8 transcript. Include the identity fields in `<gate>.json`,
   along with `gate`, `plan_sha256`, the real argument list `argv`, absolute working
   directory `cwd`, nonempty `configuration`, `tool_sha256`, `log_sha256`,
   positive integer `elapsed_ns` and the observed `counts` map. It must
   match the entire planned population. The integers `exit_code`,
   `failures` and `skipped` must be zero. Logs can be up to 128 MiB each
   within the shared 512 MiB packet limit. Keep larger results outside
   the packet and preserve their original paths and hashes in the log.
3. Build `summary.json` from the W16 `build_wave_evidence` fields with
   the tested source, `status` of `complete` as the **proposed** status,
   `rtl_verified`, a named `reviewer`, UTC timestamp, text notes and
   empty `loc_metrics`. Keep metrics in the tracker and retain the
   existing physical flags and P01-A03 and P07–P11 blockers. Add the
   remaining identity fields and `plan_sha256`. Each measured gate entry
   requires `outcome` equal to `pass` and `record_sha256`. The
   `pro_rtl_review` entry has only the pass outcome. Its independent
   record must cover this exact proposed summary.
4. After review, retain the actual report as `review.md` and a separately
   supplied `review.json` with the identity fields, `gate` equal to
   `pro_rtl_review`, the matching independent `reviewer`, `tier` of
   `pro`, `independent` true, `decision` of `approved`, zero integer
   `unresolved_findings`, `report_sha256` and `summary_sha256`. Changing
   a measured record after review invalidates this chain of digests.
   The report must contain visible UTF-8 text. A lone placeholder such as
   `REPLACE_WITH_REVIEW`, `not_reviewed` or `Review pending.` fails.
   A review can still discuss other pending work.

JSON and review text files are limited to 2 MiB each. Keep packet files
as ordinary files with the listed names, outside any symlinked path.
Run `python3 -I -S -B ci/project/test_b2_release_evidence.py -v` for
synthetic integrity controls. They create disposable repositories and
supply no project evidence or approvals.
