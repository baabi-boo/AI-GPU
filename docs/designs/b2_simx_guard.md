# Byte-granular HBM, shared beat ownership and maintenance

The guarded experiment models three interfaces in the
[HBM RTL directory](../../hw/rtl/hbm3e). The C++ `Guard` brackets native
reads and writes with one reservation for each full physical beat. The
`Guarded` top connects its output to the [native controller](b2_simx_hbm.md)
without extra latency. `ScrubPort` and `Patrol` can occupy one of the client
ports to check and repair previously initialized storage.

The experiment is opt-in. Its timed links represent actual buffering
between model endpoints. The application driver, byte splitter, physical
service and their timing assumptions are host conveniences. RTL parity
is checked at the individual component interfaces. The processor memory
hierarchy, hardware top and runtime keep their current paths.

## Reproduce

Follow the [out-of-tree configuration instructions](b2_simx_hbm.md#build-and-run)
and run the following from the configured build directory.

```sh
make -j1 -C tests/unittest/simx_b2 run-guard
cat > guarded.txt <<'EOF'
service 12 8 1 8 65536 2 1
guard 3 8 8
write 0 0 62 1020
masked 1 0 63 000102 011
barrier
read 2 0 61 6
EOF
tests/unittest/simx_b2/obj/guard_replay < guarded.txt
tests/unittest/simx_b2/obj/guard_replay --trace < guarded.txt > native.csv
```

The first two clients touch the same beat. The second write disables
the overlapping byte and changes the first two bytes of the next beat.
Joining the final read's two fragment payloads gives `001020010200`.
The trace shows which fragments actually need native traffic. In this
case an all-disabled fragment ends locally.

### Replay grammar

The shared [native commands](b2_simx_hbm.md#workload-format) for
`layout`, `service`, `deadline`, `image`, `code` and `fault` apply to the
whole run. The first other command must be
`guard CLIENTS DEPTH TAG_BITS`. Slots and clients are each in 1–64.
Client tags occupy 1–32 bits. A native tag must hold the slot index
(at least one bit), one direction bit and at least one generation bit.

| Command | Action |
| --- | --- |
| `read C E A N` | Read N bytes from byte address A. |
| `write C E A HEX` | Write one or more bytes, low address first. |
| `masked C E A HEX MASK` | Use one ASCII 0 or 1 per byte in HEX, also low address first. |
| `scrub C E A N` | Check each full beat overlapping the byte interval. |
| `pause C FIRST END` | Withhold host response consumption in this half-open cycle interval. |
| `credits C N` | Bound outstanding host fragments on client C for the phase. The default is the smaller of eight or the client's tag count. Maximum 256 or the tag count, whichever is smaller. |
| `fence C` | Wait for all earlier deliveries on C before submitting the next transfer there. |
| `barrier` | Drain every client. Begin a new phase over the same controller and physical contents. |

C is the zero-based client. E is the earliest submission cycle relative
to this phase. All release times on each client must be nondecreasing.
Client addresses may be unaligned. Only complete bytes are accepted.
Writes and masks must fit on one input line. The replay has a single
cycle deadline across phases. Release times and pause intervals must
fit within the budget remaining at phase start. The script admits at
most 65,536 client-phase pairs and 1,048,576 total beat fragments.

Default output lists one row per fragment in phase, client, transfer and
byte order. Each row shows the fragment's absolute byte address, offset
within its transfer, byte count, host tag and four phase-relative cycle
numbers. A failed read fragment contains zeros and has status `error`.
Other successful fragments still carry data. Clients may consume results
out of order. The summary gives absolute phase starts. The optional
`--trace` CSV instead observes the native interface behind the guard and
uses absolute cycle numbers throughout. As with the native executable,
a successful run exits 0. A failed fragment or sticky fault exits 2.
Input or simulation failures exit 1. Discard partial output on failure.

## Component behavior

* The guard grants one eligible request per edge. Admission, dispatch
  and each client's response selection use independent round-robin
  positions. Only tags within the same client must be unique. At most
  one scrub occupies the guard, including an undelivered result.
* Each active slot records the earlier owners of its physical beat.
  Their terminal transitions release the dependency even if a client
  continues to stall. Simultaneous local and native terminals can
  release two dependencies. An offer retains its complete payload
  across backpressure. Writers must share this guard to receive the
  ordering guarantee.
* A partial write first reads the full beat and merges enabled bytes.
  A scrub rewrites a corrected read and finishes a clean read directly.
  A failed read cannot trigger either write. A failed rewrite suppresses
  the correction indication. An empty write mask is a local success.
  The reserved operation code is a local error.
* The guard accepts a trusted reply as early as the native issue edge.
  A wrong-direction reply on a live transaction poisons that operation.
  It still waits for the correct echo while retaining its reservation.
  A stale, unowned or wrong-phase reply sets the diagnostic without
  releasing any real debt. Generation and phase reject bounded replay
  only. Drain before wraparound reuse and reset the whole path together.
* `ScrubPort` grants priority to permit changes while idle. An aligned
  command needs the installed ticket and beat. Invalid intent returns a
  local refusal and leaves the permit intact. The guard receipt must
  have the correct tag, scrub kind, zero payload and a consistent
  correction/error combination. The receipt can only match after guard
  admission. A foreign echo is diagnosed and cannot discharge it.
* `Patrol` walks one authorized aligned interval of at most 2 GiB, with
  8-bit run tags and permit tickets. It counts elapsed active cycles with
  saturation, including paused or stalled cycles. A pause, foreground
  activity or a stopping condition may revoke an unused permit. A
  command already offered runs to completion. A failed beat stops the
  walk at the first unconfirmed address. A completed range takes priority
  over simultaneous stop, time or attempt limits. Inspect the receipt
  for the stopping reason and all three counters.
* `Walker::attach` binds an otherwise unused client before platform
  reset. The foreground indicator is a registered stream of level
  changes. Controls wait in their FIFO until the patrol is active.
  Drain controls, summaries and other client responses and check
  `!walker->view().busy()`, `!stack.pending_data()` and platform idle
  before reset. The convenience `execute` driver owns every host client
  and rejects a topology with an attached walker.

## Test scope

The Verilator target builds four unmodified modules with assertions.
It compares a four-client, five-slot `VX_hbm3e_beat_guard` for 25,000
edges, default `VX_hbm3e_guarded_top` for 18,000 randomized edges plus
2,113 live stack edges, `VX_hbm3e_guarded_scrub_port` for 18,000 edges
and `VX_hbm3e_guarded_scrub_patrol` for 42,000 edges. The latter
includes all seven stopping reasons. Native checks separately compare
strided writes to a 48-by-61-byte array against a byte reference,
exercise a background walker alongside foreground writes, and check
faulty read-modify-write transactions. The Python tests replay
multi-client commands through the executable and verify data, trace
ordering, partial failures and malformed input handling.
