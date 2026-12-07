# Opt-in MXFP4 serial accumulator

`VX_tcu_v2_mxfp4_serial_accum` evaluates one packed K32 operand tile at a
time for one selected B column. The unchanged operand grouper emits four
ordered groups of eight E2M1 lanes. A real, unchanged eight-lane FEDP runs
one group at a time with UE8M0 scales, round-to-nearest ties-to-even and FP32
accumulation enabled. If `C[0]` is the supplied FP32 seed, group `g` computes
`C[g+1] = FEDP_RNE(A[g], B[g], scale_a, scale_b, C[g])`. The next group uses
the accepted, rounded `C[g+1]` as its input. The response contains `C[4]`
and the bitwise OR of all four FEDP flag vectors `{nv,dz,of,uf,nx}`.

A real `tile_valid && tile_ready` handshake captures the seed and job/tile
identity, N, K block and selected column. Group issue does not advance the
returned-group counter or publish a result. Only a real arithmetic return
updates the accumulator; only return four makes the response valid. A
blocked consumer holds identity, result and flags stable. A held response
cannot be consumed and replaced by a new tile on the same edge. Common
reset returns the composition to idle and flushes outstanding grouping and
arithmetic state. FP flags describe the arithmetic, not transport status.

This operation is **not a fused K32 dot product**. Rounding four times can
produce a different result from rounding once. The exercised positive
counterexample starts at FP32 2^24 and adds +1 per group; the sequential
result stays at 2^24 with inexact, whereas a correctly rounded fused sum of
the same exact terms would be 2^24+4. This opt-in path does not change the
stock tile scheduler, kernel, ISA, default prefetch, or FEDP sources. The
test boundary starts at the compact prefetch, not at physical DRAM.


## Reproduce

Configure an out-of-tree build as described in the Wave 16 guide. Run
`make wave16-mxfp4-serial-accum W16_VERILATOR=/path/to/verilator` with pinned
Verilator 5.050. The target is not part of a stock build and allocates a fresh
run directory. See the [source-bound evidence](../../../../docs/project/evidence/b2-wave-16/w16-mxfp4-serial-accum.json).

The bench follows four actual compact-prefetch transfers and compares every
issued group's C input, operand bytes and scales, and every accepted FEDP
return against fixed FP32/flags literals and the unchanged ExactWideAcc
model. It exercises finite values, tie-to-even with inexact, a signaling
NaN seed with sticky invalid, and a reserved scale byte producing quiet
NaN. It checks response backpressure and no-refill boundaries. The reset
fixture is startup-only; mid-transaction reset is not covered by this run.
