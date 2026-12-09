# Optional guarded modeled memory readback of the signed K16 tile

P162 adds a dedicated read-only fourth window to the optional P161 modeled
tile export. It does not change the default profile or drive any earlier
request, ready, or completion signal.

A passive witness binds the original accepted authorization request, paid
configuration and authorization receipts, and still-live write grant to
one aligned, disjoint 64-byte destination. The verifier captures the
actual accepted full-strobe stock write with its raw, separately retagged
identity. It requires both a matching raw stock completion and the paid
public P161 success with the original public identity; neither receipt
substitutes for the other. Only a separately accepted verification
request and its own read-only configuration payment permit one fresh
read of that same address. The held report distinguishes an exact match,
an unequal clean response, and media error. Only an exact match reports
64 verified bytes; the payload is not returned in the report.

The one-slot store is **testbench-only**. It captures the actual modeled
PHY write codeword and commits it only when the matching successful
write completion is accepted. The read returns the stored codeword,
not an expected-result fixture. One negative uses an independently
derived parity delta to return clean but unequal data with no ECC
correction; another returns a real matched read-media error. The
historical bank-2 TMEM mismatch uses a separately compiled model and
must stop before the write, rather than changing HBM read data.

| Configured scenario | Checks | Modeled write / readback | Report |
|---|---:|---|---|
| Exact stored data | 9,481 | One paid write / one read | Match, 64 verified bytes |
| Corrupt gzip trailer | 5,863 | None / none | No verification report |
| Matched write media error | 9,023 | One failed write / none | No verification report |
| Clean but unequal memory data | 9,481 | One paid write / one read | Data mismatch, zero verified bytes |
| Matched read media error | 9,481 | One paid write / one read | Read media error, zero verified bytes |
| Clean unequal pre-export TMEM data | 8,604 | None / none | No verification report |

Each actual native operation and its associated PHY operation describe
one transaction, not two. The 21 source reads observed at both boundaries
are also not additive. The pin-level witness and owner runs passed
50 checks across eight scenarios and 456 across 20, respectively; these
are not included in the 51,933 mounted checks. Slang/Yosys generic
mapping checked the isolated witness and owner structurally, not timing
or a mapped full-system netlist. The profile handles one
job per coordinated reset. No physical HBM persistence, silicon timing,
throughput, recovery, correction, or rollback is established.

Use `make wave16-gzip128-tmem-verify` in the configured out-of-tree RV64
`aigpu-b2-tile` profile with pinned Verilator 5.050. The companion pin
targets are `wave16-gzip128-tmem-verify-witness-unit` and
`wave16-gzip128-tmem-verify-owner-unit`.
Configured source: [`77ac7a0`](https://github.com/baabi-boo/AI-GPU/commit/77ac7a09dff593847421c80eda521bc96a416a56). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-gzip128-tmem-verify.json).
