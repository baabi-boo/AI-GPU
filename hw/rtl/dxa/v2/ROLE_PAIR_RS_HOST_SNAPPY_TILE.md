# Optional mounted raw Snappy into the stock RV64 tensor pair

This opt-in composition takes a protected P95 host upload through the same
mounted guarded RS and unchanged P66 stock role-pair tile used by the
[original LZ4 host path](ROLE_PAIR_RS_HOST_TILE.md). It uses the existing Snappy
parser/decoder, rather than adding a second decoder. The opt-in composition
accepts raw Snappy blocks, not framed Snappy streams or another codec.

- The host fill, original B acceptance, and protected source loan are distinct.
  A stock submission cannot buy that loan before the real stock bind accepts.
  An older admitted stock transport can hold the joint bind until its own
  actual return.
- The fixed source allocation is a single 64-byte-aligned beat. The disjoint
  metadata allocation is two beats. Source and metadata stay in the low
  half of the modeled address space, and admitted stock keys are zero-extended
  from the frozen 25-bit geometry into the mounted 26-bit RS bridge. A
  wider addition checks the exclusive end of the compressed input. Metadata
  writes are full-strobe writes; the payload path admits only the owned read.
- The shape is a contiguous rank-one transfer of 8-byte elements. Expected
  decoded bytes must agree with the active extent; the LMEM window and
  exclusive destination end must agree and fit the local address width.
  The protected upload is not by itself a claim that the stored compressed
  bytes form a valid frame.
- The established publisher and fetcher write and reread the canonical
  descriptor. The original stock members receive their own projected events,
  drain their actual owners, and retain the original group result.
  Only acceptance of that result together with both successful tagged drains,
  actual group retirement, and a later checked matching release can free the
  protected source. A decoder failure cannot award the same release credit.

## Evidence boundary

The [protected raw Snappy path](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-snappy-tile.json) passed
**49,379** mounted checks. An accepted host write and its original
B preceded a genuine joint stock bind. The original two metadata writes
and two reads led to five actual clean payload reads. The same stock
decoder produced 48 bytes from 30 raw Snappy bytes; each stock role
performed its own WAIT, TXBAR, wake, checked load, and owner drain.
The accepted original result and both drains allowed real group retirement,
followed by a separate checked source release. The clean-media malformed case passed **34,431**
checks. After 28 input bytes, the final matching physical read was held
while no useful bytes, DMA commit or wake were offered; consuming all
30 produced the original DISTANCE diagnostic and two stock drains,
without permitting release. The past host write was not undone.
The rejected-first format passed **1,530** checks with no
accepted job, loan or physical data and refresh on all four modeled
lanes. This is an opt-in one-beat source and raw Snappy, not a default
route, a new decoder, framed Snappy, or physical memory qualification.

This scope is the modeled mounted host/stock composition only. It is not
physical HBM, FPGA, timing or throughput qualification, a default route, or
a claim that any previously acknowledged host write can be rolled back.

```sh
make wave16-dxa-rv64-guarded-role-pair-rs-host-snappy-tile W16_VERILATOR=/path/to/verilator
```
