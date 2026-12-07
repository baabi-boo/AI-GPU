# Guarded DXA through actual CTA completion

This optional service joins the existing typed descriptor publisher,
device-memory reader, and stock bank-backed CTA service. Publication
acknowledges two metadata writes and then an accepted fetched command.
It is **not** completion of a transfer. No default engine, host ABI,
or barrier routing changes.

## One live submission

The external trusted binder supplies the exclusive 128-byte metadata
allocation, payload grant and CTA-local assignment. This service
captures that submitted context and suppresses new admission until
the unified result transfers. It does not arbitrate external writers
or grant exclusive rights outside this instance.

The service admits a child only on the actual P32-to-CTA ready/valid
edge with the captured tag, destination base and CTA mask. A real
accepted child creates an aggregate obligation, independent of later
publication status. A publication rejection without a child produces
a receipt with no child fields. A transfer error can carry a genuine
committed prefix; it is neither success nor rollback.

The private P33 and CTA aggregate terminals can transfer in either
order. Their trusted acceptance permits normally tie high; deasserting
one holds that existing producer without inventing a parallel result.
The held host terminal carries the separate raw publication status,
acknowledged metadata byte count, optional fetch details, and any
actual CTA result including per-recipient counts. A consumer should
report transfer success only for an accepted receipt with successful
publication, a valid child result, successful CTA outcome, and no
per-lease protocol fault. Absent child fields do not signal success.
Accepting the receipt ends
the local lease, with no admission on the same edge. This local result
is not a coordinated global fence, replay protector, timeout,
physical persistence or silicon qualification.

## Reproduce

From a configured out-of-tree B2 build:

```sh
make wave16-dxa-guarded-descriptor-service W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-guarded-descriptor-service.json) records **15,364 checks in 889 cycles**.
