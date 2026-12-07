# Validated zlib record commit to guarded HBM

The optional record writer is an endpoint for a single 64-byte decoded
record. It reads one bounded dictionary-free zlib member through the
existing guarded source, stages exactly 64 accepted bytes privately,
and writes one aligned full beat through a second client on the same
guard. This differs from streaming the provisional decoded bytes to
the caller: there is no destination write offer until the owned source
has retired successfully and the staged record has the correct length
and terminal marker.

## Admission and byte ordering

Source and destination apertures are declared by the trusted binder in
physical byte addresses, with exclusive upper bounds. The full aligned
destination beat must fit in its declared window and the physical
aperture, and must not intersect the declared source window. The
destination admission result is independent of a source frame's decoded
contents. Byte zero belongs in bits [7:0] of the 512-bit stored record;
later bytes ascend through the other lanes. The write has all 64 byte
strobes set. This avoids a destination read-modify-write in the existing
guard.

## Completion and failures

A producer may hold a descriptor or result under backpressure. The
service owns no second command while the current result is pending.
On clean source completion it holds the complete destination write
request until it is accepted. The accepted operation's matching clean
guard response, not preflight, decoded count, write VALID or write
acceptance, gives positive acknowledgement of 64 committed bytes.
Neither a readable bad checksum nor a source framing failure is
permitted to initiate a destination write. Bad destination, source,
write, and response-protocol failures are distinguishable. Retained
source diagnostics and accepted private byte count do not create
write credit.

A rejected write or failure after a write offer is not a rollback
guarantee. The acknowledgments are the guard's ordinary pre-silicon
contract with its backend, not proof of physical persistence. Recovery
from a reset with outstanding work requires the participants to be
reset together. This is not stock GPU dispatch, a new compression
format, cache-coherent SoC integration, or foundry qualification.

## Reproduce the guarded RTL check

In a configured out-of-tree build, run:

```sh
make wave16-de-zlib-guarded-record-commit W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-de-zlib-guarded-record-commit.json) records **8,281 checks over
1,457 cycles** on the existing three-client guard, dual modeled PHY, and
independent SECDED literals. A real bad Adler response leaves its
independently read sentinel untouched because no destination write is
offered. A real successful write is independently read back and a real
matched media write error supplies no success credit. The test does not
claim request-stall or concurrent third-port coverage.
