# Guarded zlib CTA mid-frame media failure and recovery

This test uses the unchanged opt-in zlib service, wrapper, real stock
banked LMEM and modeled PHY. It first withholds an actually accepted
mid-frame read. Before returning the matching media error, the test
observes 36 committed bytes at each selected CTA through independent
stock LSU reads and confirms that the next incomplete row is still
untouched. The returned code bits remain the correct independent
reference; the explicit matching response error, not corrupted SECDED
data or a mismatched token, causes the failure.

The unchanged source reports 64 provisional bytes. The typed CTA and
aggregate results report the 36 bytes actually committed per selected
CTA, not those 64 source bytes. The incomplete row remains untouched;
no later read or stock DMA write offer for that failed transfer was
observed. A separate queued command then completes normally and
commits 96 bytes to each selected CTA without a shared reset.

```sh
make -j1 wave16-dxa-zlib-cta-media-fault W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-zlib-cta-media-fault.json)
also records a separately compiled control that substitutes provisional
source bytes for durable counts. This is directed modeled read-error
and recovery evidence. It does not test an actual bank-write error,
physical rollback, arbitrary timeouts or resets, all zlib members,
the default stock path, or hardware behavior.
