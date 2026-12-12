# Verify one guarded second result READ

P242 keeps the P241 write receipt and write-only grant distinct from the
new guarded read on client 3. It installs a native read-only permission
over [0x340, 0x380), exact tag 21, then pays one modeled READ on this
window, beat 13. The actual returned lane/bank/row/column and token match
the booked read. Its complete 576-bit modeled codeword agrees with the
independent signed I32 and Hamming reference; 64 internal data bytes are
certified. The native read-only revoke pays with tag 117 and status 1,
without revoking the separate second WRITE permission. The typed result
holds through eleven samples of backpressure.

A separate actual modeled MEDIA_ERROR (status 5) pays the read and the
read-only revoke but certifies zero bytes. The prior second WRITE remains
committed. Write media error, stale verify tag, abort, retired import
and bad CRC do not read or revoke this second window. Retired import
retains the earlier undrained obligation and is not evidence of drain.

In an out-of-tree RV64 `aigpu-b2-tile` build:

```sh
make -C hw
make wave16-dxa-second-guarded-result-verify-owner W16_IVERILOG=/path/to/iverilog W16_VVP=/path/to/vvp
make wave16-dxa-second-guarded-result-verify W16_VERILATOR=/path/to/verilator
make wave16-dxa-second-guarded-result-write W16_VERILATOR=/path/to/verilator
```

The isolated owner, handoff, stock-window, and modeled media checks
are respectively 98, 90, 102, and 84. The mounted named executable
has nine typed cases and 28 raw files. Its supplemental checker reuses
the separately compiled **same candidate** WRITE / verify-OFF executable
from the actual compatibility matrix. It replays ten cases and 31 raw
files and proves byte identity between runtime disable and compile
disable without a new model build. Thirteen actual OFF profiles match
published P241's 61 typed cases and 194 raw files; four invalid CLI
controls and both 987/968-cycle budgets are separately checked.

Only the original first 64-byte result reaches stdout. The ordinary CLI
omits optional PHY audit lines. This does not deliver a second host result,
revoke the second WRITE grant, retire the second allocation, or qualify
physical hardware.

Configured source: [`28351f0`](https://github.com/baabi-boo/AI-GPU/commit/28351f0a365a67365af34b20340e0bf7ee63de3c). See [the exact machine receipt](evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-verify.json).
