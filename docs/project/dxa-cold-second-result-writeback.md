# Stock writeback of the second computed result

This opt-in pre-silicon path stores one second 64-byte result in stock
tensor memory at warp 2, row 4, column 0. It books the fresh store identity
with the second native compute and uses its paid tile result. A successful
terminal requires the matched stock store acknowledgement and all eight
commit bits. The RTL qualifies each bit with the real writer tag, the bank
word address and the corresponding result data; the mounted log reports
the qualified mask `0xff`, not a per-bank waveform.

An explicit exact abort before native transfer pays one held cancellation
and books no second native compute or result store. The old-tag and CRC
controls also do not reach the second result store. The earlier operand
readback is distinct from a result-row readback.

In an out-of-tree RV64 `aigpu-b2-tile` build:

```sh
make -C hw
make wave16-dxa-second-writeback-terminal
make wave16-dxa-second-result-writeback W16_VERILATOR=/path/to/verilator
```

The mounted replay checks the 64-byte result against independent arithmetic
for all 16 signed I32 words and preserves only the unchanged first result
on binary stdout. Nine separate compatibility builds replay P237 compute
and eight older profiles with second writeback disabled. The separate C++17 classifier
exercises 32,768 receipt combinations, including encoded `LD_FAIL` and
`STORE_FAIL` shapes. The mounted replay does not inject either lower
fault, establish a post-transfer fault drain, read the second result row
back, transfer it to HBM, deliver a second host result, or qualify hardware.

Configured named source: [`00ce716`](https://github.com/baabi-boo/AI-GPU/commit/00ce716a4fcc541ce04a60c8ec4d8e2293c0df1b). See the
[machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-second-result-writeback.json).
