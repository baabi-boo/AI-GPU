# Checking ADR-007 history and LOC

Run from the Git worktree root with the [ledger](b2_program_ledger.json) and
its base commit available. A shallow clone can measure only comparisons whose
ancestry it can prove. If the base is missing, fetch the required history from
the authorized repository and rerun the same checks.

```sh
python3 -B ci/project/b2_program_tracker.py --verify --json
python3 -B ci/project/b2_wave_gates.py --precommit-audit --wave W16 --json
python3 -B ci/project/b2_wave_gates.py --render-pr-table --json
python3 -B ci/project/b2_wave_gates.py --check-frozen --json
```

The tracker measures committed changes only. It resolves the ledger base and
HEAD to full object IDs, checks ancestry and reports both IDs. The preview
also includes staged, unstaged and untracked files. Use a clean committed
snapshot for release totals. Review ownership warnings on the uncommitted
slice before staging a wave change. Use `--strict-wave-ownership` with
`--wave` for work confined to that wave's declared paths.

The existing counting policy floors each file's substantive additions minus
deletions at zero. Deleting a file does not subtract from another file's
count. Classification places `sim/common/` production code in the `simx`
bucket. That label alone establishes no processor execution or parity.
Renames expose both paths for ownership and frozen-file checks. The old path
contributes zero committed LOC, and the new path is measured at its own name.

Check the exit status before consuming JSON. Missing history, an unrelated
base, a failed per-file diff or an unavailable working-tree inventory causes
the affected command to exit nonzero with unavailable metrics represented by
`null`. An identical comparison with proven history can return a measured
zero. A precommit failure retains the independent pinned-file digest result.
The standalone digest check does not use Git history.

The regression tests create disposable local repositories, including a
depth-one clone. They exercise malformed and ambiguous refs, missing objects,
renames across protected paths, literal filenames and injected Git failures.

```sh
python3 -B -m unittest -v ci/project/test_b2_program_tracker.py ci/project/test_b2_wave_gates.py
```
