# Checked read-ahead gzip record writeback

This optional block joins the unchanged [checked read-ahead verifier](GZIP_READAHEAD_RECORD.md)
to a dedicated guarded HBM destination write client. It accepts one
trusted command at a time. It checks the whole, aligned 64-byte
destination beat against the widened destination grant and rejects
any overlap with the entire authorized source grant, not just the
bytes read by the current frame. This is a local authorization check,
not a cross-client grant manager.

The sole data owner remains the verifier's held, checked 64-byte
record. The wrapper borrows those bytes directly; it does not build
another record buffer. A genuine verifier result and the full-strobe
write are accepted on the same edge. The write offer is stable by
contract while blocked. The actual fixture holds the physical write
acknowledgment, not admission of the writer request.

The matched clean acknowledgment of that previously accepted write
is the only event that can grant 64 committed bytes. The offered
host result remains stable while held. A readable CRC error issues
no write. A real destination media error returns zero credit and
is not probed afterward. This is not a rollback claim.

## Reproduce

```sh
make wave16-de-gzip-readahead-store W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../docs/project/evidence/b2-wave-16/w16-de-gzip-readahead-store.json) records **13,897 checks in
1,019 cycles**. The model observes 40 read commands and two write
commands, with one modeled commit. After the clean public receipt
is accepted, a separate guarded port reads the stored codeword and
checks the independently expected data. The test does not cover
a simultaneous reader racing publication, global visibility,
more gzip formats than the existing decoder, a default route,
or physical hardware.
