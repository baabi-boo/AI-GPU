# Opt-in single-die coherent SoC with guarded modeled HBM

`VX_p2_guarded_rs_single_die_top` connects the existing coherent P2
SoC to the modeled P97 banked guarded RS backing through the P113
registered response owner. It is a separate top, not a new default
backend. Core requests, snoops and responses come from the unmodified
SoC interfaces. The coherent fabric and SLC choose the home slice,
perform lookups and install fills; the adapter does not implement a
second cache or make replacement decisions.

The optional profile uses one 2×1 mesh with two slices. Each SLC has four
sets, four ways and two banks, with the stock PLRU policy. The four-way
configuration satisfies the stock minimum at startup. Each slice uses a
separate eight-set, four-way snoop filter; this avoids an unrelated
directory eviction in the cache replacement test. Slice 0 (partition 1)
owns `[0x2000, 0x2840)`, and slice 1 (partition 6) owns
`[0xffffff00, 0x100000000)`. Grants are not contiguous home mappings:
every admitted backing request still needs the correct hash-selected
slice, lower 64-byte sector and matching partition. The high end is 4 GiB
exclusive. The partition number identifies the backing request, not a
demonstration of active SLC way quotas.

A stock PUTM acknowledgment only acknowledges the coherent request.
For a dirty replacement, FIFO enqueue and dequeue are additional
events. The response owner captures the actual accepted request at the
dequeue boundary, retains its operation and routes only a matching
read completion into the SoC fill input. The backing WRITE and its
completion are observed separately, and the typed write receipt is held
until a distinct acceptance. A later true fill can read the written beat
from the modeled medium. Neither an early write acknowledgment nor a
posted dequeue is evidence of payment or persistence.

The passive board and driver can distinguish a routed request's earlier
NIU ejection from its later post-hash slice acceptance. They check the
full request, sequential handshakes, physical beat and token, and modeled
RS codeword using an independent reference. Scenarios cover the held
earlier READ and an equal-ID peer on the other slice, a warm hit without
a backing read, genuine four-way dirty eviction and refetch, a matching
modeled READ media error with no successful fill, and a wrong-first format
that prevents backing capture. In the wrong-first run the front end accepted
two requests through post-hash admission; neither could reach the backing
owner or produce a fill. The error scenario uses a later healthy read on
the other slice, sequentially on the same physical stripe, not simultaneous
fault service or RS uncorrectable-codeword recovery. The mounted concurrent
peer instead uses a different stripe. Reusing an address and ID after the
paid receipt does not prove ability to detect an indistinguishable stale replay.

External span maintenance, L2 scrubbing and UCIe are disabled in this
profile. The backing lanes still perform their autonomous refresh. This
single-die pre-silicon model does not qualify physical HBM, Chipkill,
timing, bandwidth, persistence, multi-die operation or other default
routes. No assertion is disabled for this integration.
