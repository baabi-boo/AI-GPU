# Opt-in two-beat gzip tensor import

RECORD_BYTES=128 selects a fixed-size verified source, not a new gzip
profile. The existing 64-byte specialization and its fixture stay
separate. Both upper and lower HBM writes must be complete and
qualified before the existing programmable descriptor fetcher can
borrow the payload. A committed 64-byte prefix after a genuine upper
write failure is forwarded as a typed failed store result and grants
no descriptor access or CTA work. It is not a rollback or persistence
claim.

After the accepted full 128-byte store result, the optional mode takes
a separate qualification edge for the registered upstream diagnostics.
The only P32 source grant it can create is the exact accepted
address plus the qualified committed length, after full-width
preflight excludes overflow and ensures the full record destination
is disjoint from both the compressed-source and metadata grants. P32 may not borrow unused space in the
writable window. External readiness does not stand in for an actual
guard credit or a stock LMEM commit.

The P32 programmable descriptor fetch and existing P9 multicast/LMEM
transport are reused. Source, guarded backing writer and real CTA
responses are independent owners. The success and failure receipts
must survive host backpressure without recomputing source bounds or
issuing a second transfer. No new default/coherent route, partial
HBM tail, hardware, reset-replay or arbitrary fault-handling proof
follows from this opt-in boundary.

## Configured model verification

The [128-byte gzip tensor import](../../../../docs/project/evidence/b2-wave-16/w16-dxa-gzip-readahead-tensor-import-128.json) passed **51,270 checks**.
Two full guarded write acknowledgments made exactly 128 bytes
available to the existing rank-five descriptor fetcher. A descriptor
whose fifth-axis stride exceeded the paid span was rejected even
though the write window was larger. A real upper write error gave
64 bytes of qualified credit and started no fetch or CTA.
The valid transposed case read both payload halves and committed
64 real stock local-memory writes across the two selected lanes.
The default 64-byte tensor run reproduced its original output exactly.

```sh
make wave16-dxa-gzip-readahead-tensor-import-128 W16_VERILATOR=/path/to/verilator
```

The active shape is rank five with two elements per axis, four-byte
elements, and transposed source strides 8/4/16/32/64. This run adds no
new swizzle or im2col case. Four causal stock readbacks were checked
while the first upper-half physical payload response was still
owed. Exact lint and translation retained the five inherited stock
diagnostics. This does not qualify reset recovery, same-edge foreign
cross-client responses, hardware, or a default route.
