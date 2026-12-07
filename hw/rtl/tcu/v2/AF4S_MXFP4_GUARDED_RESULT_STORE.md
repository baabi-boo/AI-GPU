# Opt-in guarded store for masked vector results

This store observes the actual accepted vector launch and captures its job,
reduction tag, selected columns, K interval, and destination. A trusted
shared lease launch supplies the bounded writable result window. The module
checks 64-byte alignment and exclusive upper bounds before narrowing to a
beat address. The trusted binder must keep the window disjoint from the
immutable A and B allocations; the memory guard serializes a beat, not its
lease ownership or address policy.

Only the exact held, matching, successful vector (with every advertised K
tile completed) can join the real masked WRITE admission. The vector already
holds its FP32 words until acceptance, so the store does not need a second
result buffer. For selected column `i`, its little-endian FP32 word drives
bytes `4*i` through `4*i+3`. Unselected columns and the upper half of the
64-byte beat remain unchanged. The unchanged guard performs the partial
read, merge, re-encode, and final WRITE; the new store does not duplicate
that operation.

The actual accepted WRITE creates one debt for the held local token.
The matching guard terminal, not a vector transfer, request offer, or
physical issue, decides the final store status. A matched upstream vector
failure or invalid destination produces a local held receipt without a
guard WRITE. Raw vector and A diagnostics stay separate from media and
protocol store errors. True release stays blocked until the held store
receipt is accepted. Foreign echoes cannot discharge another debt.
A failed or poisoned write receipt does not assert rollback, globally
visible ordering, or a device-side completion property.

The directed verification ran the unchanged vector engine and one actual
eight-client guard with a dual-channel modeled PHY. It compares the exact
merged full codeword with an independent sentinel overlay. A real delayed
write token must not allow early success, while an A failure and an excluded
destination must not offer a write. Read and write errors in the real
guarded RMW path are exercised separately without inferring a hardware
rollback. This is an opt-in functional model, not a stock writeback DMA,
hardware bandwidth, or a general host-memory store API.


## Reproduce

From a configured out-of-tree build with pinned Verilator 5.050:

```sh
make wave16-af4s-mxfp4-guarded-result-store W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-guarded-result-store.json) records
**181,808 checks in 10,802 cycles**. The selected columns 0, 3, and 6
used 12 of 64 byte strobes. The modeled physical WRITE payload was
compared with independent full-beat sentinel merges and ECC encoding.
The held success receipt did not precede the real modeled write ACK.
