# Static NoC paths and cycle-level router simulation

The [router library](../../sim/simx/b2/router) models the ingress and
resource tracking in the [B2 router RTL](../../hw/rtl/noc/router).
It uses the canonical flit records shared with the
[coherence terminals](b2_simx_niu.md). The state machines below are
local to one router. Their public functions expose pre-edge signals and
clocked updates to support standalone comparisons. The ingress test
drives grants externally. It does not simulate switch arbitration, a
complete fabric or a processor.

## Reproduce the comparisons

Use the [configured tile build](b2_simx_hbm.md#build-and-run).
From that build directory run

```sh
make -j1 -C tests/unittest/simx_b2 run-intake
```

The native binary can also be built independently with
`make -j1 -C tests/unittest/simx_b2 obj/intake_native`. Both executables
are under `tests/unittest/simx_b2/obj`. Generated Verilator files stay
in this build tree.

## Static packet paths

A [Tree](../../sim/common/b2/router/path.h) is a loop-free plan for
one packet head. The mesh is rectangular with one to four columns and
one to four rows. Node numbers increase east and then south. Mask bit
zero is the northwest node. Ordinary unicast finishes the X dimension
before moving in Y. An explicit escape starts in Y. For multicast, the
router intersects the target set with the XY regions of its outputs.
Each destination belongs to exactly one output at every hop. The
injected header supplies the source coordinate. A nonempty multicast
mask supplies the destinations independently of any nominal target.

A multicast need not branch immediately. A hop with only one output
retains the complete target set. A fork emits a restricted mask onto
each output, rewrites a branch of one target as XY unicast and updates
the protected header. `Tree::path` returns only the physical moves to a
receiver. `order()` enumerates routers in breadth-first order, each
with its input, predecessor, assignment, target set and depth.
Malformed heads, escape multicast and out-of-grid recipients are
rejected. Raw hardware comparisons can instead use
[Location](../../sim/common/b2/router/routing.h) to observe perimeter
clamping and illegal turns on arbitrary wire fields.

## Link demand

[LinkBudget](../../sim/common/b2/router/budget.h) maps raw heads or
groups of coherent messages to injection, physical link and ejection
volumes. A load can be repeated with a 64-bit multiplicity. Groups
commit together. If one packet fails validation or an aggregate would
overflow, existing totals stay unchanged. For coherent messages the
formatter selects the destination by opcode, address or snoop mask.
The request or response source must map to the injection node.

```cpp
#include "b2/router/budget.h"
using namespace vortex::b2::noc;

Geometry mesh(3, 2, 8);
LinkBudget budget(mesh);
Messages traffic;
traffic.request = Request{};
traffic.request->op = Operation::put_modified;
traffic.snoop = Snoop{};
traffic.snoop->op = Probe::shared;
traffic.snoop->receivers = (1u << 2) | (1u << 5);
traffic.response = Response{};
traffic.response->op = Reply::shared;
traffic.response->destination = 5;
budget.add(0, traffic, {}, 7);
auto bound = budget.bottleneck();
auto crossing = budget.vertical_cut(2, true);
```

The writeback at address zero stays local. Each snoop travels east
twice, then branches at node 2 to local and south. Each data reply
carries two flits on three physical links. Seven repetitions require
35 injected flits and 42 delivered flits. The two multicast recipients
share a path, giving 63 physical link traversals instead of 77 with
independent unicasts. The eastbound cut before column 2 carries 21
flits. The busiest port is the injection at node 0 with 35 flits.

`bottleneck()` returns a lower bound for a fixed set of paths at one
flit per port per tick. The absent egress denotes injection, and
`Direction::local` denotes ejection. `exceeding(ticks)` ranks ports
which require more capacity than that budget. Per-class counts use
the original requested quality. The calculation omits contention
timing, propagation, retransmission, promotions and NIU anomalies.
It cannot predict a sustained application throughput.

## One edge of the router inputs

[Round-trip timing](../../sim/simx/b2/router/intake.cpp) covers five
input ports with five independent queues per input and five output
credit pools per port. Each queue holds 4, 8 or 16 flits. One call to
`signals(boost)` reads every head, route request, allocation request,
switch request, multicast assignment and credit return before the
edge. The caller resolves contenders against those values, determines
which tails release ownership with `releases`, then calls
`advance(arrivals, resolution)` once.

1. Queue heads reflect stored entries only. A full queue may refill
   while its head retires. An empty queue can advertise cut-through
   eligibility, but the arriving packet cannot retire on that edge.
2. A route binds the selected output and channel. Multicast checks
   reservations across all destinations on the chosen channel.
   A waiting circuit can switch to escape after a watchdog nomination.
   A locked circuit survives holes between flits. A retiring tail
   initiates drain and releases its identity.
3. Retirement consumes one head per granted circuit. Upstream
   credits are registered from accepted pops. The independent
   downstream pools consume at most one credit per port and accept
   a return on each virtual channel. Availability tests use the
   pre-edge balance. An empty pool cannot send using a simultaneous
   return.
4. Age saturates at 4,095. Boost raises one class and escape receives
   critical priority. A zero boost threshold disables boosting. A
   zero starvation limit means 256 cycles. The watchdog registers
   a warning by port and nominates at most one longest-waiting
   eligible contender. It checks for some available escape credit
   and some unreserved escape output independently. A four-cycle
   cooldown follows each nomination.

Width errors in the aggregate inputs reject the update before
modifying any lane. In-range violations have hardware-specific
behavior. Invalid virtual networks, queue overflow and underflow,
framing and sequence errors, excess packet length, illegal turns,
atomicity violations, header errors, uncorrectable data and credit
faults contribute sticky status. Ingress skips checks on poisoned
flits and treats zero check bytes as absent. An uncorrectable folded
payload syndrome sets poison. The router does not repair payload bits.

## Evidence and limits

The direct comparisons use Verilator with assertions on the stock
sources. The local and west route instances use node 4 in a 3 by 2
mesh. Queue and credit depth are eight.

| Unit | Directed and randomized coverage |
| --- | --- |
| `VX_noc_input_vc_buf` | 22,000 edges, 4,023 simultaneous full refills, 4,162 multi-queue retirement edges, wrapped payloads and sticky diagnostics |
| `VX_noc_route_comp` | 8,121 trials on each of two ports, including route fields, multicast masks, legality, lookahead, distance and counters |
| `VX_noc_credit_ctrl` | 14,107 randomized edges with 8,680 paired sends and returns, then 65,551 edges through counter saturation |
| `VX_noc_escape_vc_ctrl` | 25,125 edges, 2,489 starvation trips and 3,755 promotions |
| `VX_noc_vc_state` | Wired to local queue, route and escape instances for 17,512 edges with 3,334 complete packets and 1,812 promotions |

Native checks cover every unicast pair in every supported rectangle,
all 65,535 nonempty multicast masks from node 5 on a 4 by 4 mesh,
length limits and sequence wrap, occupancy limits, explicit malformed
traffic and overflow rejection. Illegal turn requests are disabled
before the assertion edge in direct route comparisons while their
combinational decisions are checked. Credit and buffer assertion
violations are exercised on the native model only. The evidence
applies to these component configurations and stimuli.

## Complete router and link replay

The [five-port router](../../sim/simx/b2/router/router.h) combines
those input pipelines with arbiters, an output allocator, multicast
replication, a crossbar and output registers. The standalone driver
terminates its links in bounded credit pools. One invocation represents
one site, with no neighbouring routers, processor or external memory
in the loop.

```sh
make -j1 -C tests/unittest/simx_b2 run-router
cd tests/unittest/simx_b2/obj
data=$(printf '%0128d' 0)
./router_replay --trace <<EOF
router 3 2 4 8
policy 1 2 4 8 32 256 0 1
delay 1 3
hold 1 5 32
packet 0 4 3 2 4 5 7 0 16 1 $data
packet 0 3 0 1 3 4 8 0 1 1 $data
EOF
```

A native-only build needs the target `obj/router_replay`. The example
sends a 16-flit packet east and an independent request from the west
to the local output. The east sink consumes every flit immediately.
Its credit returns become eligible three edges after receipt and
pause during the indicated half-open interval.

### Controls and records

Each line holds one record. Numbers are unsigned decimal or `0x` hex.
The payload is exactly 128 hex digits in increasing byte order.
Port numbers 0 through 4 mean north, east, south, west and local.
Channel numbers 0 through 4 mean request, snoop, response, data and
escape. The first line declares the rectangle, site and queue depth.
Other controls apply to the whole experiment regardless of placement.

```text
router X Y NODE DEPTH
policy LOW NORMAL HIGH CRITICAL BOOST STARVATION STRICT ESCAPE
isolate BIT
delay PORT EDGE_COUNT
hold PORT FIRST END
deadline EDGES
packet RELEASE PORT CHANNEL QUALITY SRC DST ID RECEIVERS LENGTH INTERVAL PAYLOAD
raw RELEASE PORT HEADER HEADER_ECC DATA_ECC PAYLOAD
```

* Each control except `hold` appears at most once, per output in the
  case of `delay`. Delay defaults to one and must be positive. Holds
  are disjoint, in increasing order per port, within the deadline.
  Default policy is `1 2 4 8 32 2048 0 1`. The deadline defaults to
  one million edges and is limited to 2^32.
* `packet` builds one to sixteen framed, protected flits with repeated
  payload and incrementing sequence. A nonzero receiver mask requests
  multicast. All set bits must name sites in the mesh. An escape
  packet cannot specify a mask. Inputs are typed as flits, so the
  driver does not assign a coherence meaning to the payload.
* `raw` preserves the supplied 61-bit header body and two check bytes.
  This accepts malformed framing and illegal turns for diagnosis.
  Input channel IDs must still be assigned. Each input permits at most
  2^20 flits, ordered by nondecreasing release edge. Packet intervals
  are positive. Each input offers at most one flit per edge, in file
  order, with a separate initial credit balance per channel. A blocked
  first flit delays later flits on that physical link.
* The CSV contains incoming and outgoing activity. The credit column
  is a five-bit vector traveling opposite the corresponding data path.
  An `input` row has an upstream flit and/or downstream refunds. An
  `output` row reports a registered flit and/or upstream refunds.
  With `--trace`, a `launch` row records the crossbar value entering
  that register, and standard error includes per-edge decisions.
  Busy and completed masks use bit `5 * port + channel`.
* Standard error ends with per-port event counts, pending resources,
  performance counters and completion status. Exit 0 requires all
  pending work and refunds to drain without a protocol fault.
  Exit 2 reports a timeout or a detected fault. A watchdog warning
  alone is advisory. Exit 1 reports an invalid input or an execution
  error.

### Allocation and arbitration order

On every edge, an input arbiter nominates at most one eligible
unicast from each port. Five output arbiters independently choose
from the nominees. Only a winning output advances its input arbiter.
Both passes use the candidate's priority and age. Escape and
starvation use a separate rotating cursor. Strict critical service
bypasses deficit charging. Otherwise the highest nonempty eligible
class wins, with round-robin service inside the class. When every
requesting class has exhausted its quota the next accepted grant
reloads all deficits and consumes one unit. A zero weight selects the
one-based class number. The switch sees priorities that may already
have been raised by the channel tracker.

A single multicast source may transmit remaining branches onto unused
outputs with available credits and no conflicting lease. A partial
send tracks its residual mask and locks the packet while valid.
The crossbar derives child masks, destination coordinates and updated
header check bytes. The output register captures the resulting flit
and its independent protection diagnostics. The caller sees it on
the next observation.

Finally, prospective unicast owners compete for free output channels
after masking the multicast reservations. Selection considers escape,
starvation, strict critical service, class, boost and a rotating
25-lane tie breaker per output channel. An old lease cannot be
reassigned on the edge that releases it. The counters distinguish a
lost output arbitration from unavailable credits and blocked leases.
[Performance](../../sim/common/b2/router/counters.h) packs the ten
32-bit counters in hardware order. `Accumulator` widens modular
differences into checked 64-bit totals. Start a new accumulator after
a reset and sample before any field advances by 2^32 events.

### Multicast admission hazard

The direct comparison against
[`VX_noc_router_top`](../../hw/rtl/noc/router/VX_noc_router_top.sv)
at revision `d14d93c72` includes this reproducible non-draining case.
The router is node 4 of a 3 by 2 mesh with depth eight.
From the configured build's `tests/unittest/simx_b2/obj` directory run

```sh
./router_rtl --waiting-multicast
data=$(printf '%0128d' 0)
probe() {
  ./router_replay --trace <<EOF
router 3 2 4 8
deadline 24
isolate $1
packet 0 4 1 0 4 5 0 0 1 1 $data
packet $2 3 1 0 3 5 1 48 1 1 $data
EOF
}
probe 0 2 || test "$?" -eq 2
probe 0 3
probe 1 2
```

A unicast from local to east holds the snoop lease when the west
multicast routes on edge 3. The multicast waits. On edge 4 both
branches can transmit. The fork sees a valid waiting multicast and
completes the flit, retiring its input. In
[`VX_noc_vc_state`](../../hw/rtl/noc/router/VX_noc_vc_state.sv) the
multicast tail only releases a circuit already in the fork state.
The circuit transitions from wait to fork with an empty queue. All
credits return, but bit 16 of the busy mask remains set at the
deadline. Delaying the west release by one edge avoids the overlap
for this particular pair.

`isolate 1` enables a conservative external source barrier. While a
multicast head is due, allow continuations of previously started
packets and block new heads until the router and credit pools drain.
Admit one multicast, in rotating port order, and withhold other heads
until it too drains. Each source in this mode must contain complete
packets with contiguous fragments and matching identity and sequence.
A hold or a missing future frame can keep the barrier occupied.
The default `isolate 0` leaves all admission decisions independent.
Both schedules drive the same unmodified router.

| West release | Isolate | Flits delivered | Cycles | Active circuits at end |
| --- | --- | --- | --- | --- |
| 2 | 0 | 3 | 24, deadline | 1 |
| 3 | 0 | 3 | 8 | 0 |
| 2 | 1 | 3 | 11 | 0 |

The last case incurs four pre-admission wait edges, five exclusive
edges and four inhibited west offers. Waiting and exclusive durations
are aggregate barrier occupancy, including useful work. The inhibited
counter measures per-input offers withheld despite sufficient credit.
Delayed counts only insufficient credit. This workaround uses global
knowledge of a single router and its synthetic endpoints. It does not
establish correctness of a larger fabric or propose an RTL fix.

### Scope of the router comparison

Seven additional direct comparisons use unmodified stock RTL with
simulation assertions enabled. The arbiter receives 32,000 edges of
changing priority weights, ages, escape requests and acknowledgements.
The virtual-channel and switch allocators each see 12,000 edges with
independent grants, credits, holds, competing requests and changing
policy. The multicast fork, crossbar and output registers share 12,000
more edges with randomized selectors, masks, stalls, parity and branch
availability. The tests check winners, reservations, deficits, child
masks, every registered flit bit and event counters.

The integrated top receives the actual source offers and downstream
credit returns from the standalone driver. Every cycle is checked
against the pre-edge output including refunds, all port flits, busy
state, alert and all ten performance counters. A final observation
follows the last edge. Twenty-four unicast runs account for 91,622
flits over 50,070 cycles, with gaps, response holds and delayed
refunds. A separate mixed workload sends 500 multicast packets
alongside unicasts and compares both raw and isolated admission.
Native-only checks cover every site in all supported rectangles at
depths four, eight and sixteen, modulo counter extension, malformed
input, stalled completion and invalid crossbar selections.
