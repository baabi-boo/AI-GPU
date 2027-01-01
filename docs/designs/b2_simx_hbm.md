# B2 cycle experiments with the HBM controller

The opt-in C++17 model in `sim/simx/b2/hbm` drives complete 64-byte
transactions through the native interface of
[`VX_hbm3e_controller`](../../hw/rtl/hbm3e/VX_hbm3e_controller.sv).
It includes the scheduler and eight independent extended Hamming lanes
per beat. Use the driver to study admission, refresh conflicts, stalls,
return ordering and fault containment. The differential tests use the
repository RTL directly. All SimX processor, Ramulator, runtime and
production RTL paths keep their existing behavior. Results describe
this component boundary only. They do not establish processor parity,
physical PHY timing, a bandwidth target or a wave acceptance gate.

## Build and run

Use a separate build tree with a C++17 compiler, Python 3 and the
Vortex tool directory containing Verilator. From the source root run

```sh
src=$PWD
mkdir -p ../build-b2models
cd ../build-b2models
"$src"/configure --xlen=64 --osversion=ubuntu/focal --profile=aigpu-b2-tile \
  --tooldir=/workspace/vortex-3.0.2/tools
make -j1 -C tests/unittest/simx_b2 run
```

The native executable also builds alone with
`make -j1 -C tests/unittest/simx_b2 obj/hbm_replay`. It uses the timed
SimObject framework. The workload below reads the same beat twice and
injects a transient single-bit error on the second read. A fence waits
for host delivery of the first read. The host accepts no response before
cycle 60.

```sh
cat > reads.txt <<'EOF'
service 12 8 1 8 65536 2 1
pause 0 60
fault 64 1 transient 010000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000
read 0 4 64
fence
read 0 4 64
EOF
tests/unittest/simx_b2/obj/hbm_replay < reads.txt > requests.csv
tests/unittest/simx_b2/obj/hbm_replay --trace < reads.txt > edges.csv
```

The two successful response statuses are `ok` and `corrected`. Both
runs print counters on standard error. Return 0 means all requests
succeeded, 2 reports an error response or a sticky channel fault,
and 1 indicates a workload, I/O or simulation failure. Discard partial
CSV output on failure.

### Workload format

Each nonempty line is one command. Separate arguments with spaces or tabs.
A hash starts a comment. Integers are decimal or prefixed with `0x`.
Addresses are aligned **byte addresses**. Data and encoded payloads are
128 and 144 hex digits respectively with the lowest addressed byte first.
The driver bounds input to 4,096 bytes per line and 1,048,576 commands.
It validates the complete workload before driving the first edge.

| Command | Meaning |
| --- | --- |
| `layout C B G S R L P T` | Optional first command. Set channel count, banks per channel, bank groups, slots per channel, row bits, column bits, token generation bits and tag bits. Defaults are `2 8 4 8 15 6 3 8`. |
| `service R W G P M D Z` | Optional service configuration. Read and write return delays, minimum column gap, maximum pending returns per channel, stored beat limit per channel, transport depth, and whether unwritten reads produce zero. Defaults are `12 8 1 8 65536 2 0`. |
| `deadline N` | Allow the driver to visit cycles 0 through N−1 including the final quiescence check. Default 1,000,000. |
| `pause START END` | Hold the host response sink over this half-open cycle interval. Intervals must be ordered and disjoint. |
| `image A DATA` | Populate beat A with the encoded 64 data bytes. |
| `code A RAW` | Populate beat A with 72 raw codeword bytes. |
| `fault A N read` or `fault A N write` | Fail occurrence N of the chosen direction at A, counting physical accesses from zero. Failed writes retain the prior value. |
| `fault A N transient MASK` | XOR a nonzero 72-byte mask into a read response only. |
| `fault A N stored MASK` | Change the stored bits immediately before the selected read. The upset remains until overwritten. |
| `read E T A` or `write E T A DATA` | Offer a transfer in input order no earlier than cycle E with tag T. Release cycles are nondecreasing. |
| `fence` | Delay the next group until every previous request has returned to the host. |

Configuration, image and fault commands apply before execution regardless
of their placement. Duplicate seeds, multiple fault triggers for a single
direction and occurrence, empty fence groups and impossible fields are
errors. Enabling zero fill does not allocate clean empty beats. A write
that would exceed the sparse image limit returns an error.

### Results

The normal CSV contains one row per submitted transfer in submission
order. The index identifies tag reuse. The lifetime begins when the host
sends to the ingress queue. Admission takes place at the controller edge.
Retirement is the controller response handshake and frees the slot. The
host may subsequently hold that response before receipt.

The trace instead records one line per **visible offer** and per fault
transition. Every transfer cycle uses the pre-edge cycle number. Check
`transfer` before counting commands. Held offers repeat with zero in
this column. Identity means an external tag on requests and responses,
and a channel-local token on physical column commands and completions.
`beat` is a native beat index, so byte address 64 becomes beat 1.
Payload byte order matches the workload. The trace omits idle edges.
The driver calls `Trace::finish` after a successful run to capture status
changes from the final edge. This can append a fault at cycle
`report.elapsed` without reporting an unexecuted handshake.
The summary reports reorder count as the number of response positions
whose submission index differs from their retirement index. Ingress
stalls count full transport cycles while a release is due, sink stalls
count cycles with a visible response during a pause, and fence stalls
count cycles waiting for outstanding requests after the next release.

## Contracts and scope

* The pure `Controller` and `Scheduler` make eligibility decisions from
  old state, preserve a stalled command unchanged, and apply timing
  constraints at the command handshake. The oldest request of each
  bank can participate. Eligible row hits can pass other banks.
  Age-based reservations protect the queue head. Refresh debt rotates
  across banks, distributing a nonintegral period over one sweep.
* A native tag is unique across channels until retirement. Each physical
  request carries slot and generation. A matching return on the issue
  edge is legal. A stale or unallocated return sets a sticky fault.
  The finite generation wraps, so the service must preclude replay after
  a complete generation wrap and purge old returns on reset. A refresh
  miss also faults a channel. Previously issued work still needs its
  returns to drain. Newly admitted faulted-channel requests produce
  errors. There is no automatic retry or implicit correction write.
* The layout from low to high is channel, column, bank, row. Channel
  and bank counts are powers of two with maxima 128 and 256. Group
  count divides bank count. Slots range from 1 to 256, tags use 1–32
  bits, and the complete token fits 32 bits. Row and column fields each
  use 1–32 bits and the aggregate beat address fits 58 bits.
  Standalone RTL module parameters supply the component defaults.
  The C++ timing fields additionally allow controlled component sweeps.
  The two differential configurations below bound the RTL evidence.
* `Stack` connects a timed controller and one independent physical
  service per channel using bounded SimChannel links, each with a
  one-cycle send delay and registered ready. Queue depth is 1–4,096.
  `Media` is a configurable external response source. Its capacity
  bounds pending data commands to 1–256 and retains responses while
  stalled. Reads sample at service acceptance, writes commit there,
  and earliest due responses return first with issue order on ties.
  It checks open rows but does not simulate analog signaling.
* Use `simulate` with an isolated initialized SimPlatform after reset.
  The host observes the boundary between ticks through a read-only
  callback. End a run only after every expected result has been consumed,
  `SimPlatform::idle()` and no pending model data. A platform reset
  retains populated storage and fault occurrence counters. Re-elaborate
  for a fresh image. On timeout or callback failure finalize the
  abandoned context before starting another.

## Verification

`rtl-hbm` compares the controller with Verilated SystemVerilog at every
non-reset rising edge, including command and response payloads, the
physical completion interface, status, token generation, arbitration
and backpressure. A fixed seed covers reordered returns, coincident
returns, injected errors, blocked commands, duplicate tags, invalid
tokens and resets during traffic. It then checks a live SimChannel
write/fence/read workload against the same RTL. The default geometry
covers 47,193 edges including 843 bounded-stack edges. The alternate
geometry has one channel, four banks, two groups, three slots, two
generation bits, a 91-cycle refresh period and a shorter urgency
threshold. It covers 47,832 edges including 1,482 bounded-stack edges.
The exact alternate timing overrides are in the test Makefile.

The native tests separately exercise single-bit correction and every
pair of errors within a code lane, full-width addressing, simultaneous
refresh payment and renewal, storage exhaustion, interrupted queues,
and 1-, 2- and 64-channel workloads. Python drives the executable with
malformed records, raw and decoded images, successful traffic, expected
errors and trace checks.
