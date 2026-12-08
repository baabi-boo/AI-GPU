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
preflight excludes overflow, the compressed source and metadata
authority as applicable. P32 may not borrow unused space in the
writable window. External readiness does not stand in for an actual
guard credit or a stock LMEM commit.

The P32 programmable descriptor fetch and existing P9 multicast/LMEM
transport are reused. Source, guarded backing writer and real CTA
responses are independent owners. The success and failure receipts
must survive host backpressure without recomputing source bounds or
issuing a second transfer. No new default/coherent route, partial
HBM tail, hardware, reset-replay or arbitrary fault-handling proof
follows from this opt-in boundary.
