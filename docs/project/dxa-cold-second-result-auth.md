# Authorize a distinct second guarded destination

P240 installs permission, not data. The default-off path books one modeled
write-only guard window on client 2 for the fixed half-open span
[0x340, 0x380). It waits for paid original destination verification, native
revocation of [0x300, 0x340), and the original host report. It then uses
the exact 64-byte P239 stock TMEM load receipt, second live lease epoch
and prepare cookie, and descriptor. The native CFG with fresh tag 181
pays once; the typed authorization holds stable over 11 samples
of backpressure and reports the matching live window only after payment.

Replay from an out-of-tree RV64 `aigpu-b2-tile` build:

```sh
make -C hw
make wave16-dxa-second-result-auth-owner W16_IVERILOG=/path/to/iverilog W16_VVP=/path/to/vvp
make wave16-dxa-second-result-auth-window W16_IVERILOG=/path/to/iverilog W16_VVP=/path/to/vvp
make wave16-dxa-second-result-auth W16_VERILATOR=/path/to/verilator
```

The owner and actual modeled guard-window unit tests provide 77 and 25
four-state checks separately. The mounted healthy vector pays the new CFG
on the same prior readback's result data, yet total modeled HBM PHY traffic
stays at 34 reads and seven writes (41 paid). Only the original 64 bytes
are emitted to stdout. The pre-native cancellation, aliased retired tag
and bad CRC do not reach the new authorization. The retired-tag vector
retains its earlier undrained protocol outcome.

Eleven release compatibility profiles disable P240 authorization and
replay published P239's named result row and all ten older modes: 50
typed cases, 157 bytewise raw comparisons, four invalid CLI controls, and
the separate 987/968-cycle guard budget cases. The companion machine
receipt cites the exact R2 technical commit and published docs child.

No second-result data WRITE or HBM readback was performed, no second
host result was paid, and no mounted lower-fault drain or physical
hardware qualification was established. Field observations of the actual
window under isolated fault tests are not evidence of mounted fault handling.

Configured source: [`b81227b`](https://github.com/baabi-boo/AI-GPU/commit/b81227bccfa20c1617158fdcb03f70175474b875). See the
[machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-second-result-auth.json).
