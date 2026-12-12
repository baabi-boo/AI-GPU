# Retire the paid second modeled tensor-memory lease

P245 is optional and compiled out by default. The full configuration observes
the distinct paid second stock allocation, the exact prior result authorization
and verified read, the separate actual C3 read-only and C2 WRITE-only revokes,
the typed close, and the paid P244 second host packet. Under those exact
identities an independent later command can fence one second allocation;
neither the earlier host packet nor that logical fence pays native deallocation.

The existing exclusive stock allocator first provides an actual ALLOC and
separate allocated QUERY for region 1, warp 2, 64 columns and 32 rows. The
retirement path accepts one DEALLOC after both prior local owners are closed
and raw debt is settled, then separately observes the actual next-edge reply and
a later independently accepted QUERY whose registered status is NOT_ALLOCED
with a zero region entry. The private lower typed payment precedes the
immutable public typed payment, held for eleven samples. Historical seen bits
cannot replace the current exact modeled empty observation. Clean settlement
can expose a reuse witness, but does not authorize or execute a third setup.

The mounted booked-fault control samples one exact retired P239 row request on
the actual DEALLOC edge. It is denied; the actual P239 diagnostic appears on the
next registered free reply. The separately accepted and paid empty QUERY still
precedes a successful lower stock 0/11 receipt; the public status is protocol
3/11, with no output frame or reuse witness. There was no lower stock diagnostic
in this mounted case. The stale first prepare cookie is separately rejected four
times while the exact current lease remains live. Older failed verification,
canceled compute and denied or unhealthy host outcomes cannot retire this lease.

Both independently linked lower-focused stock runs exercised true native
lease diagnostic masks 00, 01 and 11, distinct from the mounted upper control.
They retain the older 45-check stock proof, 60 focused lower-fault checks and
12 profile-specific diagnostic checks in each mode. The retirement owner
passed 366 four-state fixture checks, and the independent audit layout passed
170 C++ checks. Focused counts are not native product-compatibility counts.

## Exact replay

In a fresh configured RV64 `aigpu-b2-tile` build outside source, use the
pinned Verilator and Icarus/VVP. Run the two actual stock profiles (diagnostic
parameter 0 and 1) and the owner fixture. Then build the actual verify
model with close/host/retire compiled out, close with host/retire out using
the exact same-source verify ELF/build receipt, and full host with retire
out using the exact same-source close ELF/build receipt. Finally run the
retire target using that full host ELF and its independent build receipt.

```sh
make -C hw
make wave16-tmem-paid-lease-close W16_VERILATOR="$VERILATOR" W16_REGISTER_RETIRE_REQUEST_DIAGNOSTIC=0
make wave16-tmem-paid-lease-close W16_VERILATOR="$VERILATOR" W16_REGISTER_RETIRE_REQUEST_DIAGNOSTIC=1
make wave16-dxa-second-tmem-lease-retire-owner W16_IVERILOG="$IVERILOG" W16_VVP="$VVP"
make wave16-dxa-second-guarded-result-verify W16_VERILATOR="$VERILATOR"
make wave16-dxa-second-guarded-result-write-close W16_VERILATOR="$VERILATOR" \
  W16_P243_CLOSE_OFF_BINARY="$VERIFY_ELF" W16_P243_CLOSE_OFF_RECEIPT="$VERIFY_RECEIPT"
make wave16-dxa-second-paid-host-result W16_VERILATOR="$VERILATOR" \
  W16_P244_HOST_OFF_BINARY="$CLOSE_ELF" W16_P244_HOST_OFF_RECEIPT="$CLOSE_RECEIPT"
make wave16-dxa-second-tmem-lease-retire W16_VERILATOR="$VERILATOR" \
  W16_P245_RETIRE_OFF_BINARY="$HOST_ELF" W16_P245_RETIRE_OFF_RECEIPT="$HOST_RECEIPT"
```

The 16 named cases and 34 raw files preserve ordinary diagnostics,
`--binary-result`'s original 64 bytes, and the mutually exclusive
explicit `--framed-results` 200-byte two-record ABI. All 16 actual
RETIRE-OFF compatibility profiles (including the three predecessors) retained
113 typed cases and 340 raw files. The 17 actual native models bind 129
ordered RTL roles, 135 tool opens and ten strict build stages each.

No third boot, setup, import, compute, source-window closure, host packet,
extra PHY data operation, physical SRAM zeroization, or FPGA/silicon
qualification is claimed. Empty applies to the modeled allocator entry,
not to SRAM contents. Technical source: [`47b027a`](https://github.com/baabi-boo/AI-GPU/commit/47b027a7df19e5c4d685a2222e44f4d48acfbf7a). See [the exact machine
receipt](evidence/b2-wave-16/w16-dxa-cold-second-tmem-lease-retire.json).
