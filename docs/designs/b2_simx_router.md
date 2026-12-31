# Static NoC paths and cycle-level router inputs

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
