# Emit the separate paid second host result

The optional endpoint is compiled out by default. It observes the original
host payment, the clean paid second read and its actual C3 read-only revoke,
the separately paid C2 WRITE-only revoke, and the successful typed close.
Only that complete identity and a live second allocation can authorize one
second modeled host command. The first host pins and output remain distinct.

`--second-result-host` selects the second endpoint. `--binary-result` stays
first-only (64 bytes); ordinary nonbinary mode still emits diagnostics.
Only the separately explicit, mutually exclusive `--framed-results`
emits the successful 200-byte envelope, with diagnostics on stderr.
The optional `--audit-second-host-pins` exposes sampled/paid pin data
without changing either serializer.

- Header at byte 0: ASCII `DXARSLT1` (8 bytes), version u16 = 1,
  count u16 = 2, record size u32 = 92.
- Record headers at bytes 16 and 108: slot, descriptor, install tag,
  write/export tag, read/verify tag, close tag (all u8); reserved u16=0;
  epoch u32, prepare ID u32, destination u64, payload length u16=64,
  reserved u16=0. All multibyte scalars are little-endian.
- Payloads at bytes 44 and 136: exactly 64 bytes in each record. Slot 1 is
  original (destination 0x300; prepare/install/close zero because absent
  in original ABI); slot 2 is the distinct result (destination 0x340).

The second payload comes from the matching actual returned clean 576-bit
modeled codeword and independent signed I32 fixture. The two payloads differ.
A late fault still pays the already-held packet (eleven hold samples),
without a clean envelope. A stale host identity is unpaid; read/write
media errors, stale verify, compute cancellation, retired import, bad CRC
and the unhealthy but natively paid WRITE-close diagnostic cannot export.
No new PHY data transaction, additional old host packet, second lease
retirement, zeroization, physical hardware measurement, or third setup
is claimed.

## Exact native replay

Use a new configured RV64 `aigpu-b2-tile` build outside source. Run the
focused `wave16-dxa-second-paid-host-result-owner` target (603 owner and
220 framing checks). Build the same source first as `verify` with close
compiled out. Use its native ELF and receipt for the complete P243 close
target with host output compiled out. Reuse that close ELF and receipt
for P244 without translating an extra builder-only OFF model.

```sh
make -C hw
make wave16-dxa-second-paid-host-result-owner W16_IVERILOG=/path/to/iverilog W16_VVP=/path/to/vvp
make wave16-dxa-second-guarded-result-verify W16_VERILATOR=/path/to/verilator
make wave16-dxa-second-guarded-result-write-close W16_VERILATOR=/path/to/verilator \
  W16_P243_CLOSE_OFF_BINARY="$VERIFY_ELF" W16_P243_CLOSE_OFF_RECEIPT="$VERIFY_RECEIPT"
make wave16-dxa-second-paid-host-result W16_VERILATOR=/path/to/verilator \
  W16_P244_HOST_OFF_BINARY="$CLOSE_ELF" W16_P244_HOST_OFF_RECEIPT="$CLOSE_RECEIPT"
```

The named pair has 21 typed cases / 45 raw files; three legacy CLI
replays match exact compiled-OFF bytes. Fifteen actual host-OFF builds
retain published P243's 92 typed cases / 295 raw files. This includes
the verify/close chain and the other thirteen compatibility profiles.
All actual mounts bind 128 ordered roles, 134 tool opens and ten
strict build stages.

Technical source: [`19aae4c`](https://github.com/baabi-boo/AI-GPU/commit/19aae4c7b918008cd05824ef05067ce613ead6c8). See [the exact machine receipt](evidence/b2-wave-16/w16-dxa-cold-second-paid-host-result.json).
