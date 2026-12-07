# Guarded publication of four native MXFP4 A rows

This opt-in publisher accepts one dictionary-free zlib member that
must decode to exactly 128 bytes: four native 32-byte K32 records.
Each record has packed operand data in bytes 0–15 and an opaque
scale in byte 16; bytes 17–31 must be zero. Padding is validated
before either write. This profile does not change the earlier
single-beat writer or the existing K64 import owner.

## Staging and two acknowledgments

The publisher privately stages the full record, tracks accepted
bytes and the true final marker, and waits for the matching clean
source receipt. Delimit the entire protected source window and the
complete two-beat destination with widened exclusive-end arithmetic.
They must be disjoint and must fit inside the physical aperture.
The destination must start at a 64-byte boundary.

On valid data it offers the lower full beat, waits for the true
accepted operation's matching clean WRITE result, then offers the
upper full beat. The receipt records only the healthy acknowledged
prefix: zero, 64, or 128 bytes. A genuine error on the upper write
leaves a prefix of 64 but no publication. That count does not prove
the contents or visibility of the failed beat or imply rollback,
a retry, or atomic two-beat visibility. Unowned responses cannot
settle a held operation; a poisoned accepted operation still waits
for the true matching result or coordinated reset.

The successful held publication is a base address and K=128 for a
trusted wider binder. The binder owns its B descriptor, keeps A
disjoint from its B arena, and retains the allocation while actual
consumers may still read it. The publisher itself owns no B arena
and does not manage an active compute lease after handoff.

## Verification boundary

The optional real shared-guard bench can use the normal A and B
readers and MXFP4 reducer without registering a stock runtime
path. Modeled PHY acknowledgments are not physical silicon or
foundry evidence. Do not infer general MX format support,
system-wide memory isolation, or cache coherence.

## Reproduce

From a configured out-of-tree build:

```sh
make wave16-de-fp4-zlib-a4-commit W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-de-mxfp4-zlib-a4-commit.json) reports **82,097 checks
in 7,640 cycles**, with a separately held final source trailer, clean
lower write acknowledgment, and upper write acknowledgments for both
good and failed results. A valid-Adler frame with a bad final pad
does not offer a write. The upper-error attempt retains exactly 64
acknowledged bytes and never publishes. The healthy path takes both
actual acknowledged encoded writes and reads their resulting
backing four times, feeding an existing N16/K128 reducer. All 16
tested groups and one selected final column match the finite host
oracle (24.0 exactly, no floating-point flags).
