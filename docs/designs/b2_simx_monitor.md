# Monitoring and arbitration for the B2 mesh

The [controls](../../sim/simx/b2/monitor) are optional C++ edge models
for the [fabric](../../hw/rtl/noc/fabric) and
[QoS](../../hw/rtl/noc/qos_coll) blocks. They consume sampled activity,
support direct standalone experiments, and return registered advice,
faults and performance counts. Driving these blocks alone does not move
coherence packets through a mesh or change the stock SimX processor.
The [router](b2_simx_router.md) remains independently executable.

## Build

Start from a [configured build](b2_simx_hbm.md#build-and-run).
From the build root run

```sh
make -j1 -C tests/unittest/simx_b2 run-monitor
```

The target builds the native tests and direct Verilator comparisons
with assertions enabled. The corresponding individual build targets
are `obj/monitor_native` and `obj/monitor_rtl` in that directory.

## Sampling convention

`advance` consumes one edge. Read the state before calling it to wire
that state into another unit's input for the same edge. An age award
is combinational, so `AgeMatrix::signals` reports the proposed award
and `advance` returns that proposal while applying the acknowledgement.
The remaining units expose registered outputs and cumulative counters.
A reset restores power-on values. Pass the desired service weights to
`Shaper::reset(policy)` each time, as a call with no argument loads
the default policy. Wire-width errors throw before updating state.

The [activity records](../../sim/common/b2/monitor/sample.h) support
rectangles up to four columns by four rows. Arrays use the first
`geometry.size()` entries, in row-major order. Each node has five
ports and five channels. `SiteActivity::sense` derives a busy bit per
network and the node progress pulse from the current sample. A local
injection, a local ejection or any arriving physical flit counts as
progress. A physical departure alone does not.

`link_number` and `link_source` convert between directed wire indices
and physical site/output pairs. Horizontal pairs in row order precede
vertical pairs in row order. East or south comes first within each
pair. A singleton has no physical links. Local and off-grid ports
never receive link indices.

## Mesh-wide timing

* `MeshWatch` retains each node's prior busy mask and saturating 16-bit
  wait count. Progress or no busy circuits clears the count. An
  unchanged nonempty pattern or a starvation alert ages it. A different
  busy pattern without starvation preserves the count. Escape requests
  compare the old age against a quarter of the configured starvation
  limit with a minimum of four. With a zero limit the defaults are
  32 for escape and 256 for deadlock. Any deadlocked site raises
  escape on all sites. Trip counts increment only on rising edges.
  The diagnostic location uses the first maximum prior age across all
  sites and the first currently busy port/channel there. In a transition
  the oldest site can already have become idle.
* `PerfMonitor` samples cumulative site and link totals. Injection and
  ejection come from the terminals, throughput and conflicts from the
  routers, and the watchdog count from mesh-wide trips. Stalls and
  protection events combine router and terminal totals. A cycle with
  any active physical link contributes one active cycle. Repeatedly
  sampling unchanged link counts does not double count transfers.

## Service and congestion

`AgeMatrix` supports two to 32 contenders. It tracks relative order,
12-bit wait ages, recent consecutive grants, the longest starvation
streak, a service histogram and 16-bit grant counts per requester.
Boosted and starving requests take precedence over warnings. Otherwise,
weighted mode prefers the highest active tier subject to dampening
of repeated winners. Strict mode ignores weights. The oldest eligible
contender wins all pairwise comparisons when possible. Cyclic order
falls back to the lowest eligible index. A grant changes order on
acknowledgement. A waiting request still ages during a refused grant.

`Congestion` computes signed injection imbalance over four to 32 edges
and clipped pressure at each site and virtual network. High and low
thresholds implement four-level hysteresis. A zero field selects its
individual default. The pacing duty updates every fourth edge. The
throttle decision uses the previous duty and a 16-cycle phase offset
by three per site. Throttle-cycle counts observe the prior throttle
mask while per-node statistics account for the newly chosen decision.
Disabled observation clears severity and pacing recommendations while
continuing to sample traffic.

`Shaper` uses one 12-bit committed and peak bucket per site and service
class. Eligibility is evaluated before a refill, then the refill pays
down debt before adding committed tokens. The acknowledged charge
uses that pre-refill classification and the post-refill balances.
A yellow grant charges peak tokens and accrues debt. Strict critical
traffic can be green with insufficient credit. A zero cost means one.
Rate records change nonzero fields only and take effect on subsequent
edges. The per-class color counters count edges with any matching
request. Several same-class green grants on one edge increment that
counter once, though every accepted cost contributes to the token
debit sum. Red decisions count without acknowledgement.

## Recommendation and history

`Advisor` checks minimal routes, XY legality, available credits, queue
pressure and neighbour congestion. A deadlock, existing escape channel,
excess age or elevated pressure after the boost threshold can request
escape. A turn block can also force an escape recommendation. The
directional cost plus hysteresis margin uses 8-bit modular addition.
A hint selects no route by itself and consumes no credit.

`Capture` stores a flit's header, low 64 payload bits, 32-bit cycle
timestamp and four trigger flags. The buffer is a power of two from
eight to 65,536 entries. `at(0)` returns the oldest retained record.
The synchronous read port observes the prior entry on simultaneous
read/write to one address. Clear empties the ring and keeps the cycle
counter at its previous value for that edge.

| Flag bit | Event |
| --- | --- |
| 0 | Valid flit satisfies the active filters |
| 1 | Uncorrectable error trigger |
| 2 | Deadlock trigger |
| 3 | Enabled poison trigger or severe congestion with a valid flit |

An error or deadlock can trigger a synthetic entry without a valid
flit. A fault can bypass capture holdoff. The optional follow count
measures subsequent captured records until freeze. A resume pulse
unfreezes for later edges. Triggers observed while frozen increment
the drop count, including a trigger concurrent with resume.

## Differential scope

The direct comparisons use the unmodified stock units and simulation
assertions. The test instances use a 2 by 2 mesh, five ports, five
channels, depth eight where parameterized, four classes and eight
directed links. The age matrix has 25 contenders, congestion uses
a 16-edge window, and the capture ring holds 64 entries.

| Unit | Edges | Observations in the deterministic run |
| --- | ---: | --- |
| `VX_noc_deadlock_wdt` | 84,000 | 52 trips, diagnostic location, peak wait through saturation |
| `VX_noc_perf_mon` | 10,000 | All aggregate fields with randomized full-width counts and wrap |
| `VX_noc_age_matrix` | 28,000 | 19,657 accepted grants, 12,303 escalations |
| `VX_noc_adaptive_advisor` | 28,000 | 22,387 decisions, 1,164 diversions, 12,833 escape promotions |
| `VX_noc_congestion_ctrl` | 25,000 | 3,277 escalations and 2,603 oscillations |
| `VX_noc_token_bucket` | 35,000 | 1,049 rate updates and 476,436 tokens debited |
| `VX_noc_trace_capture` | 50,000 | 22,939 valid reads and 55 first wraps after reset or clear |

The native tests also check link numbering for every supported
rectangle, saturating and signed counters, directed rate and timing
sequences, all supported age widths and chronological ring reads.
These are component tests. No processor timing or end-to-end NoC
qualification is implied.
