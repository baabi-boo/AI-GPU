# Failed on-demand RS repair followed by a fresh explicit retry

This is a directed test of the unchanged, opt-in guarded codeword path
in RS mode. Its wrapper passively observes the native guard-to-array
request and response handshakes. It does not alter the guard, codec,
channel, media command interface, or production defaults.

The failure case starts with a persistently corrupted codeword in the
memory model. The guard decodes it and issues a full, correct repair
write. The modeled PHY holds the real matched completion and then
returns a WRITE error. Until the matching native error response
actually retires, the prequeued same-beat read must not even **offer**
its native request. The failed SCRUB reports an error without correction
credit. The model declines to store the failed write, and the queued
read returns corrected data from the original still-corrupt backing.

A second, explicit SCRUB requests the repair again. A new native
operation and true matching modeled PHY acknowledgment authorize the
only store of the actual, exact clean 72-byte image. A later ordinary
same-beat read returns the original data without a correction. The
successful path again stalls the younger offer until the matching
native terminal, independently of whether the client has consumed the
older SCRUB receipt. No automatic retry is seen in the bounded sequence.

```sh
make -j1 wave16-codeword-rs-scrub-retry W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-codeword-rs-scrub-retry.json)
records the asserted run and separately compiled controls. The scope
is one address and one lane, plus the observed idle peer lane. The
memory model's decision after a failed write does not establish
physical write atomicity or rollback. No background walker, default
path, device coverage, Chipkill, or hardware timing is qualified.
