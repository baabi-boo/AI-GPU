# Optional protected two-beat raw Snappy to the stock RV64 pair

This configuration joins the same mounted AXI writer and the verified two-beat
source owner to the two existing stock consumers. It leaves the single-beat
LZ4 and Snappy compositions and all default routes unchanged.

- A trusted arm identifies the fixed 128-byte source window. Both exact
  physical WRITE returns and the separately accepted original host OKAY B
  are prerequisites for a source loan. An offered stock job needs the same
  accepted source loan and true tile bind; the prior instruction/data and
  control obligations can still delay admission.
- The source and descriptor allocations are disjoint and wholly within the
  low half. The original publisher and fetcher only transfer the two full
  descriptor beats at their typed slots. The payload slot only accepts
  the bounded read shape for one of the two protected source beats. Narrow
  stock beat addresses enter the wider mounted fabric by explicit
  zero extension. No alternate path supplies decoder input.
- A widened compressed input end and output window are checked before
  the stock job can be admitted. The shape is contiguous rank one, with
  8-byte elements and original local-memory window accounting. A successful
  old upload is not a decoder or stock success claim.
- The actual stock decoder and stock workers produce their own result,
  acknowledgement and tagged owner drains. A positive matched result
  followed by real group retirement and a separately checked matching
  release can free the source. Failure cannot release the protected loan.
  Any previously paid host or stock writes remain observed history, not a
  transaction-wide rollback.

The proof requested here is raw Snappy and a protected source crossing these
two physical 64-byte beats. It does not qualify framed Snappy, arbitrary
transport geometry, full coherence, downstream reset/replay recovery,
timing, bandwidth, physical DRAM, FPGAs or silicon.

## Configured modeled evidence

The [protected cross-beat raw Snappy path](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-burst-snappy-tile.json) passed
**71,136** mounted checks. Two distinct protected host writes and
the original accepted B preceded the actual stock handoff. The existing
decoder read 70 compressed bytes from two real modeled memory beats in
ten smaller slices, decoded 72 bytes, and committed 72 bytes to each
selected stock consumer. Two actual stock loads checked distinct words,
including the final word derived from the upper source beat. Both stock
owners drained; true group retirement preceded a separate checked release.

The matched upper-read media-error case passed **44,770** checks.
The first upper physical READ remained owed after five clean lower slices.
When that error paid, 37 bytes had decoded but only 32 bytes per selected
consumer had actually committed; track these as different counts. Both
original members reported the same typed memory error and drained, without
success-path stock loads, retirement, or source release. Earlier writes
remained part of the actual history; no rollback is claimed. The
rejected-first case passed **1,708** checks with no demand
acceptance and actual refresh on all four modeled lanes. This is an
opt-in modeled raw Snappy frame crossing two physical source beats,
not one native read crossing a beat or full stock-memory readback.

The held-B test observes a closed source before job submission; it is not an actively offered stock bind while B is held.

```sh
make wave16-dxa-rv64-guarded-role-pair-rs-host-burst-snappy-tile W16_VERILATOR=/path/to/verilator
```
