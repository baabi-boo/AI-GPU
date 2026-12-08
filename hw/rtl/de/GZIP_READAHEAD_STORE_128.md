# Opt-in 128-byte guarded gzip store

The gzip record verifier and guarded store retain their default
64-byte interfaces. The opt-in RECORD_BYTES=128 configuration
buffers exactly 128 output bytes across two aligned physical beats.
Other lengths and partial HBM tails are not part of this mode.

The existing bounded frame feed and gzip engine remain in use.
The verifier does not present a record before the gzip trailer's
CRC and size have settled. Both full destination beats must lie
inside the writable range and outside the independently scoped
compressed source grant. The first full WRITE shares the existing
accepted-record transfer. In the two-beat mode the store snapshots
only the upper half for the later unchanged guarded write interface.

The second full WRITE becomes eligible only after the first matching
clean guarded acknowledgment. Each accepted write owns its original
full tag and operation through the terminal. A clean second response
is required for a committed 128-byte success. An actual matching
upper write failure leaves only the acknowledged 64-byte prefix.
That prefix is not a successful completion, a guarantee about the
failed beat on deployed media, or a rollback. No narrower HBM
write or importer/DXA authorization is added by this checkpoint.

Clean host/guard offers and real old debts are distinguished from
new admissions. The shared reader's upstream protocol diagnostics
are registered; this change does not claim same-edge cross-client
orphan handling as an admission fence. The coordinated reset and
failure semantics of the existing system still apply. The named
old 64-byte modes are separate compatibility gates. No hardware,
default-route or coherence measurement follows from this model.

## Configured model verification

The [128-byte guarded gzip store](../../../docs/project/evidence/b2-wave-16/w16-de-gzip-readahead-store-128.json) passed **26,343 checks**.
It held the true footer after all output bytes were staged, waited
for real full-beat write acknowledgments, and read back both beats
through a separate guard client. A bad CRC caused no writes. An
upper write error returned only 64 acknowledged bytes, not full
success. All four existing 64-byte gzip workloads reproduced their
prior output exactly.

```sh
make wave16-de-gzip-readahead-store-128 W16_VERILATOR=/path/to/verilator
```

The rollback and physical behavior of storage after a failure are
not inferred. The acknowledged count identifies only the qualified,
non-suspect prefix. Matching zero-latency lower echoes and same-edge
cross-client orphan diagnostics are not qualified. The unchanged
64-byte CTA/tensor imports cover default operation, not a newly
verified 128-byte tensor child.
