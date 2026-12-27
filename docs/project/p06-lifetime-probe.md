# Native lifetime report and pending reads

The [native lifetime workflow](../../.github/workflows/p06-native-lifetime.yml)
runs four managed SimX processes first. The pending probe then compiles two
separate programs against the live FP16 build. Keep both format builds and
the complete evidence directory in place until the probe finishes.

## Run against a fresh build

Start in the matching clean source checkout with CPython 3.12.14. Complete
the workflow's preparation step with the pinned tools and restored dependency
payloads. Keep the 15 GiB disk reserve and 4 GiB available memory requirement.
Set `P06_LIFETIME_ROOT` to that fresh external workspace. If a dedicated
compiler directory was selected, set `P06_HOST_BIN` to its absolute path for
both commands. Otherwise leave it unset.

```bash
set -euo pipefail
revision="$(git rev-parse --verify HEAD)"
host=()
if [[ -n "${P06_HOST_BIN:-}" ]]; then
  host=(--host-bin "$P06_HOST_BIN")
fi
python3 -B ci/project/p06_native_lifetime_execute.py run \
  --source-dir "$PWD" --tools-dir "$P06_LIFETIME_ROOT/tools" \
  --work-dir "$P06_LIFETIME_ROOT/work" \
  --output-dir "$P06_LIFETIME_ROOT/evidence/native-lifetime" \
  --expected-revision "$revision" "${host[@]}" \
  --jobs 2 --timeout-seconds 1800 --run-timeout-seconds 180 \
  2>&1 | tee "$P06_LIFETIME_ROOT/evidence/execution.log"

report="$P06_LIFETIME_ROOT/evidence/native-lifetime/report.json"
test -f "$report"
test -s "$report"
test ! -L "$report"
digest="$(sha256sum < "$report")"
python3 -B ci/project/p06_pending_probe.py \
  --source-dir "$PWD" --build-dir "$P06_LIFETIME_ROOT/work/simx-fp16" \
  --managed-report "$report" --lifetime-report-sha256 "${digest%% *}" \
  --output-dir "$P06_LIFETIME_ROOT/evidence/pending-probe" \
  --expected-revision "$revision" "${host[@]}" \
  2>&1 | tee "$P06_LIFETIME_ROOT/evidence/pending-probe.log"
```

Take the digest immediately after a successful, trusted producer invocation.
Hashing an arbitrary archive cannot establish its origin. The selected
revision, ordered process population, typed counts, original transcripts,
retained identities, current source and model products must agree. The probe
checks the retained members again around every command.

Inspect both reports. The managed population must pass four processes,
132 launches and 4,224 checked words. The pending probe must set both
`native_probe_passed` and `zero_mutation_rejected`. Its positive contexts must
observe outstanding reads that settle to zero. The forced-zero program must
exit 1 with `FAILED pending_reads native_probe: pending getter did not observe
an outstanding read`. A different failure invalidates the probe. These checks
leave dependency compilation provenance, complete counter qualification,
performance and phase acceptance unresolved.

## Why the intake is separate

In [run 49014490639](https://github.com/baabi-boo/AI-GPU/actions/runs/49014490639)
the 3,538,278-byte report had SHA-256
`3bac3c6a5176280fe7794acd07eef65891f4cb9b9b0ef07e69d55e4e6e78c979`.
Four process entries contributed 171,648 structural tokens, two variants
36,948, 1,696 retained files 20,352 and 1,522 retained sources 18,264.
The full document needed 260,276 tokens plus three for the reader wrapper.
The old probe stopped before any command.

The explicit lifetime path permits up to 300,000 tokens including the
wrapper, 16 MiB of report bytes and 4,096 retained members and logs totaling
up to 512 MiB. The generic 250,000-token reader and the separate
500,000-token fresh-dependency contract keep their original bounds. A
dependency receipt pin cannot select the ordinary lifetime path.

Run the host regressions from the source root. Their simulated processes
exercise admission and failure accounting. Native pending observations
require the live commands above.

```bash
python3 -B -m unittest discover -s ci/project -p 'test_p06_pending_probe*.py' -v
python3 -B -m unittest discover -s ci/project -p 'test_p06_managed_report_json_review.py' -v
python3 -B -m unittest discover -s ci/project -p 'test_p06_native_lifetime*.py' -v
python3 -B -m unittest discover -s ci/project -p 'test_p06_dependency_*replay*.py' -v
```
