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

Directed native evidence is pending.
