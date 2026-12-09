# Signed INT8 tile from a published guarded TMEM record

This optional profile composes the existing [guarded gzip TMEM importer](GUARDED_GZIP_TMEM.md) with a one-shot consumer and the unchanged stock
Wave 14 4×4×8 INT8 array in its existing operand-broadcast mode. It does
not add a host ISA command, a new WGMMA path, an external writeback, or
verification of the array's alternate wavefront mode.

The guard, codec, allocator, full-word store, and publication receipt are
the existing P144 path. A separate compute command can be accepted only
after the public success has actually paid. The compute owner then offers a
real stock TMEM load of row 3, column 0 and uses only the matching accepted
final clean result. It has no operand port linked to the compressed source
or the staged gzip record. Lane 0 through lane 3 supply rows of A, lane 4
through lane 7 supply columns of B, and each lane packs signed K0 through K7
in little-endian byte order. The stock INT8 operation consumes each low
eight-bit element as signed and returns the full I32 4×4 tile. The command
disables prior C accumulation, scaling, bias, activation and saturation;
the stock array's internal accumulator stages remain unchanged.

A real stock output is held for its matching tag and shape and then becomes
a separately held public tile. Genuinely booked, stalled offers and already
held results are not retracted by late fault observation. A canonical paid
LD failure cannot launch the array. A foreign or unowned terminal is not
accepted to repair the current debt; a malformed run may remain fail-closed
until coordinated reset. The isolated digital boundary fixture covers seven
such cases; it is not evidence of mounted hardware failures.

In the separately compiled read-bound control, all eight original modeled
writes remain exactly as before. Only the genuine selected bank-2 read's
decoder input differs, with matching Hsiao parity and no SRAM change. The
returned signed A[2][3] changes by one, so only the four entries of output row
2 change by the predicted amounts. This demonstrates dependency on the real
retained read path rather than a shadow copy; it does not model a physical
ECC fault or board timing.

These are optional pre-silicon modeled checks. The default build remains
unchanged. No silicon, FPGA, timing, throughput or power claim is implied.
