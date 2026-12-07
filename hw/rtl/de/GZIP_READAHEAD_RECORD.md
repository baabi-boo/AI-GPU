# Checked gzip record through the read-ahead path

This opt-in RTL joins the existing [bounded read-ahead feeder](../dxa/v2/HBM_TWO_SLOT_FRAME_FEED.md)
to the unchanged [fixed-header gzip envelope](GZIP_FIXED_MEMBER.md).
Its binding uses two actual read clients of the same guard. It does
not support more gzip formats than the fixed-header decoder.

The compressed length is declared at launch. The two real children
start together and their typed results can be accepted independently.
The wrapper stages at most one 64-byte private record. It exposes
that record only when both genuinely accepted results are successful,
all declared source bytes were consumed, and exactly 64 decoded bytes
were staged with LAST in the proper place. CRC32 and ISIZE remain
the actual decoder's checks. A corrected source result is separate
from decoder integrity and is preserved on success.

A true source failure wins over decoder status. Older bytes and
already accepted younger reads drain through the real feeder. A
truncated source need not produce a gzip terminal; a genuinely
offered decoder terminal remains owned until its acceptance. Only
the dedicated decoder is reset on this cleanup, not the feeder or
shared guard. A failed result exposes no record. There is no write
port, storage publication, rollback, default route or hardware claim.

## Reproduce

```sh
make wave16-de-gzip-readahead-record W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../docs/project/evidence/b2-wave-16/w16-de-gzip-readahead-record.json) records **30,852 checks in
1,613 cycles**. The seven jobs include two genuine successful receipt
orders, CRC and ISIZE failures, an actual late source error with an
already accepted younger token, and a distinct bad zero-length grant
while the genuine gzip BAD_LENGTH terminal is held. The healthy
read-ahead case reports soft correction and returns the independent
expected record. Both modeled PHY lanes are exercised; no writes occur.
