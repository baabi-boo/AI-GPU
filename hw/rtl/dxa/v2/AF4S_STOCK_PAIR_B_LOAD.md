# Fixed open AF4S B-mode publication to the stock role pair

This optional path uses the existing open AF4S publisher, the
stock paired execution and descriptor machinery, and one shared
guarded memory fabric. It does not add a codec number or infer
compatibility with a proprietary storage format.

The fixed input geometry is N8/K32. The publisher owns a private
raw-scale window and an image reservation comprising three
physical beats. Only a matching accepted publication with the
expected layout, exact B and MX addresses, and the declared
128-byte and 32-byte plane sizes can authorize the later stock
bind. A registered diagnostic check separates those events.
The scale temporary never becomes part of the stock grant.

The prepared image holds 160 logical bytes. The protected
physical range is rounded to whole memory beats for the guard;
the stock transfer is a fixed 20 × 8-byte raw rank-one load,
not permission to read padding as logical tensor bytes. The
last masked metadata write must preserve the upper physical
half of its beat. Each selected stock LMEM receives the same
canonical B then MX bytes; a physical load witness is separate
from the exact accepted write footprint.

The captured scratch identity remains active through the
original waited-for host result, matching board-owner drain
attestations and true group retirement. A held offer cannot
be withdrawn. A late wrapper fault can stop new offers or
retain scratch rather than grant reuse. This contract does not
promise rollback, unauthenticated storage integrity, generic
sparse pruning or arithmetic, private-format conformance,
default wiring, or physical HBM operation.

## Configured modeled evidence

The [open AF4S-to-stock B-load service](../../../../docs/project/evidence/b2-wave-16/w16-dxa-af4s-stock-pair-b-load.json) passed **50,936**
checks in **2,008** cycles. A fixed 89-byte N8/K32 frame
produced the exact 128-byte B plane and 32-byte scale plane in modeled
HBM. The masked scale write preserved the untouched upper 32 bytes of
its physical beat. Each selected stock CTA (slots 0 and 2) received 160
checked bytes in local memory and executed one checked load after its
own wake. The original group result and native retirement preceded
scratch release. The test did not read back every local-memory byte
or execute tensor arithmetic.

```sh
make wave16-dxa-af4s-stock-pair-b-load W16_VERILATOR=/path/to/verilator
```

This receipt covers one positive open-format frame. External board
instruction/memory responses and PHY completion are modeled. Failed
publication, default hardware and private formats are not qualified.
