# Directed fixed and dynamic DEFLATE through guarded DXA

This is a verification-only extension of the released guarded
DXA-to-CTA service. It uses the exact same production source,
guarded memory path, stock banked LMEM DMA interfaces, and typed
per-CTA/aggregate completion logic. The existing test targets,
production count, and default runtime are unchanged.

The source fixtures are independently checked raw DEFLATE streams:
one fixed-Huffman block and one dynamic-Huffman block, both decoding
to exact known 32-byte payloads. The directed transfers drive the real
mode-2 raw decoder through the actual HBM byte reader and a modeled
PHY. The full destination bytes and neighboring sentinels are checked
with the actual stock LSU path rather than a C++ memory-array peek.

The late error case declares one extra whole source byte after a valid
dynamic-Huffman end. The last real modeled read is withheld long
enough to observe all selected CTA writes and confirm the output
through stock LSU reads. That read ultimately completes successfully;
it is not a fabricated guard reply or a media fault. Raw DEFLATE
must still report a size error for the oversized declared body and
the service must return typed transfer failure despite the committed
prefix. The test does not claim rollback. A normal length again
succeeds in the same simulated service without a shared reset.

This covers these fixed/dynamic mode-2 workloads and the distinct
late body-length error. It does not claim all DEFLATE streams, stock
barriers or cache coherence, physical HBM, or Wave 16 completion.


## Reproduce

From a configured out-of-tree build with pinned Verilator 5.050 and
the pinned libz 1.3.1 reference:

```sh
make wave16-dxa-deflate-huffman W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-deflate-huffman.json) records **46,398 checks
in 4,546 cycles**. The two controls separately test raw acceptance
and typed propagation of a real failure despite full DMA counts.
