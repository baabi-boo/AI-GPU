# Paired private RV64 owners for one guarded CTA transfer

This opt-in service uses private stock KMU and RV64 paths with a
[private typed mailbox](RV64_CTA_MAILBOX.md) on each core. Each selected
core receives one resident CTA and one fresh sequence on its actual
KMU admission. Both matching program claims are required before
the single [guarded descriptor service](GUARDED_DESCRIPTOR_SERVICE.md)
can proceed. Logical endpoints 0 and 2 are selected; endpoint 1
remains outside the transfer.

The actual per-recipient CTA events can retire at different times.
An independent record for each selected slot captures its status
and byte count. The true aggregate must agree with those records
and the trusted bounds before a successful typed result is posted.
A preflight rejection does not create a fictional CTA event. A
reported prefix on failure describes retained diagnostics, not an
authorization for a program to consume the destination as success.

Each core reads its own mailbox result and acknowledges its own
sequence. An ACK alone cannot release the group. The older instruction,
LSU and memory obligations of each owner must drain; then the final
host offer must be accepted before reuse. The binder must provide
exclusive endpoints, trustworthy drain signals and fresh sequences.
This path does not recover a missing owner or establish replay protection.

```sh
make wave16-dxa-rv64-guarded-cta-pair-service W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-pair-service.json) records 36,324 checks in
1,876 cycles. The clean rank-five im2col/SW32 job wrote 48 bytes per
selected endpoint. Both programs loaded actual transferred data and
distinct untouched local sentinels. A shared modeled read failed on
its third payload fetch; each endpoint retained 24 bytes, each program
posted error code 3 and the prefix without a local load, and actual
row readback confirmed the unchanged tail and the unselected bank.
The two selected failures came from one shared source error, not
separately faulted banks. The model does not qualify shared system
coherence, the default product route, or a physical device.
