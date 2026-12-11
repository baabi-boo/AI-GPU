# Stock readback of the second computed result row

The opt-in path reads one complete 64-byte row from stock tensor memory
at warp 2, row 4, column 0 after a paid, origin-qualified P238 result store.
The separate read command uses a fresh tag and the exact live epoch,
prepare identity and descriptor. The mounted replay checks the returned
bytes against both the earlier store and independent signed I32 arithmetic.
The actual stock load pays once; its terminal holds unchanged for 11
backpressure samples.

In an out-of-tree RV64 `aigpu-b2-tile` build:

```sh
make -C hw
make wave16-dxa-second-result-readback-owner W16_IVERILOG=/path/to/iverilog W16_VVP=/path/to/vvp
make wave16-dxa-second-writeback-terminal
make wave16-dxa-second-result-readback W16_VERILATOR=/path/to/verilator
```

An exact pre-native abort pays without the second store or subsequent
result-row load. The retired-tag and CRC rejection vectors issue no
result-row load. The 118-check four-state admission/retirement leaf
covers malformed and late inputs separately; the C++17 writeback
classifier covers encoded failure shapes separately. These do not
establish mounted lower-fault handling. Ten distinct compatibility builds
replay the P238 named writeback and its nine predecessors with the result
row feature disabled.

P239 preserves the original first 64-byte stdout result and does not add
new HBM PHY traffic relative to P238. It does not configure a second result
destination, transfer or read it through HBM, emit a second host packet,
or qualify hardware.

Configured named source: [`ea2db63`](https://github.com/baabi-boo/AI-GPU/commit/ea2db63a6c11da9cc3f153a805434715b22a1093). See the
[machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-second-result-readback.json).
