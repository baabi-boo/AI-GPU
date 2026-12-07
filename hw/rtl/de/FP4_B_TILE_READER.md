# AF4S B tile read-side contract

The opt-in reader accepts one actually transferred publisher launch and
captures that owner's tag and original shape. Only its matching publication
can install the layout-v1 B and MX planes. Until released, the owner must keep
both backing ranges immutable and reserve the dedicated guard client
for this reader. Tile requests carry indices, not a second copy of the shape.

A valid lease preserves the exact aligned B and MX bases and lengths. Checks
use widened arithmetic before any narrowing: valid shape, exact lengths,
disjoint half-open ranges within the address aperture, and in-range tile and
K-block indices. At an idle lease, explicit release takes priority over a new
tile. An outstanding read or held tile result cannot be released.

The reader requests eight weight blocks and one scale record over a
read-only guard client with one outstanding transfer. Each weight block is
a sixteen-byte slice of its corresponding 64-byte beat. The scale record
contains eight opaque scale bytes, followed by twenty-four zero bytes.
The leaf does not interpret scale arithmetic. A complete, held, typed output
provides all eight 128-bit weight blocks and scale bytes only on success.
Invalid input, matched media error, bad scale padding or an inconsistent
response cannot publish a partial tile. Mismatched or premature responses
poison the in-flight tile without discharging its genuine response debt.

Same-tag publisher replay or matching read-ordinal replay after reuse is not
distinguishable without carried generations or a proven prior drain.
The leaf adds no timeout, reset recovery, coherent visibility or permission
to mutate retained storage. Stock kernel execution, physical memory or
arithmetic, and any default top-level substitution are outside this contract.
