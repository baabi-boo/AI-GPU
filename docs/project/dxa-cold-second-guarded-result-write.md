# Write the guarded second result beat

After the distinct P239 stock-TMEM row payment and P240 write-only
authorization, P241 sends a single modeled WRITE at physical beat 13
(byte address 0x340). The admitted request is qualified by the exact lease,
prepare ID, descriptor, row, and new data tag 98. The owner books the full
64-byte row. The optional pin audit samples actual accepted lower lane,
bank, row and column and all 576 encoded write bits; an independent signed
I32 and Hamming(72,64) reference checks the result.

In an out-of-tree RV64 `aigpu-b2-tile` build:

```sh
make -C hw
make wave16-dxa-second-guarded-result-write-owner W16_IVERILOG=/path/to/iverilog W16_VVP=/path/to/vvp
make wave16-dxa-second-guarded-result-write W16_VERILATOR=/path/to/verilator
```

The 133 four-state checks are an isolated owner/stock-window control.
The mounted file replay adds seven independent cases:

- **Fresh:** one committed second write and a paid exact terminal after
  11 held samples. Total modeled media traffic is 34 reads / eight
  committed writes / 42 paid; no new scoped second READ.
- **Modeled media error:** the distinct second write presents the same
  physical codeword and pays native MEDIA_ERROR (status 5). It does not
  commit; the original counted write total remains seven.
- **Fault before the offer:** an accepted public command drains with a
  typed protocol report and no second PHY write.
- **Fault after actual PHY acceptance:** the physical second write still
  commits, but the accepted command pays a typed protocol failure rather
  than a success. Neither of these two scoped faults leaves debt or times
  out.
- **Pre-native abort, retired-tag and bad CRC:** none launches a second
  WRITE. The inherited retired tag still has the existing undrained
  debt and is not counted as a protocol drain.

Successful audited and ordinary runs emit exactly the original 64-byte
first result; the ordinary diagnostics omit the pin-audit line. All six
non-success case stdout streams are empty. The twelve separate write-OFF
profiles reproduce the actual published P240 named and eleven older
profiles: 54 typed cases, 170 raw files, four invalid CLI controls, and
both mounted 987/968-cycle budget terminals.

This is a modeled media write, not a second HBM readback/verification,
second host result, revoke of the second grant, allocation retirement,
or measured physical hardware.

Configured source: [`f172b38`](https://github.com/baabi-boo/AI-GPU/commit/f172b388067dc312e0cb8f5d75bb5013f613d04c). See [the exact machine receipt](evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-write.json).
