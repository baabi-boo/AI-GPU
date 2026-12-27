# Check source revocation after a failed second read

The [P248 ownership contract](../designs/dxa_second_source_error_revoke.md)
describes an optional source-only cleanup after the
[P247 quarantine report](dxa-cold-second-read-failure.md). The original
device error remains visible. No path here publishes the second result
or grants reuse of the retained destination or TMEM lease.

## Focused checks

Use a clean source checkout and an external RV64 `aigpu-b2-tile` build.
Run the following from the configured build directory. Supply absolute
paths to Icarus, vvp, Verilator 5.050, Yosys 0.69 with Slang and its
sibling `yosys-smtbmc`, and Z3 4.13.3.

```sh
make -j1 wave16-dxa-second-source-error-revoke-owner \
  W16_IVERILOG="$IVERILOG" W16_VVP="$VVP" W16_VERILATOR="$VERILATOR"
make -j1 wave16-dxa-second-source-error-revoke-formal \
  W16_YOSYS="$YOSYS" W16_Z3="$Z3"
```

The four-state tests cover adversarial heads, partial debt, blocked
responses, unknown control signals and joint reset. The stock tests
connect the two actual source windows and the two-slot feeder. They
probe both READ and WRITE access after revocation. Private mutations
exercise a shortened quiet interval, consumption on VALID alone and
loss of a fault on the final payment.

The native Verilator run first repeats the stock cases. A second build
adds the P239 result-row owner, the P242 verifier and a third stock
window. It checks a held row load and typed row payment before C3. It
replays the retired command on the first claim, before disable issue,
on simultaneous or staggered final payments, during a held response and
after sealing. The store receipt, TMEM load return, C2 write receipt and
Guard fabric responses are test inputs. The full tile simulation below exercises
the complete computation and data path.

The bounded proof uses a fixed two-beat source and C3 event prefix.
It checks both real owners, independent request and response stalls,
late observer faults and duplicate returns for 102 steps. Inspect the
named properties, reached covers, retained VCDs and synthesis logs in
the reported directory. Finite stalls and bounded proofs supply no
unbounded liveness or timing guarantee.

## Full tile replay

In the configured build directory set `B` to the absolute build path.
Use a fresh output directory for a new source, configuration or toolset.

```sh
make -j1 wave16-dxa-cold-pair-replay W16_VERILATOR="$VERILATOR" \
  W16_COLD_REPLAY_DIR="$B/revoke-proof" W16_COLD_THROUGH=P248
```

Retain the detached digest printed by the completed replay in
`STATE_SHA256`. Recheck the retained chain without launching models.

```sh
make -j1 wave16-dxa-cold-pair-replay W16_VERILATOR="$VERILATOR" \
  W16_COLD_REPLAY_DIR="$B/revoke-proof" W16_COLD_THROUGH=P248 \
  W16_COLD_VERIFY_ONLY=1 W16_COLD_STATE_SHA256="${STATE_SHA256:?}"
```

Use `W16_COLD_PROFILE=serial-extended` consistently on every command
if the serial model compilation needs the optional extended timeout.
The default strict profile remains available.

For a standalone P248 run first obtain the complete P247 proof on the
same clean source, configuration, profile and tools. Preserve all earlier
models, receipts, generated dependencies, logs and raw evidence.
Set `FAILURE_RUN` to the directory containing the verified P247 executable.

```sh
make -j1 wave16-dxa-second-source-error-revoke W16_VERILATOR="$VERILATOR" \
  W16_P248_REVOKE_OFF_BINARY="${FAILURE_RUN:?}/dxa-cold-kpair-sim" \
  W16_P248_REVOKE_OFF_RECEIPT="$FAILURE_RUN/build-receipt.json"
```

The builder uses the same ordered 134 RTL roles as P247. It adds
`--second-source-error-revoke`, top parameter
`ENABLE_SECOND_SOURCE_ERROR_REVOKE`, host definition
`AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE` and the enabled receipt field
`second_source_error_revoke`. The file checker first revalidates P247.
For each of three input pairs it reruns four P247 variants on both the
old build and the new build with revocation unselected. These cover
healthy framed execution, the original media error, a paid diagnosis
and a withheld diagnosis. All stdout and stderr bytes must agree.
P247-only predecessor cases remain in that predecessor's qualification.

Six selected cases per pair exercise a healthy result, paid cleanup,
each withheld CFG response, a withheld typed receipt and a compact paid
trace. Two additional result-row replays and six startup refusals bring
the total to 50 simulator invocations and six input files. A retained
check reconstructs the same inventory without executing a simulator.
A direct run alone cannot qualify the file-proof chain.

## Direct control and interpretation

Set `REVOKE_ELF` to the verified P248 executable, and `FIRST` and
`SECOND` to the two gzip input files. This injected fault must emit no
payload and return exit status 2 when the source cleanup succeeds.
Remove `--fail-second-result-read` for the healthy 200-byte frame.

```sh
"$REVOKE_ELF" --framed-results --codec gzip --second-gzip-input "$SECOND" \
  --second-source-windows --second-read-failure --second-source-error-revoke \
  --fail-second-result-read "$FIRST"
```

The first `SECOND_READ_FAILURE` reports installed mask 3 and revoked mask
0. The later `SECOND_SOURCE_ERROR_REVOKE` records the separate transfer.
The `SECOND_SOURCE_CFG` rows carry the per-slot native requests and
responses. A `SECOND_SOURCE` raw revoked mask of 3 still requires zero
ordinary close command, payment, ACK and closed flag. The aggregate
report counter includes a paid cleanup response. No second host payload
is delivered.

Let C be the accepted cleanup command edge, 65 cycles after the paid
P247 report. Both disables are taken at C+1. The default driver pays
slot 1 at C+4 and slot 0 at C+7. The typed response appears at C+8.
After 11 held samples it pays at C+19. The driver then observes 64 quiet
samples. The driver adds these stalls to test backpressure. The delays
do not measure device latency.

Use one optional control before the final input argument with error
injection enabled. Each diagnostic control returns exit status 1 and
must leave stdout empty.

| Option | Required observation |
| --- | --- |
| `--second-source-error-deny-cfg0-control` | Hold slot 0 for 128 samples. Owed mask 1, revoked mask 2, no typed offer. |
| `--second-source-error-deny-cfg1-control` | Hold slot 1 for 128 samples. Owed mask 2, revoked mask 1, no typed offer. |
| `--second-source-error-deny-report-control` | Both slots paid. Hold the typed response for 128 samples without payment. |
| `--second-source-error-final-fault-control` | Replay the retired row at C+7. Both payments stand and the snapshot records cleanup failure. |
| `--second-source-error-held-fault-control` | Replay at C+9. Preserve the already offered packet and raise the independent sticky fault. |

With a blocked native response, `offer_cycle=0` means no typed snapshot
exists. The identity comes from the paid P247 report and actual source
commands. Live masks describe the debt. With a replay, inspect the
original failure, the separate `SECOND_READ_FAILURE_FAULT` row, both
cleanup fault indicators and the actual CFG trace together.
