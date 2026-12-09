# Keep the paid TMEM retirement route reachable

In the earlier generic lowering, the comparison against literal X made
an authentic paid import's known epoch and tag look invalid. The repaired
guard uses concrete parity outcomes. The route still rejects unknown paid
receipts, zero epochs, duplicate imports and mismatched publication, and
does not add state or change upstream receipt authentication. A paid import
and publication are distinct from a paid result store or read.

The separate generic proof checks 34 properties. It covers the original paid
identity, a raw old ACK VALID blocking the result store handover without
claiming an ACK payment, a later real old load-response READY edge, and
preservation of the selected
owner's owed return after a fault. The reader and writer terminals in this
boundary are driven by the fixture. The old map exhibits six false-denial
properties on the known-valid import and fails the result store reachability
check at SAT step 5. This is not a mapped memory device or a full-board map.

The exact published and repaired RTL both pass 109 Icarus checks each: the
historical 87 routing assertions and 22 directed assertions on six X/Z
paid-receipt cases and controls. Neither tool run replaces product enum
types or forces internal state.

The optional protected egress/readback model separately replays two compiled
variants and all six original cases on the repaired RTL (51,933 checks in
5,192 cycles). All six outputs match the immutable P162 evidence hashes. It exercises correct
verified output, bad gzip CRC, write-media error, read-media error, clean
read mismatch, and the separate clean TMEM mismatch. This does not close
physical HBM/TMEM, timing, or full-device qualification.

Check out the measured source [`9c8da72`](https://github.com/baabi-boo/AI-GPU/commit/9c8da721bd84e0f14791cfed4a06f9ac1b0ecc2f) before preparing an out-of-tree B2 RV64 build. These historical commands are pinned to that checkout; later source and Makefile changes are not accepted.

```sh
make wave16-dxa-tmem-paid-route-gates W16_BMAP_YOSYS=/path/to/yosys W16_P195_IVERILOG=/path/to/iverilog
make wave16-dxa-tmem-paid-route-mounted W16_VERILATOR=/path/to/verilator
```

[Evidence hashes](evidence/b2-wave-16/w16-dxa-tmem-paid-route.json).
