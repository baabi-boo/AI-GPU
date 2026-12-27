# Replay a paid cold pair and run a signed matrix

Start with a **clean, complete Git checkout** on Linux. Put the build outside
the checkout. Use absolute paths without whitespace or symlinks, GNU Make,
G++, binutils, Perl, Git, CPython 3.12 with zlib, and the project's pinned
v3.0.2 Verilator 5.050 distribution. The replay checks the launcher, binary,
support files and version. Keep this installation at its original path.
Set `TOOLS` to the directory containing `verilator/bin/verilator`.

## Build and retain the evidence

Run this in Bash from the repository root. The inexpensive tests run before
the native builds. They check host arithmetic, malformed inputs, process
cleanup and replay controls. They do not supply any of the model results.

```sh
set -eu
SRC=$(pwd -P)
B=$(mktemp -d "$(dirname "$SRC")/cold-pair.XXXXXXXX")
VERILATOR="${TOOLS:?}/verilator/bin/verilator"
cd "$B"
"$SRC/configure" --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal --tooldir="$TOOLS"
make -j1 -C hw
make -j1 wave16-dxa-cold-build-test wave16-dxa-cold-pair-replay-test wave16-dxa-int8-gemm-test

replay() {
  make -j1 wave16-dxa-cold-pair-replay W16_VERILATOR="$VERILATOR" \
    W16_COLD_PROFILE=serial-extended W16_COLD_REPLAY_DIR="$B/evidence" \
    W16_COLD_THROUGH=P247 "$@"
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

`W16_COLD_THROUGH=P244` is sufficient for the [matrix client](../designs/dxa_int8_gemm.md).
P246 and P247 use the same framed result on success. Read the
[P246 contract](dxa-cold-second-source-windows.md) and
[P247 diagnostic and quarantine rules](dxa-cold-second-read-failure.md)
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

For the wider numerical and negative corpus, run
`make -j1 wave16-dxa-int8-gemm-qualify W16_DXA_MODEL="$ELF"`.
For the host-orchestrated integer network, use
`make -j1 wave16-dxa-int8-gemm-network W16_DXA_MODEL="$ELF"`.
Each target uses its own output directory.
