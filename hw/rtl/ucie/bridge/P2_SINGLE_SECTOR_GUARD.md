# Lower-sector admission for the opt-in coherent HBM profile

P114 connects the stock single-die P2 SoC to guarded modeled HBM. Its
backing port accepts lower 64-byte sectors, but that is too late to enforce
the profile when the stock cache can hit. The stock SLC has a 128-byte
tag, one 64-byte encoded data word per way, and reconstructs a victim's
address at the line base. This guard does not turn it into a two-sector
cache. It enforces the existing restriction before any stock lookup.

The optional top composes the unmodified P114 top and a two-port guard.
It forwards only unpoisoned lower-sector GETS, GETM and PUTM with the correct
physical source, lower sector mask, frozen home hash, trusted partition and
a complete beat inside the mounted grant. Bounds use a widened exclusive
end, so a beat ending at 4 GiB is distinguished from a request starting
there. The successful request is held in a registered slot and offered to
the stock input with the complete original payload; admission does not
reinterpret operands. Outside-profile requests accepted at the public
boundary produce one held local ERR. It preserves the submitted ID,
address and sector bits and returns to the physical input port, with
invalid grant, poison and zero data, without inventing an ECC event. It
does not enter the stock NoC or get a backing request.

There is one outstanding request per physical core port. The owner captures
only on the public ready/valid handshake. A valid stock reply must match the
older physically forwarded owner and have the expected frozen terminal type.
Its original full record is copied unchanged to a registered hold. A reply
offered too early or with inconsistent identity is not consumed; the port
reports a sticky fault. A fault does not revoke a request or response
already advertised. There is no in-band recovery for that head and no way to
distinguish a same-ID, same-address stale replay once a tuple has been reused.

Two lawful stock-bound requests to the same 128-byte line are serialized.
A line remains owned until the older response is accepted by the public
core port. New owners cannot use the same edge as that acceptance. Genuine
simultaneous idle same-line contenders rotate priority. The interlock does
not serialize different lines or local refusals. It keeps same-line
ordinary requests from overlapping the stock synthetic snoop-ack bypass
triggered by a racing PUTM. That bypass is distinct from the original
public WB_ACK. The wrapper passes the stock snoop ports through unchanged.
The profile assumes clients can respond to genuine solicited lower-sector
snoops while an ordinary request is stalled; this was not exercised in the
mounted case. A permanently refused original head can still hold shared
fabric resources. Port-local logic is not general NoC isolation.

No default P2 route, original P114 source, backing write ownership or
physical memory behavior is changed. An original PUTM/WB_ACK still is not
proof of a physical replacement write, write receipt or persistence. A
future writable upper-sector design needs distinct cache data/valid/dirty
identity and original upper victim identity, plus corresponding coherence
review. This checkpoint does not provide that design.
