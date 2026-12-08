# Fixed and dynamic raw DEFLATE on the stock RV64 role pair

This verification fixture uses the original prepared-boot memory
path, DEFLATE decoder, descriptor, transfer engine, stock role
cores, and paired completion logic. It derives new test vectors, firmware probe expectations, and
two-success-epoch checks from the exact corrected Snappy fixture.
Production RTL is unchanged.

Two independently decoded raw packets exercise different DEFLATE
block types. The fixed-Huffman packet is 12 bytes and the
dynamic-Huffman packet is 19 bytes. Each produces exactly 32
bytes with no unused input in the independent software oracle.
Both use a byte-wide rank-five job with all extents two and no
destination swizzle. Each selected bank's expected byte-write
footprint is 0x160 through 0x17f.

The fixture observed all exact modeled writes
independently of the processor loads. Actual stock loads at
0x160 and 0x178 are independent word witnesses, not an
all-bytes readback. A real group release closes each successful
job. The second job must use fresh epoch, sequences, and phase
within the same boot; it cannot reuse a stale authorized context.

The test covers those two known-valid unframed streams. It does
not exercise stored blocks, a third malformed stream, framed
formats, combined compressed im2col, a write rollback, a default
stock path, or physical hardware.

## Configured modeled evidence

The [stock-role DEFLATE verification](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-deflate.json) passed **187,903 checks**.
One fixed-Huffman and one dynamic-Huffman raw block each produced
the independently checked 32 bytes. Each job committed 32 bytes to
each selected bank. In each job, both roles woke on their real
barriers and each executed one independently checked stock load. Both groups
retired under distinct identities without a second boot. This was
verification only; no production logic changed.

```sh
make wave16-dxa-rv64-guarded-role-pair-exec-deflate W16_VERILATOR=/path/to/verilator
```

These runs qualify the two specific known-good raw vectors, not
general decoder behavior or any physical implementation.
