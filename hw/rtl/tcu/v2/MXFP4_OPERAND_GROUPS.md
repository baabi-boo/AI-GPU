# Opt-in MXFP4 operand groups

The grouper accepts one already-prefetched K32 operand block and its original
identity. It captures the 128 packed A bits, the selected packed B column,
both raw scale octets, and the associated tags and tile coordinates on the
same accepted transfer. It never reads mutable descriptor or tile inputs
while that block is live.

For group g and lane i, the output byte is the zero extension of input
nibble 8g+i. The sign code stays in the low nibble. The grouper does not
interpret the scales, decode a value, or compute a product. It emits exactly
four ordered groups, advances only on each valid/ready transfer, and does not
accept a replacement on the same edge as group 3. A stalled group holds both
raw lanes, scales and identity together. Idle payloads do not carry a valid
identity. Coordinated reset discards pending work.

The compact prefetch RTL has no identity port. In the scoped bench a
sidecar observes the same push/pop edges and supplies the matching original
identity, and a separate observer pairs each accepted group with the
unchanged arithmetic unit's in-order result. A production caller must
provide that same atomic association; the grouper cannot repair wrong
metadata handed to it.

The verification bench feeds the unchanged eight-lane FEDP unit four
independent eight-term groups, with C set to positive zero and accumulation
disabled. The four FP32 results are not a fused K32 result. The test uses
prefetch fixtures, not one combined HBM-to-arithmetic trace, and does not
claim scheduler, stock-kernel, default precision-path or device coverage.
