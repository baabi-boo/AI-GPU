# B2 fabric collectives and packet ordering

The [collective edge models](../../sim/simx/b2/collective) implement
three unmodified [QoS and collective units](../../hw/rtl/noc/qos_coll).
A separate bounded SimX topology runs overlapping collective groups
over a shared round-robin bus. This topology isolates tree protocol
and reduction order from mesh traversals. Its timing is specific to
that bus. The default processor, NoC RTL and driver remain unchanged.

## Build

From a [configured build](b2_simx_hbm.md#build-and-run), run

```sh
make -j1 -C tests/unittest/simx_b2 run-collective
```

This runs `obj/collective_native` and `obj/collective_rtl`. The latter
uses direct Verilator tops with assertions enabled. Each check samples
one rising edge or one set of signals. A failed comparison reports the
source location and edge number.

## Reorder window

`Reorder` models `VX_noc_pkt_rob`. Each source has sixteen physical
slots indexed by a four-bit sequence. A transfer zero through seven
places ahead of the expected head is in-window. A repeated resident
sequence is a duplicate. Greater distances are stale. Invalid sources,
duplicates and stale flits count as accepted drops. A flush of that
stream blocks a would-be insertion and clears its sequence, valid
bits, epoch, age and sticky timeout. Peak occupancy and maximum gap
age survive a flush.

A registered output can retire and refill on the same edge. Its
`visible()` accessor observes the external valid bit. Underlying
`held` bits persist even after an output drains. This convention also
applies to the collective engine. Counts of retired flits advance
when a new flit enters the output register.

* `inspect` reports combinational readiness and arrival classification.
  `advance` returns the same decision and commits one edge.
* Arbitration first scans for drainable sources with at least eight
  entries, then for any drainable source, using one rotating start.
  A flush of the selected source cancels the transfer that edge.
* Occupancy and peak sample the prior valid map. The acknowledgement
  byte and pending gap reflect the current map. Epochs count actual
  drains across the 15-to-zero boundary.
* A missing head with any resident data ages through 65535. A zero
  timeout setting selects 128. Enabling skip advances a missing head on
  timeout. Concurrent skips produce one increment of `skip_edges`.
* Disabling ordering freezes slots, ages and faults, suppresses the
  fault alert and bypasses the receive window. The one output register
  can still exert backpressure.

An expected head can arrive on the same edge as a forced skip.
With timeout one, send sequence one, leave one empty edge, then send
zero. The raw engine stores zero but advances its head to one. After
one drains, zero remains resident behind the window. The differential
test checks this sequence. A standalone driver can inspect
`skip_conflict` and withdraw the global skip control for that edge
before calling `advance`. The native test exercises this alternate
driver policy. The integrated extension always enables skip.

## Tree arithmetic and group state

`Collectives` models `VX_noc_coll_tree_engine` at eight groups per
site. Configure a group with a parent coordinate, expected child mask,
member mask, root bit, tree depth, operation, reduction, lane type and
optional scatter slice. A nonzero timeout updates **one shared limit**
for that engine. The reset value is 512. The timer increments on prior
gather and wait states. Timeout sets a flag without cancelling the
operation. Reconfiguration clears per-group faults and age, subject
to any concurrent writes to those fields.

Each network contribution is one single-flit request. Tensor reduction
requests are recognized even in an idle group. Other multicast requests
are observed when the group selected by the low three packet-ID bits
is active. The upper ID bit selects the return direction. The source
coordinate is linearized into a five-bit tag. The indicated source must
fit the sixteen-bit membership mask, independently of the physical
geometry. Poison and nonzero even folded syndromes set the group error.
The engine accepts odd syndromes as supplied. It does no lane repair.

The first contribution initializes a 64-byte accumulator. Subsequent
contributions use the [lane arithmetic](../../sim/common/b2/collective/reduction.cpp).
The model operates on integer bit patterns without consulting host
floating-point rounding modes.

| Type | Lanes | Rule |
|---|---:|---|
| INT32 | 16 | Wrapping addition, signed extrema or bitwise XOR |
| INT64 | 8 | Same operations at double width |
| FP32 | 16 | Nearest-even addition, ordered extrema or bitwise XOR |
| FP16 | 32 | Widen, combine, then round or flush to signed zero below the normal range |
| BF16 | 32 | Widen, combine and round to nearest even |

FP32 extrema keep an ordered operand over a NaN, canonicalize pairs of
NaNs, and order negative zero below positive zero. Arithmetic NaNs use
positive canonical encodings. Narrow formats quiet NaNs when widened.
Their XOR also operates on expanded FP32 words before narrowing. The
raw three-bit type encodings five through seven select INT32. The batch
interface rejects those reserved codes.

A root emits downward. Other gatherers emit upward, then either wait
for a return (all-reduce or barrier) or finish. A non-root broadcast
begins by waiting. A return forwards downward only when the site has
children or members. Otherwise the return produces a completion pulse
directly. A downward scatter retains the chosen 32-bit slice in the low
word. A barrier emits the union of member and child masks in the low
sixteen bits. Completed groups spend one edge active before retiring.

The engine is continuously receptive, including while its output is
held. It neither deduplicates child transfers nor waits for a local
operand once all expected children have arrived. Simultaneous local and
network contributions to the same gather both read the old accumulator.
The network payload assignment wins. Two concurrent completions can set
two pulse bits but increment their common operation count just once.
Use the per-group pulses for individual completion accounting.

## Fabric extension

`Extension` composes both engines with the registered
[traffic controls](b2_simx_monitor.md). Its input corresponds to a
single observed mesh flit, site events, credits and optional control
writes. `signals` returns the order acceptance decision, age grant and
collective recognition before the edge. `advance` returns the same
decision while updating all consumers.

* The extension tap always presents a valid input to the tree, even
  with a blocked reorder output and aggregate ready low. Holding a
  flit at the tap may therefore generate repeated tree observations.
  Neither output feeds a packet back into the observed link.
* Tree configuration fixes the depth tag at two. Both ordering and
  collective timeouts use the starvation setting with their respective
  zero-setting rules. The collective engine is at site zero.
* Arbitration requests come from the current site's busy lanes. Escape
  lanes and lanes matching a critical flit's network receive a boost.
  The advisor uses the old congestion mask and the low byte of the
  reported oldest age. Route recommendations are registered. Keep
  the physical input port stable until a request bubble. The stock
  advisor checks a registered hint against the **current** direction.
* Each shaper attempt uses the previous permission. A congestion or
  debt alert adds all three noncritical bits to the class-specific
  throttle mask. The performance bus mixes live indicators, counters
  and historical maxima. Do not interpret it as packet totals.
* Trace capture prioritizes a held collective output over the observed
  input, regardless of collective output readiness. The integrated
  interface exposes reads, clear and resume. Rewind is available only
  on the standalone capture unit.

## Bounded transport

`Forest` connects one `TreeSite` per coordinate to one `TreeBus`.
Configuration, local input, output and incoming flit paths are bounded
`SimChannel` instances. Space returns after the pop cycle. Both links
between a sender and a receiver use the same delay. Cross-site transfer
therefore incurs two link delays and any arbitration or queueing time.
The bus grants one source per cycle in rotating order. It skips a
source if even one destination is full. Fanout reserves all recipients
before consuming the source. A grant counts as one transfer, even for
a root-only result. Each recipient counts as one copy.

`Fanout` arranges members in a breadth-first tree with the root first,
then the remaining sites in increasing index order. A node's members
are its immediate children. A broadcast has no expected contributions
from those children. A scatter here means one selected word of a
reduced payload, consumed at the root. To retrieve multiple slices,
schedule separate groups. No downstream scatter copy is made.

`run` requires a drained platform with the host as sole driver of all
configuration and local inputs. It validates the plans before posting
them and queues one group's configuration per successful cycle. After
all configurations drain, it posts one group at a time to all eligible
local ports together. This prevents a child from racing a parent's
local operand. Configured groups can overlap and contend on the bus.
Reduction order follows actual arrivals, including arbitration ties.
The driver verifies parity, direction, masks, completion uniqueness,
distribution payload and final drain. Root results are available by
group. The root cycle is the grant cycle. The last done cycle records
the last engine pulse, which can precede that grant.

The deadline bounds the entire invocation, including setup, contention
and final drain. A deadline failure throws and may leave outstanding
events. Discard the session after a failed run. Group timers are
independent of that deadline and include waiting while other groups
are configured. They only flag the late result.

## Replay

Build `obj/collective_replay` via the target above. Use one record per
line on standard input. Each payload is exactly 64 bytes written as
128 hexadecimal digits, lowest-address byte first. Multibyte lanes
are little endian. Decimal and hexadecimal masks are accepted.

```text
forest width height capacity latency die timeout deadline
group id operation type reduction root radix participants slice
site node payload
check bytes payload
```

* The first line specifies dimensions 1–4 on each axis, channel
  capacity 1–4096, latency 1–64 cycles per link, die 0 or 1, timer
  limit 1–65535, and a positive 32-bit overall deadline.
* Repeat the group block one to eight times with distinct IDs 0–7.
  Available operations are `allreduce`, `broadcast`, `scatter` and
  `barrier`. Types are `i32`, `i64`, `fp32`, `fp16` and `bf16`.
  Reduction names are `add`, `min`, `max` and `xor`. Type and reduction
  are syntactically required for broadcasts and barriers.
* Site number is `y * width + x`. The participant mask must contain
  the root and fit the geometry. Radix is 1–15. Maximum tree depth
  is seven, counting the root as zero. The slice field is a word
  number 0–15 for a scatter and zero otherwise.
* Provide exactly one site line per participant for an all-reduce
  or scatter, only a root line for a broadcast and none for a barrier.
  End each group with `check bytes` and the expected root payload, or
  with `check none` to report an unchecked value.

A two-site FP32 sum can be generated directly from the build directory.

```sh
python3 - <<'PY' >batch
import struct
print("forest 2 1 1 2 0 128 512")
print("group 0 allreduce fp32 add 0 2 3 0")
for n in (0, 1):
    print("site", n, struct.pack("<16f", *([n + 1] * 16)).hex())
print("check bytes", struct.pack("<16f", *([3] * 16)).hex())
PY
tests/unittest/simx_b2/obj/collective_replay <batch
tests/unittest/simx_b2/obj/collective_replay --trace <batch
```

The default CSV reports root and completion cycles, completed and
expired site masks, comparison status and root payload. `--trace`
writes the cycle, source, target mask, header body, header and data
check bytes and payload for each grant. Both modes print a summary
to standard error. This example returns sixteen FP32 threes. The
upward and downward grants occur at cycles 8 and 14. Both sites have
completed at 16 and the batch drains at 17. Exit status is 0 for a
successful drain, 2 for expired sites or a byte mismatch, and 1 for a
format, deadline, protocol or output error.

## Held-valid replay and mitigation

The standalone `VX_noc_adv_fabric_ext` wrapper combines two ready
signals but supplies the raw valid input to both recipients. The tree
always accepts an eligible contribution. A source that holds a valid
contribution until aggregate acceptance can therefore repeat a
reduction without a fault indication. Reproduce the behavior with
the stock assertion-enabled wrapper and the adjacent control.

```sh
tests/unittest/simx_b2/obj/collective_rtl --blocked-replay
```

1. In a 2×2 wrapper with ordering disabled, configure site zero as
   root of group zero, INT32 sum, child mask 6. On that same edge
   send a single GETS of line zero to fill the reorder bypass.
2. Deassert `rob_out_ready` for one edge. Present a single reduction
   from site one containing a low word of one. The combined ready
   output is low. Hold the flit unchanged through the next edge and
   restore output readiness. Then send a corresponding contribution
   from site two with low word one. The test creates each upward
   flit with an independent leaf engine.
3. Two accepted contributions give **three** observations and a sum
   of **three**. The wrapper's uncorrectable count stays zero. No
   group fault or timeout is signalled by the model.
4. In the second trial keep the contribution outside the wrapper
   during that blocked cycle. Both implementations give **two**
   observations and a sum of **two**, at the same accepted cycles.

For a standalone bypass connection, keep the reorder output ready or
buffer inputs externally until bypass space is available before
presenting valid to the tap. The latter requires a prior space
guarantee. Do not withdraw an already asserted valid flit on a
ready/valid interface. The stock `VX_noc_mesh_top` fixes the bypass
output ready high, disables ordering and never configures a tree.
That wiring excludes the demonstrated stall sequence.

The advisor port constraint above concerns a simulation assertion.
For example, switching from local ingress with a legal registered east
hint to north ingress can check that old hint as a north-to-east turn.
This does not establish a routing fault. Leave a bubble with the old
port selected before switching ports. The mesh keeps this port local.

## Verification scope

Direct comparisons use a 2×2 geometry, eight groups at site zero and
the stock extension's configured trace depth of 64. They include
48,000 randomized reorder edges plus gap, collision and drain controls,
8,192 tree reductions across all raw type and reduction codes plus
38,000 mixed edges, and 22,000 extension edges plus the two directed
bypass trials above.

The native suite also checks FP32 addition against 131,072 host
binary32 lane operations and both narrow conversions on every input
encoding with equal-operand extrema. A 4×4 run with depth-one queues
and four-cycle links overlaps eight groups. It drains in 231 cycles
with 107 grants and 156 copies, 1,004 site stall cycles accumulated
across sites and 484 skipped blocked sources. The CLI tests construct
independent operands, root values and recipient counts. These
multisite experiments measure the bounded tree workload. Direct RTL
comparisons cover individual engines and the extension, with no
claim of whole-system collective execution or routed mesh latency.
