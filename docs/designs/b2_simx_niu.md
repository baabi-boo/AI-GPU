# Coherence terminals on a registered NoC link

This opt-in timing model connects two B2 network interfaces back to back.
It uses the SimObject event wheel, bounded channels in both directions and
a standalone Verilator comparison with the unmodified
[NoC fabric](../../hw/rtl/noc/fabric). Every injected flit crosses the link
once. Destination and multicast fields travel with the packet. The direct
link performs no routing, replication, directory lookup or memory access.
The stock processor and runtime stay unchanged.

## Build and reproduce

Use the [configured tile build](b2_simx_hbm.md#build-and-run). From the
build directory run the native and differential suites together, or
select either reply schedule on the same Verilated transmitter.

```sh
make -j1 -C tests/unittest/simx_b2 run-niu
tests/unittest/simx_b2/obj/niu_rtl --streaming
tests/unittest/simx_b2/obj/niu_rtl --serialized
tests/unittest/simx_b2/obj/niu_rtl --escape-gap
```

The two ACK commands each use node 4 in a 3 by 2 coordinate space,
eight initial credits per virtual channel, no refunds, idle other inputs
and no injected errors. Each submits one shared data reply at cycle 0,
then holds an ACK with packet number 2 until accepted. The transmitter
queues are initially empty. The first schedule offers the ACK at cycle
1. The second starts at cycle 2. The driver compares every valid output
bit and each ready, stall, injection and empty-credit signal on all
twelve sampled edges. Cycle 0 is the first edge after reset.

| Mode | Accepted ACKs | Edges with ACK on the link |
| --- | ---: | --- |
| `--streaming` | 1 | 4, 5 |
| `--serialized` | 1 | 4 |

### Single reply admission proposal

**Open RTL issue.** In
[`VX_noc_coh_bridge`](../../hw/rtl/noc/fabric/VX_noc_coh_bridge.sv#L318)
a new non-data reply drives the single-flit output while the previous
data tail occupies the shared input. The upper port deasserts ready
at line 397, but
[`VX_noc_niu_tx`](../../hw/rtl/noc/fabric/VX_noc_niu_tx.sv#L124)
pushes every valid single reply into a non-full queue. The producer
holds the unaccepted ACK, which is queued again on the next edge.
Longer data stalls can expose further copies. The streaming result
above reproduces the erroneous behavior on the raw RTL and raw C++
model. Passing the comparison means the two agree.

**WORKAROUND:** select `Setup::serialize_replies` for a source that
waits until the previous reply's last beat enters the serializer
queues. This schedule leaves the input idle for every owed tail.
The default is streaming. The native driver rejects an extra
delivery, and the raw transmitter counts unaccepted copies in
`overlapping_responses`. Neither schedule changes RTL.

A separate RTL revision should qualify the single-flit valid condition
with an idle data serializer. Keep the upper ready logic aligned with
the selected queue. Verify that a stalled data tail plus a held ACK
produces exactly one ACK under every queue-full combination. Recheck
both tops, affected clients, timing and parity before replacing the
raw reference behavior.

The affected sources match the bytes at verified revision
`ce1cf80364fee7dd68791e830054ed94967c81d9` in the
[W15 record](../project/evidence/b2-wave-15/summary.json). Their SHA-256
values are also pinned by the later
[guarded SoC runner](../../hw/dv/noc_coherence/sim/run_p2_upper_clean_release_guarded_rs_soc.py#L363).
Changing either invalidates direct evidence transfer. The checked-in
[Xilinx](../../hw/syn/xilinx/dut/catalog.mk) and
[Yosys](../../hw/syn/yosys/dut/catalog.mk) DUT catalogs have no NoC leaf
for Beacon. This proposal requires its own qualification work.
The terminal measurements here establish no chip timing or acceptance
claim.

### Escape gap admission proposal

The separate `--escape-gap` command exercises
[`VX_noc_niu_rx`](../../hw/rtl/noc/fabric/VX_noc_niu_rx.sv#L200)
directly with the host always ready. It sends an escaped PUTM head
with ID 7, a native single GETS with ID 8, then the escaped PUTM tail.
The receiver has a lock on the escaped request, but the escape queue
is empty on cycle 2. The native single then enters the shared assembly
slot. The sole delivery contains ID 7 with the GETS metadata **as its
write data**. The actual tail is orphaned. The C++ receiver records
a framing fault. The Verilated NIU exposes the corrupted delivery but
hides the bridge's internal fault flag.

The raw receiver preserves this behavior. A candidate RTL change
would reserve the assembly input for the locked escape channel even
when waiting for its next flit. Check for backpressure cycles and
progress under delayed tails, then repeat component and mesh parity
with updated source evidence. The direct duplex transmitter never
promotes traffic to escape. Its transfer checks cannot establish
correct routing through an escape-capable mesh.

## Wire formats and protection

The [record library](../../sim/common/b2/noc) uses little-endian arrays
of 32-bit words with the valid bit at the top. Canonical absent packets
pack to all zeros. Unpacking ignores data when valid is clear and
rejects nonzero padding outside the record width.

| Record | Bits | Payload |
| --- | ---: | --- |
| `RequestBits` | 659 | 48-bit address, sector and operation metadata, compare operand and up to 64 bytes |
| `SnoopBits` | 83 | target, 16-bit receiver mask, address, probe type and data request |
| `ResponseBits` | 592 | source, destination, address, grant, sectors, error state and up to 64 bytes |
| `Frame` | 590 | 61-bit header body, 512 data bits and two 8-bit check fields |

The [formatter](../../sim/common/b2/noc/payload.cpp) preserves the full
five-bit source and destination IDs inside the coherence payload.
Coordinates are mesh-local. Home selection hashes 256-byte granules
with a one-bit offset for dual-die placement. A writeback, atomic,
tensor reduction or data reply carries a second 64-byte body. The
assembly stage zeros the unused body of a single packet. A poisoned
reply header propagates to both poison and uncorrectable status.
Snoops have no payload field for this status, so consult the link and
decoder counters independently.

The formatter stamps the low payload word. Before transmission the
[encoder](../../sim/common/b2/noc/protection.cpp) replaces that check
with folded Hsiao parity across eight lanes and installs header protection.
For unicast with a free receiver mask, a four-bit lane tag plus the
`0xa55` marker lets the receiver locate a single bad bit across all
512 payload bits. The decoder strips a recognized tag without restamping
the header. Restamp a decoded header before retransmission.

An optional eight-byte sideband supplies independent checks for the
standalone decoder. The timed receiver uses the folded wire format.
Without tag or sideband, nonzero upper lanes can make a data syndrome
ambiguous. Two flips in equal bit positions of different lanes can
cancel in the folded check. The single- and double-bit exhaustive
payload tests apply to tagged unicast. The selector in `Setup::injection`
applies to every launch. A zero value disables it. Other values follow
the [encoder's injection mapping](../../hw/rtl/noc/fabric/VX_noc_flit_ecc_enc.sv).
The cable flags every header syndrome and marks poison on even nonzero
syndromes. It never recodes in flight.

## Host use

[Workload and Report](../../sim/simx/b2/noc/traffic.h) drive a
[Duplex](../../sim/simx/b2/noc/device.h) after platform initialization
and elaboration. The following fragment assumes a caller that finalizes
the platform on both success and exception.

```cpp
using namespace vortex::b2::noc;
std::array<Setup, 2> nodes{};
nodes[1].node = 1;
nodes[1].serialize_replies = true;
Duplex link("lanes", Geometry(2, 1, 4), nodes, 2);
vortex::SimPlatform::instance().reset();
Workload workload;
Request packet;
packet.op = Operation::put_modified;
packet.data[0] = 0x53;
workload.transmit[0].requests.push_back({0, packet});
workload.backpressure[1].push_back({0, 16, {true, false, false}});
auto report = run(link, workload);
auto event = report.ports[1].delivered.requests.at(0);
```

`event.cycle` is the host receive cycle, at least 16 in this example.
The input streams have independent nondecreasing release cycles.
One packet per stream per cycle may enter the host channels.
Holds are ordered disjoint half-open intervals, with a mask for the
affected streams. All times are relative to this run. A deadline is an
exclusive bound on observing the final drain, from 1 to 4,294,967,295.
Configure any rectangular grid with axes from one through four,
a registered link delay of one to four and host capacities 1–4096.
The direct configuration accepts two, three, four or eight initial
credits. The raw state machines allow two to sixteen, including settings
where valid credits outnumber receiver slots and a full receiver drops a
flit.

Each of four transmit queues holds four flits. The serializer can owe
both a request tail and a reply tail. The scheduler locks the selected
queue across a multi-beat packet. A second network can therefore stall
behind a locked queue waiting on credit. Response and data have weighted
tie breaking, with an optional age boost. Five ejection FIFOs arbitrate
between native traffic and escape traffic remapped to a coherence
stream. An empty escape queue permits native service even under an
escape lock, as the [gap test](#escape-gap-admission-proposal) shows.
Every physical pop returns one credit on its original channel. A full
queue remains full for this edge even with a simultaneous pop.

A request released at cycle 0 on an empty link reaches the transmitter
input at cycle 1. A single-flit request reaches the registered cable
input at cycle 3, then the receiver at cycle 3 plus link delay. Host
delivery follows two cycles later. Return credits incur the same
link delay. One extra transport slot absorbs a same-cycle pop without
borrowing its space. The same-domain timing model uses positive-delay
SimChannels for every module crossing.

The optional observer receives pre-edge samples after host service.
It can inspect all three host streams, link traffic, returned credits,
ECC pulses and counters. The samples are reused on the next cycle.
The raw counters accumulate across runs until reset. The report uses
per-run totals. `offered` counts host send attempts including full-channel
stalls, `admitted` counts accepted upper messages and `withheld` counts
visible host packets delayed by holds. A credit stall is a cycle in
which any queued network lacks credits. Different reply classes can
reorder. Match replies by transaction fields, never arrival position.

Start a run only with unbound host ports, a quiescent platform and
balanced credits. A successful return drains internal state, all
scheduled channel events and reverse credits. Finalize a failed run
before constructing another topology. Never reset outstanding traffic.

## Evidence boundary

The [differential suite](../../tests/unittest/simx_b2/noc/niu.cpp)
compares six stock tops with assertions enabled. It exercises both
protection units, the bidirectional coherence bridge, each NIU half
individually, and both directions of the connected transmitter, one-stage
link and receiver with five injection settings. The generated tops use
the coordinate and credit settings above. The
[native controls](../../tests/unittest/simx_b2/noc/native.cpp) also
check bit-field rejection, malformed assemblies, exhaustive tagged
payload faults, exact delivery, echo wiring, drain, deadlines and
saturation across all supported direct link delays and credit depths.
These are component tests under generated traffic. No processor or
application speedup follows from them.
