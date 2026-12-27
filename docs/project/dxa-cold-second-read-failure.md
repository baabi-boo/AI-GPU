# Inspect a quarantined second result

P247 adds a separately paid failure receipt to the experimental file-fed
[guarded cold tile](dxa-guarded-cold-product-tile.md). The
[ownership contract](../designs/dxa_second_read_failure.md) lists the
retained permissions and the exact events that can issue a receipt.
Successful framed output remains the two-record, 200-byte host result.

## Focused checks

Use a clean source checkout, Python 3.12, a configured external RV64
`aigpu-b2-tile` build and absolute tool paths. The four-state runs use
Icarus and vvp. The native owner run uses Verilator 5.050 with assertions
enabled. The bounded proofs use Yosys 0.69 with built-in Slang, its
sibling `yosys-smtbmc` and Z3 4.13.3.

```sh
cd "$B"
make -j1 wave16-dxa-second-source-owners wave16-dxa-second-read-failure-owner \
  W16_VERILATOR="$VERILATOR" W16_IVERILOG="$IVERILOG" W16_VVP="$VVP"
make -j1 wave16-dxa-second-read-failure-formal W16_YOSYS="$YOSYS" W16_Z3="$Z3"
```

Each target creates a fresh output directory. Inspect `summary.json`
and the corresponding raw logs there. The source-window checks exercise
seven profiles including the real stock pair. A disposable mutant
exchanges the high bit of a disable tag. A separate failure-owner mutant
pays on VALID without READY. Each must trip its named scoreboard before
an intact rerun.

The failure bench uses seeds 1, 462, 398141 and 2147483647. Icarus
exercises X/Z inputs, bounded denial of lower responses, stable stalls,
aliases, stale generations, contradictory and late payments, reset and
a sealed tail. The stock C3 composition uses a real verifier and guarded
window with fixture source and lease witnesses and a driven Guard peer.
It injects duplicate errors, late successes and high-bit aliases at eight
boundaries from client payment through the sealed tail. An X or Z on
verification READY must hold the original error until payment.
The [formal monitor](../../hw/dv/hbm_de/formal_second_read_failure.sv)
checks 27 assertions at the public diagnostic boundary for 20 steps.
The only assumption is reset at the initial step. Its ten cover traces
include three stalled samples, a paid error with a concurrent fault,
a late completion, a denied CFG response, restoration after a transient
scope loss and collisions with real payments. The proof does not include
the entire tile, unbounded liveness or physical memory.

## Replay through P247

The `wave16-dxa-cold-pair-replay` target builds the stages in order.
The default last stage is P246. Choose an unused absolute child of the
configured directory and opt in to the sixth stage, P247.

```sh
cd "$B"
make -C hw
make -j1 wave16-dxa-cold-pair-replay W16_VERILATOR="$VERILATOR" \
  W16_COLD_REPLAY_DIR="$B/pair-proof" W16_COLD_THROUGH=P247
```

Repeat the same command to resume a verified prefix. Keep the printed
`state_sha256` independently as `STATE_SHA256`. Check all retained stages
without rebuilding or launching the models using the same profile.

```sh
make -j1 wave16-dxa-cold-pair-replay W16_VERILATOR="$VERILATOR" \
  W16_COLD_REPLAY_DIR="$B/pair-proof" W16_COLD_THROUGH=P247 \
  W16_COLD_VERIFY_ONLY=1 W16_COLD_STATE_SHA256="${STATE_SHA256:?}"
```

A change to the source, tools or configuration requires a fresh replay
directory. The strict profile allows 900 seconds for serial RTL object
compilation. To request 1,350 seconds for that step, add
`W16_COLD_PROFILE=serial-extended` to each replay invocation.

## Standalone file proof

Use the [ordered P242 through P246 qualification](dxa-cold-second-source-windows.md)
on the same clean configured RV64 `aigpu-b2-tile` tree, including the P246
file proof adjacent to its model. Keep the split objects, generated
metadata, inputs, raw outputs, logs and receipts. The enabled builder
takes the P246 flags plus `--second-read-failure`. It checks the original
133-role manifest and inserts one separately pinned owner before the top.
Set `SOURCE_RUN` to the directory containing the P246 model selected by the
[replay driver](dxa-cold-pair-replay.md) or printed by the standalone target.

```sh
# Use the parent directory of the exact verified P246 executable.
SOURCE_ELF="${SOURCE_RUN:?}/dxa-cold-kpair-sim"
SOURCE_RECEIPT="$SOURCE_RUN/build-receipt.json"
make -j1 wave16-dxa-second-read-failure W16_VERILATOR="$VERILATOR" \
  W16_P247_FAILURE_OFF_BINARY="$SOURCE_ELF" W16_P247_FAILURE_OFF_RECEIPT="$SOURCE_RECEIPT"
```

If the prefix used the explicit serial extension, pass
`W16_COLD_PROFILE=serial-extended` here too. The target prints the new
ELF path. Retain its parent directory as `ON` and verify the saved proof
without any further model launches.

```sh
python3 -I -S -B "$SRC/sim/common/dxa_cold_kpair/test_dxa_cold_kpair_second_read_failure.py" \
  --binary "$ON/dxa-cold-kpair-sim" --build-receipt "$ON/build-receipt.json" \
  --failure-off-binary "$SOURCE_ELF" --failure-off-build-receipt "$SOURCE_RECEIPT" \
  --output "$ON/file-proof" --verify-only
```

The [full checker](../../sim/common/dxa_cold_kpair/test_dxa_cold_kpair_second_read_failure.py)
uses 45 native launches, including ten startup controls. It compares
the unselected command against the independently compiled predecessor.
It also selects the diagnostic on a healthy pair, on an injected read
failure, with the diagnostic consumer denied and with an additional
protocol fault during each of two held responses. The
fixtures include the inherited pair, a new stored-block pair and a new
compressed pair. Every injected read follows the matching paid source,
CPU-checked result row and actual modeled C2 write. The checker requires
the C3 read at beat 13, its matching lane and token, zero error data,
native C3 revoke, verified status and retained source and lease state.

For the isolated file driver, the checker predicts the C3 token from
both gzip lengths. It counts requests on beats 9 and 11 at the two
different source offsets, boot traffic, the C2 write and the C3 read of beat 13.
A request and response with the same wrong token fail the check.

The checker also uses the fixed file medium's minimum response latency,
same-beat serialization, slot reuse and registered handoff to bound the
verification edge. Payments on different beats can arrive out of order.
It allows stalls while requiring the last byte to meet its recorded
deadline. Four in-memory controls per input pair change the generation,
slot, second admission or handoff in **both** inherited streams. Each
alteration must pass the differential comparison and fail the independent
file check for the intended reason. The receipt lists these under
`evidence.<pair>.rejected_file_mutations`. These checks add no model launches. They
supplement P246's general Guard checks for this specific file runner.

## Direct invocation

For a built enabled model and two supported gzip members, each decoding to
the fixture's 128-byte packed operands, use the following command.

```sh
"$ON/dxa-cold-kpair-sim" --framed-results --codec gzip \
  --second-gzip-input second.gz --second-source-windows --second-read-failure \
  --fail-second-result-read first.gz > result.bin 2> diagnostic.log
```

Expect exit 2, empty `result.bin` and a single
`DXA_COLD_KPAIR_SECOND_READ_FAILURE` line in `diagnostic.log`. The
additional `--second-read-failure-deny-control` flag keeps READY low,
so exit 1 accompanies an explicitly unpaid and timed-out terminal.
Removing the injection restores normal paired execution. Removing only
the report flag preserves the original read failure with no new record.
A direct run alone cannot establish the compiled-off comparison.

To test an additional fault, keep the injection and add one of
`--second-read-failure-collateral-control` or
`--second-read-failure-held-fault-control`. Each reoffers the paid
result-row command after the first stalled sample of the verification
or the diagnostic response, respectively. Each must produce exit 1,
empty stdout, one paid diagnostic with the original read status 5, no
timeout and a `DXA_COLD_KPAIR_SECOND_READ_FAILURE_FAULT` record.
The first case reports lost grant visibility in the diagnostic snapshot.
The second keeps the clean snapshot fixed and reports `late=1` in the
additional record. Neither case pays a physical write revoke.
