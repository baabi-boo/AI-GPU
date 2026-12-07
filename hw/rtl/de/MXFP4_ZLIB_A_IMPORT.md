# Validated zlib A-operand import for a guarded MXFP4 lease

The opt-in importer owns one fixed geometry job (N=16, K=64) from
descriptor admission through joined release. It uses the existing
guarded zlib record writer to put 64 decoded bytes into one aligned
A beat. That beat is the native input for two 32-byte K32 A records.
The existing A reader, not the decompressor or importer, interprets
the native layout and checks row padding. No math is performed here.

## Descriptor and ownership

The trusted binder declares a source window, the one A destination
beat, and the B arena. The importer checks the complete physical
ranges prior to address narrowing. The A source window, A destination,
and B arena must be disjoint. Within the B arena the rounded AF4S
frame footprint and the protected weight, raw-scale, and MX ranges
must be disjoint. A raw-scale writer reserves a complete protected beat
even when its usable output is 32 bytes. These checks do not allocate
or police addresses belonging to other users of the guard.

A matching, clean record-writer result must acknowledge all 64 bytes
before the importer offers its joined launch. A held offer keeps the
same job and addresses. The system binder takes that offer only when
the existing B publisher, tile reader, and scaler/reducer can start
the same job. A prep success therefore means that the A write was
acknowledged and the joined launch was accepted. It does not report B
publication success, completion of arithmetic, or correctness of A
padding. Those remain separate downstream operations.

The normal prep result is held until consumed. Afterward, the
importer retains the A reservation until the binder reports the actual
joined release with the matching job tag. The binder must ensure all
leased consumers release together. A wrong tag cannot pay the lease.
Correctly typed source or write failures do not open a consumer
lease, and an unsolicited response is not a substitute for a live
matching result. Recovery from an outstanding operation during reset
must coordinate the importer, guard, and consumers.

## Verification boundary

An opt-in test topology may bind all clients to the same real HBM
guard and controller with modeled media. That topology is not a new
stock GPU routing path. A matching ERROR can leave the write outcome
uncertain; it never authorizes the reducer or guarantees rollback.
No cache coherence, global isolation, physical timing or silicon
qualification is inferred.

## Reproduce

From a configured out-of-tree build:

```sh
make wave16-de-fp4-zlib-a-import W16_VERILATOR=/path/to/verilator
```

The [source-bound evidence](../../../docs/project/evidence/b2-wave-16/w16-de-mxfp4-zlib-a-import.json) records **42,393 checks
in 4,171 cycles**, 246 modeled physical results, 24 exact arithmetic
group results, and three checked FP32 output columns and flags. The
initial A destination differs from the expected record. Only the
actual acknowledged physical write updates the encoded backing, and
both later A reads use that modified backing. An overlapping descriptor,
readable bad Adler, and a real matching failed WRITE case open no
consumer lease. This run did not inject a malformed native row or a
downstream B/reducer fault.
