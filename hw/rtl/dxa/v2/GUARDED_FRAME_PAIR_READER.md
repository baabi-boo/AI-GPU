# Bounded whole-frame reader on one mounted foreground client

This optional reader accepts one explicit frame command under one
immutable protected 128-byte allocation. It is not a prefetch mode
for the existing fragment reader, and it is not wired to the stock
decoder. Source slot, full source and group epochs, base and exclusive
end remain bound. Widened arithmetic checks the frame before projecting
a physical READ address. An accepted bad span consumes that full group
locally and sends no READ.

Each physically touched beat has a distinct original tag and exact
READ ownership. A tag owes a return only after its real downstream
request acceptance. The reader holds a previously offered request
through backpressure even if a later fault prevents fresh offers.
Returned bytes are offered in requested address order, in their
physical lanes, with all unrequested output bytes zero. The output
strobe marks real bytes only. The final usable data beat may be
corrected; correction is explicitly reported. Once the reader has
offered a held output or receipt, it does not revoke it to turn a
later diagnostic into an earlier one.

The **terminal receipt is authoritative** for the complete request.
A matching media failure drains all genuine previously accepted
requests before receipt, with the exact already delivered prefix.
A malformed or unowned response cannot pay another outstanding
reservation. A previously refused held response cannot regain
credit after another request is accepted. Such a broken provider
can park the route with real debt pending; the reader cannot
manufacture a return or perform general recovery. Finite tags do
not protect against stale equal-tag replay.

## Measured behavior

The [bounded frame reader](../../../../docs/project/evidence/b2-wave-16/w16-dxa-v2-guarded-frame-pair-reader-mounted-rs.json) passed
**3,401** checks across six mounted model cases.
The normal 70-byte command accepted two distinct READs on the same
foreground client. Both modeled physical requests were outstanding
before either paid. The upper return arrived first, but the reader
waited for the earlier beat and delivered 40 lower bytes, then 30
upper bytes, with correct lane positions and zero unrequested bytes.

A matching modeled upper media error still allowed the 40-byte lower
prefix, without a success LAST. A matching modeled lower media error
delivered zero bytes and the truly outstanding upper request still
drained. The media test drove each matched model error flag, not a
claim about uncorrectable RS corruption. In the corrected case,
one perturbed bit in the returned upper codeword yielded the correct
data with a usable LAST and explicit correction status. An accepted
bad span produced no memory work. When the trusted scope fault input
was asserted late, an already-offered LAST remained stable
and was accepted unchanged, while the complete request's terminal receipt
reported TRANSPORT and the 70 bytes already delivered. The receipt,
not the previously offered LAST alone, reports overall success.
Separately, all **340** isolated unit checks passed.

The test covers an optional modeled RS1 path, one reader and two
distinct modeled stripes. It does not establish a stock or decoder
connection, physical HBM qualification, throughput improvement,
coherent ownership, recovery, or a default-route change.


```sh
make wave16-dxa-guarded-frame-pair-reader W16_VERILATOR=/path/to/verilator
```
