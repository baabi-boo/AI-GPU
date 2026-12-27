# Replay a paid cold pair and run a signed matrix

Start with a **clean, complete Git checkout** on Linux. Put the build outside
the checkout. Use absolute paths without whitespace or symlinks, GNU Make,
G++, binutils, Perl, Git, CPython 3.12 with zlib, and the project's pinned
v3.0.2 Verilator 5.050 distribution. The replay checks the launcher, binary,
support files and version. Keep this installation at its original path.
Set `TOOLS` to the directory containing `verilator/bin/verilator`.

## Configure once

Run this in Bash from the repository root. The inexpensive tests run before
the native builds. They check host arithmetic, malformed inputs, process
cleanup and replay controls. They do not supply any of the model results.

```sh
set -euo pipefail
SRC=$(pwd -P)
B=$(mktemp -d "$(dirname "$SRC")/cold-pair.XXXXXXXX")
VERILATOR="${TOOLS:?}/verilator/bin/verilator"
cd "$B"
"$SRC/configure" --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal --tooldir="$TOOLS"
make -j1 -C hw
make -j1 wave16-dxa-cold-build-test wave16-dxa-cold-pair-replay-test wave16-dxa-int8-gemm-test
```

Choose one of the following builds. For a first multiply, the single
development model avoids compiling six predecessor models. For release
evidence use the full replay. The two builds have separate outputs.

## Check declarations and feature wiring

This optional source check uses a Python environment with
`pyslang==12.3.0`. Point `SLANG_PYTHON` at its interpreter and use the
same fresh build directory. The other commands in this guide do not
need this package.

```sh
make -j1 wave16-dxa-cold-elaboration W16_ELAB_PYTHON="${SLANG_PYTHON:?}"
```

The check verifies the generated configuration and the ordered source
digests. It elaborates all 20 named profiles, from the P219 defaults
through P248. Each profile must select the expected feature set,
stock retirement diagnostic, close and failure owners, and register
placement in the active 4 × 4 arrays. One private copy must fail on the
original forward reference. A second must fail the placement check
when the INT8 output register is bypassed. See the separate
[arithmetic proof](../designs/dxa_registered_int8_dot.md) for the
eight-lane dot product, its inputs and its limits.

Expect two existing `ShiftCountOverflow` warnings per profile in
`VX_tcu_v2_mx_lza_norm.sv` at lines 114 and 156. The check prints these
and rejects other warnings. Verilator lint, native simulation and
synthesis are separate checks.

## Run one model with real smoke tests

This target needs Linux `flock` from util-linux. It builds a fresh P248
executable and runs the matrix smoke test against that exact build.

```sh
make -j1 wave16-dxa-int8-gemm-demo W16_VERILATOR="$VERILATOR" \
  W16_COLD_PROFILE=serial-extended | tee demo.log
ELF=$(sed -n 's/^DXA_INT8_DEMO model=\([^ ]*\) receipt=.*/\1/p' demo.log)
test -x "$ELF"
```

The last line identifies the reusable model and the smoke receipt.
Expect 23 model processes, including three direct controls and two
matrix trials that stop at an injected second read error. Both trials
must preserve the previous output. This command requires a matching
clean model, client and DV revision. It produces no predecessor or
SOURCE-OFF comparison. Continue with [the uneven example](#run-an-uneven-example)
using this `ELF`. Keep the whole run directory.

## Replay with predecessor evidence

```sh
replay() {
  make -j1 wave16-dxa-cold-pair-replay W16_VERILATOR="$VERILATOR" \
    W16_COLD_PROFILE=serial-extended W16_COLD_REPLAY_DIR="$B/evidence" \
    W16_COLD_THROUGH=P248 "$@"
}
replay
```

Allow several hours on one CPU for a complete build. Do not overlap
translations. The default `strict` profile limits translation to 230 seconds
and split compilation to 900 seconds. The explicit `serial-extended` profile
above raises only the latter limit to 1,350 seconds. The profile is part
of each build identity. Use a new directory for a different profile.

| End point | Added behavior | Required file checks |
| --- | --- | ---: |
| P242 | Read back the second result through Guard | 9 |
| P243 | Close the paid write window | 22 plus 3 startup controls |
| P244 | Offer and consume the second result in a 200-byte frame | 21 |
| P245 | Pay TMEM retirement and query empty | 16 |
| P246 (default) | Install and close two source windows on the healthy path | 8 |
| P247 (opt in) | Deliver a held failure report after a matching read error | 45 launches |
| P248 (opt in) | Revoke both source READ permissions after a paid failure | 50 launches |

`W16_COLD_THROUGH=P244` is sufficient for the [matrix client](../designs/dxa_int8_gemm.md).
P246 through P248 use the same framed result on success. Read the
[P246 contract](dxa-cold-second-source-windows.md),
[P247 quarantine rules](dxa-cold-second-read-failure.md) and
[P248 source revocation contract](dxa-cold-second-source-error-revoke.md)
before interpreting faults. The sequence does not cover the entire
historical SOURCE-OFF matrix, four-state tests or physical operation.

## Resume, verify and select the model

Keep the entire build directory, including thin archive members. Each
attempt has a unique directory, a Make log and, on success, one run with
the executable, build receipt, logs and file proof. An interruption can
leave partial output. Repeat `replay` from the same directory. The driver
rechecks every accepted predecessor before using it. It never selects the
most recently modified run. For a damaged P244 attempt, for example,
use `replay W16_COLD_REBUILD_FROM=P244` to rebuild that stage and its
requested descendants. Old attempts remain available for diagnosis.
Changed source, headers, configuration or tools require a new build root.

Save the `state_sha256` from the final `DXA_COLD_PAIR_VERIFIED` line
independently. Set `STATE_SHA256` to that value. The following command
rechecks the retained evidence and selects the verified model with zero
model launches. An independently held digest detects changes to the
state itself. Only run models from trusted builds.

```sh
replay W16_COLD_VERIFY_ONLY=1 W16_COLD_STATE_SHA256="${STATE_SHA256:?}" > verified.log
ELF=$(sed -n 's/^DXA_COLD_PAIR_VERIFIED .* model=\([^ ]*\) state=.*/\1/p' verified.log)
test -x "$ELF"
make -j1 wave16-dxa-int8-gemm
```

## Run an uneven example

```sh
./dxa-int8-gemm example --m 7 --k 19 --n 5 --seed 246 --dir input
./dxa-int8-gemm --model "$ELF" --m 7 --k 19 --n 5 --seed 246 \
  --a input/A.i8 --b input/B.i8 --out C.i32le --report evidence.json --trace-dir trace
./dxa-int8-gemm verify --m 7 --k 19 --n 5 --seed 246 \
  --a input/A.i8 --b input/B.i8 --out C.i32le
printf '%s  C.i32le\n' 46f1e491255eb50b85e97bdac40cb2604684a8c4742909e16e208b027d14698f | sha256sum -c -
```

Expect four separate two-job processes, eight useful tiles and 35 signed
INT32 results in 140 bytes. The host packs and zero pads the matrices,
combines the returned depth contributions and checks them independently.
The native model supplies each tile. This is an experimental Verilated
composition. It establishes no default dispatch, third job per reset,
full GPU integration, framework support or physical performance.

Exercise a failed read in the last pair with these same operands.

```sh
python3 -I -S -B "$SRC/hw/dv/hbm_de/test_dxa_int8_gemm.py" \
  --tool "$PWD/dxa-int8-gemm" --model "$ELF" --out refused \
  --inject-pair 4 --m 7 --k 19 --n 5 --seed 246 --a input/A.i8 --b input/B.i8
```

The checker exits zero only when it observes the expected rejection,
including exit 2 from the client and model, zero binary bytes from the
failed pair and preservation of a prior destination. See
`refused/receipt.json` and the per-pair traces. P248 must pay two
independent source revokes. The destination WRITE permission and TMEM
lease stay fenced. Joint reset is still required.

For the wider numerical and negative corpus, run
`make -j1 wave16-dxa-int8-gemm-qualify W16_DXA_MODEL="$ELF"`.
For the host-orchestrated integer network, use
`make -j1 wave16-dxa-int8-gemm-network W16_DXA_MODEL="$ELF"`.
Each target uses its own output directory.

## Compare the historical SOURCE-OFF matrix

For this **separate, opt-in** qualification, first complete P246 or later
above. Keep its `STATE_SHA256` and the same checkout, configured directory,
interpreter, profile and toolchain. The replay checks the original 35-byte
and 151-byte gzip members before translating. A Python/zlib combination
that changes the header fails this byte-exact comparison even if the
decoded operands are identical.

Allow several additional hours, several GiB for retained object files and
room for retries. Run one invocation at a time from the same `$B`.

```sh
source_off() {
  make -j1 wave16-dxa-cold-source-off W16_VERILATOR="$VERILATOR" \
    W16_COLD_PROFILE=serial-extended W16_COLD_REPLAY_DIR="$B/evidence" \
    W16_COLD_STATE_SHA256="${STATE_SHA256:?}" W16_COLD_OFF_DIR="$B/off" "$@"
}
source_off
```

The runner rechecks the accepted P242–P246 prefix and takes four OFF
models from it. The P246 ON proof stays separate. It builds thirteen
more configurations via their original named Make targets, from the
default P219 through P241, with the same source-window option compiled
out. A second journal retains successful and failed attempts. Every
model must have the exact ordered 133-role closure, 139 actual opens
and ten complete build steps. The checks cover the split compiler
transcript, generated units, object file identities, dependency records,
both thin archive inventories and the model paired with its own receipt.
The P227 and P228 budget controls are additional checks.

The comparison requires **17 distinct models, 129 typed cases and 374
raw files**. It compares every raw file to the SHA-256 in the original
named project evidence. Those documents publish full typed rows for 70
cases through P242. The runner compares those rows directly, relocating
the P242 run path only after the current argv has been checked. The
remaining 59 cases use the current P243–P245 checkers and original raw
file hashes. The historical digest records do not contain the original
executables or complete typed rows for those last three profiles.

Repeat `source_off` to resume. To rebuild a specific early stage and its
successors, pass e.g. `W16_COLD_REBUILD_FROM=P235`. Repair any damaged
paid prefix through the first command and retain its new independent
state digest before proceeding. After a successful comparison, keep
the printed `off_state_sha256` as `OFF_STATE_SHA256`. The following
audit uses no model launches.

```sh
source_off W16_COLD_VERIFY_ONLY=1 W16_COLD_OFF_STATE_SHA256="${OFF_STATE_SHA256:?}"
```

The final line identifies a content-addressed comparison receipt under
`$B/off`. Use its recorded head, tree and profile when citing results.
This is a new qualification procedure. It does not reproduce a historical
publication sign-off or imply a different wave status.
