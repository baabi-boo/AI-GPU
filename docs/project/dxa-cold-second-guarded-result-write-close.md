# Close the second guarded WRITE-only window

P243 acts after the exact second P240 authorization, P241 WRITE, and
P242 clean, paid verification of 64 internal bytes on beat 13. The
native read-only revoke on client 3 has already paid separately.

The actual client 2 stock install identifies a WRITE-only window over
[0x340, 0x380), with tag 0xb5. The distinct native disable derives tag
0x88 from that install (XOR 0x3d) and pays status 1, REVOKED, with zero
reported disabled geometry/permissions. The public result holds for
eleven samples of backpressure. Masking the public grant or fencing
new requests alone does not constitute a native revoke.

The healthy close pays one new internal control acceptance and response
in 16 added modeled cycles. The separately
booked protocol-fault case pays the same native cleanup and one typed
status-2 diagnostic in 16 added modeled
cycles, with no undrained close or timeout. These are whole-run
cycle deltas, not a pin timestamp trace or hardware performance measurement.
No extra PHY data READ, WRITE, or completion and no new host packet
are attributed to either close. Periodic modeled maintenance is
counted separately. The original host packet is unchanged: the
successful file output contains only its 64 bytes; failed runs emit
no binary payload. The second allocation remains live.

Read and write media errors, stale verify tag, compute abort, retired
import tag, and bad CRC cannot acquire WRITE-close authority. The paid
read-media error still settles its distinct read-only revoke without
certifying internal bytes. Retired import retains its older undrained
obligation and is not evidence of close drain.

## Exact replay

In a clean out-of-tree RV64 `aigpu-b2-tile` configuration with pinned
tools, run:

```sh
make -C hw
make wave16-dxa-second-guarded-result-write-close-owner W16_IVERILOG=/path/to/iverilog W16_VVP=/path/to/vvp
make wave16-dxa-second-guarded-result-verify W16_VERILATOR=/path/to/verilator
# Retain the emitted native verify-only ELF and its sibling build receipt.
make wave16-dxa-second-guarded-result-write-close W16_VERILATOR=/path/to/verilator   W16_P243_CLOSE_OFF_BINARY="$VERIFY_ONLY_ELF"   W16_P243_CLOSE_OFF_RECEIPT="$VERIFY_ONLY_BUILD_RECEIPT"
```

The two isolated stock-backed controls have 422 and 111 checks.
The same-source compiled close-OFF ELF and runtime-disabled profile
have identical earlier receipts and stdout/stderr. The complete named
checker has 22 typed cases and 73 raw files, including three invalid
CLI controls and the exact `compile_disabled=1` terminal. Fourteen
compiled close-OFF profiles match the published P242 70 typed cases
and 222 raw files. The full strict product closure is 127 ordered
roles and 133 actual tool opens.

This is modeled local pre-silicon evidence. It neither produces a
second host result nor retires that allocation, erases the stored
beat, validates hardware, or authorizes another generation.

Technical source: [`eed7b00`](https://github.com/baabi-boo/AI-GPU/commit/eed7b003fca03e7aae1b64e17c84e737e4ee2b9b). See [the exact machine receipt](evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-write-close.json).
