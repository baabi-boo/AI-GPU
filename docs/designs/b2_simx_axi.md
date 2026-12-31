# Dual AXI4 windows over a shared B2 stack

This opt-in model composes two independently stalled 512-bit AXI4 ports
with the [shared beat guard](b2_simx_guard.md), two native channel
schedulers and one trusted configuration stream. It exercises the
[AXI window pair](../../hw/rtl/hbm3e/VX_hbm3e_axi_window_pair_top.sv)
in isolation. The stock processor, default memory interfaces and runtime
are unchanged.

## Build and run

Use the [tile build](b2_simx_hbm.md#build-and-run). From that out-of-tree
build directory, run the following commands.

```sh
make -j1 -C tests/unittest/simx_b2 run-axi
cat > windows.txt <<'EOF'
service 6 7 1 4 128 1 1
grant 0 0 5 0 8192 rw
barrier
masked 0 0 8 4093 8 001020304050 110011
barrier
read 0 0 9 4093 6
EOF
tests/unittest/simx_b2/obj/axi_replay < windows.txt
tests/unittest/simx_b2/obj/axi_replay --bus < windows.txt > bus.csv
tests/unittest/simx_b2/obj/axi_replay --trace < windows.txt > native.csv
```

Each transfer crosses the 4 KiB boundary and becomes two bursts.
Both write bursts need private read-modify-write. Reading the six bytes
yields `001000004050`. With these service settings the script takes 179
edges for four native reads and two native writes. These are simulated
controller edges with a synthetic external service.

## Workload grammar

The shared [stack commands](b2_simx_hbm.md#workload-format) specify
`service`, `deadline`, `image`, `code` and `fault`. The geometry must stay
at its default of two channels and 2 GiB addressable storage. Physical
images and faults use aligned byte addresses. Traffic may touch arbitrary
byte intervals within that aperture.

| Command | Behavior |
| --- | --- |
| `grant P E T BEGIN END MODE` | Propose the half-open byte interval with permissions `r`, `w`, `rw` or `-`. No permissions tests an invalid replacement. |
| `revoke P E T` | Propose disabling an installed grant. |
| `read P E T A N` | Read N bytes from A. |
| `write P E T A D HEX` | Write one or more bytes at A, low address first. |
| `masked P E T A D HEX MASK` | Enable bytes according to one ASCII digit 0 or 1 per byte. |
| `burst P CHANNEL N` | Limit each burst in this stream to N beats, 1–64. Default 64. |
| `pause P CHANNEL FIRST END` | Delay host response consumption during this half-open interval. |
| `hold FIRST END` | Delay host consumption of management receipts in the same way. |
| `barrier` | Drain the batch, including host replies. Retain the running clock, grants and storage. |

P selects port 0 or 1. T is a caller-selected 8-bit tag or AXI ID.
Configuration tags are independent of IDs, which may be reused.
CHANNEL is `b` for writes or `r` for reads. E is the earliest host
address or proposal submission cycle. D is the earliest payload
submission cycle. It can precede or follow E. All times except the
overall deadline are relative to the batch start. Each set of pauses
must be ordered and disjoint. Streams operate concurrently, including
configuration and data in the same batch. E must be nondecreasing within
each address stream and within the shared management stream. Payload
order always follows the write address order.

A batch needs at least one data or management operation. The command
reader permits at most 65,536 batches. It bounds the sum of management
requests and data beat fragments at 1,048,576. Release times and pause
ends must fit the remaining clock budget at each batch start.

### Results and diagnosis

The default CSV lists decisions in submission order followed by burst
results in port and stream order. Burst addresses are aligned down to
the first participating beat. Each split read returns just the requested
subinterval, with zeros on failed beats. Concatenate parts in increasing
order within a read. Read status lists one entry per beat separated by
`/`. Write status covers the whole burst. A successful earlier beat may
already have committed when a later beat fails.

Each row records four batch-relative cycles. `sent` is the host send,
`admitted` the address or proposal acceptance, `retired` the final
response handshake at the device, and `received` the final host pop.
The chronological outputs use cumulative controller cycles.

* `--bus` records valid upper channel offers, including every stalled
  cycle, and private window results. The transfer bit marks handshakes.
  Address status records burst legality. Config status packs enable,
  allow-read and allow-write as three binary digits. Only a matching
  receipt commits a grant. Window tags 0 and 1 mean read and write.
* `--trace` records [native and physical traffic](b2_simx_hbm.md) behind
  the shared guard. A denial at the window has no corresponding native
  request. A single allowed masked write can have two.
* The diagnostic summary gives elapsed time and per-port cycles open
  and draining. A draining cycle has a pending configuration and at
  least one accepted AXI debt. It also counts corrected window deliveries,
  failed read beats and failed write bursts.

Exit 0 indicates success. A refused grant, AXI error or sticky component
fault gives exit 2. A malformed script, timeout or execution failure
gives exit 1. Discard partial output on execution failure. A revoked port
with pending unaccepted traffic and no later installation cannot drain.

## Model boundary

The reusable [edge models](../../sim/simx/b2/axi) take one snapshot per
clock before any state change. The active pair has fixed 48-bit AXI byte
addresses, 8-bit IDs, 25-bit beat addresses, eight guard slots, eight
native slots per channel and three generation bits per physical token.

* `Bridge` keeps one read and one write burst active. Only full-width,
  unlocked, aligned incrementing bursts within a single 4 KiB page are
  legal. Rejected reads produce zero/error replies for their declared
  length. Rejected writes still consume the declared number of beats.
  Zero strobes do nothing. Standalone full-write policy rejects partial
  strobes. Both paired ports use guarded writes.
* `Window` checks the footprint of each full beat and the permissions
  of the original operation. Write permission permits the guard's private
  read. Unauthorized or malformed operations produce a held local error.
  A foreign guard echo sets a sticky diagnostic. It cannot release a live
  reservation. Finite tokens distinguish mismatches until wrap.
* `Drain` accepts a replacement while old AXI bursts are live. It blocks
  new addresses, permits outstanding payloads and keeps the old grant
  for accepted work until both terminal upper responses transfer.
  Management traffic takes priority at the drain once it arrives there.
* `Coordinator` admits at most one proposal at a time. Overlap is legal
  only if both grants are read-only. A conflict preserves the previous
  grant. Invalid geometry or permissions reach the selected drain and
  clear the grant on receipt acceptance. A malformed selected result can
  block a phase until coordinated reset.
* `Device` exposes these local registers through bounded, registered-ready
  SimChannels for the five AXI streams on each port, one management
  request and response pair, and the two physical links. The interface
  handshakes occur at the device-side FIFO boundaries. A queued address
  that has yet to transfer can reach a later grant. Use a host barrier
  before transferring upstream ownership. This model provides neither
  system-level isolation nor cache coherence.

`Partition` computes page and burst splits in constant space. The host
driver retains a bounded ledger of actual transactions. It requires an
initialized, idle, isolated SimPlatform and unbound host-facing channels.
A timeout leaves the simulated state live for inspection. Tear down the
whole platform before starting a fresh run.

## Evidence

The native suite checks legality, extreme offsets, page splitting,
masked transfer reconstruction, error propagation, revocation and
timeout. The Python suite checks byte and CSV results independently.
The differential suite builds five unmodified Verilator tops with
assertions enabled. It compares the standalone bridge, guarded window,
drain and coordinator under randomized stalls, malformed requests and
bad replies. It also replays live SimChannel traffic through the full
window pair at FIFO depths one and three. Those comparisons include
both upper ports, every visible configuration result and grant, the
fault indicators, every physical command field and encoded write data.
They exercise shared grants, conflicts, delayed payloads, reads held
across grant replacement, corrected data and a double error. The media,
workload generator and SimChannel transport are external to the RTL
comparison. This evidence covers preparatory unit models only.
