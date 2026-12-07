# Guarded gzip record as a programmable tensor source

The trusted binder supplies a descriptor address and metadata grant,
a writable destination grant, a local-memory grant and selected
CTAs. The entire metadata grant must not intersect the one 64-byte
beat this operation can write. This local preflight does not prove
global exclusivity or that other requesters have drained; the binder
owns synchronized allocation and metadata lifetime.

Only an accepted clean [guarded gzip writeback](../../de/GZIP_READAHEAD_STORE.md)
receipt authorizes the unchanged [descriptor fetcher](GUARDED_DESCRIPTOR_FETCH.md)
to read two real metadata beats. Its payload grant is instead
derived from the single acknowledged 64-byte beat, not from the
larger writable grant and not from untrusted descriptor bytes.
The existing widened source and rounded local-memory proofs remain
in the fetcher. The unchanged CTA service consumes its checked
command, with a separate real guarded payload port.

Actual accepted CTA admission creates an independent aggregate
obligation. The fetch receipt and aggregate can be held separately;
the test exercises actual aggregate acceptance before a held fetch
receipt. The outward receipt follows both obligations when booked.
An overwide descriptor can leave a clean HBM commit without any
CTA transfer. No rollback or architectural barrier is claimed.

## Reproduce

```sh
make wave16-dxa-gzip-readahead-tensor-import W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-gzip-readahead-tensor-import.json) records **16,657 checks in
1,339 cycles**. In the rank-five im2col case, four out-of-bounds
elements generate fill without a payload read. Eight later reads
use the stored beat. The selected CTAs each receive 12 four-byte
elements (48 bytes) through actual stock-bank strobes. Ordinary
stock reads check the data and swizzled hole, including held
out-of-bounds-prefix checks. A metadata authority alias is locally
rejected, and a wider tensor fails the genuine span proof after
two accepted metadata beats. No default route, complete-layout
coverage, physical hardware or atomic metadata snapshot is claimed.
