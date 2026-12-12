# Paired read-only windows for the second modeled source

P246 is optional and compiled out by default. Only the second leg of the
original two-slot source route traverses the two stock window adapters.
The first route is unchanged. Each real adapter paid a READ-only install
for the aligned `[0x240, 0x300)` source window before the second feeder
could accept one import. There is no runtime source WRITE permission.
The admitted data flow remains the original two-slot reader, not an added
Guard client, a new destination, or a direct fallback.

The mounted audit records the accepted full Guard-client tags per logical
slot separately from board PHY tokens and from CFG tags. The two slots
pay each owned Guard debt and the actual source feeder pays its own
last-byte and terminal with byte-exact compressed input. Native source
traffic is READ only and fully paid. The completed source route hands off
the same two CFG sockets, not the data route. The later healthy P245
retirement still independently pays actual DEALLOC, a separate empty QUERY,
and its lower and public reports before exposing the settled reuse witness.

Only then can both of the same stock source adapters pay their own
canonical disables. A held or unpaired response cannot count. The held
typed close pays before the separate closure acknowledgement. The close
and quiet tail had no new source data or PHY data payment. No later
third-generation command is wired or exercised.

In the existing modeled C3 result-read media error case, source input
succeeded but the later independent result read failed. It returned the
same device failure, no clean frame, no healthy TMEM retirement/reuse and
no source-disable receipt. The earlier grants are quarantined behind the
settled data fence, not claimed to have been physically revoked in that case.

## Exact replay

Use a fresh configured RV64 `aigpu-b2-tile` build outside source and the
pinned Verilator. Keep each preceding ELF and its own build receipt below
the fresh configured tree. Each following command consumes the exact
previous model, not a historical standalone or a bare disabled probe.

```sh
make -C hw
make wave16-dxa-second-guarded-result-verify W16_VERILATOR="$VERILATOR"
make wave16-dxa-second-guarded-result-write-close W16_VERILATOR="$VERILATOR" \
  W16_P243_CLOSE_OFF_BINARY="$VERIFY_ELF" W16_P243_CLOSE_OFF_RECEIPT="$VERIFY_RECEIPT"
make wave16-dxa-second-paid-host-result W16_VERILATOR="$VERILATOR" \
  W16_P244_HOST_OFF_BINARY="$CLOSE_ELF" W16_P244_HOST_OFF_RECEIPT="$CLOSE_RECEIPT"
make wave16-dxa-second-tmem-lease-retire W16_VERILATOR="$VERILATOR" \
  W16_P245_RETIRE_OFF_BINARY="$HOST_ELF" W16_P245_RETIRE_OFF_RECEIPT="$HOST_RECEIPT"
make wave16-dxa-second-source-windows W16_VERILATOR="$VERILATOR" \
  W16_P246_SOURCE_OFF_BINARY="$RETIRE_ELF" W16_P246_SOURCE_OFF_RECEIPT="$RETIRE_RECEIPT"
```

The named target used eight cases and 18 raw files, including the exact
compiled-off parser refusal and the existing result media error. Use
`--second-source-windows` with `--second-gzip-input` for the optional
full lifecycle. Ordinary first-only output is preserved, including the
64-byte `--binary-result` output. The explicit `--framed-results`
mode retains its original 200-byte two-record envelope. The 17 SOURCE-OFF
configurations matched their published predecessor in 129 typed cases and
374 raw files. Across all 18 actual native models, each used 133 ordered RTL
roles, 139 actual tool opens, and ten strict successful build stages.

This is pre-silicon simulation evidence, not physical SRAM zeroization,
FPGA measurement, foundry/silicon signoff, or qualification for Chipkill or
Bitcomp. It adds no third boot, setup, import, compute, or host packet.
Technical source: [`e915253`](https://github.com/baabi-boo/AI-GPU/commit/e915253a19d17d2c3ae45cb45a05502bb7ffe9b1). See the [exact machine receipt](evidence/b2-wave-16/w16-dxa-cold-second-source-windows.json).
