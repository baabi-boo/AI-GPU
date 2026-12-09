# Descriptor-owned guarded tensor job

P148 is an opt-in composition above the unchanged P147 pipeline. One
accepted descriptor has a 48-bit source base, a 32-bit compressed byte
count, and separate 8-bit source, compute, and export tags. These are
different identity roles; tags need not have different numeric values.
This profile accepts one job per coordinated reset and does not change
the default GPU build or publish a driver ABI.

The owner issues import, compute, and export in order. A later stage
cannot use an earlier raw VALID, an unmatched ID, or a status without
its matching payment. Import success requires the matching paid receipt
and subsequent original publication. Compute success requires paid tile
and TMEM receipts and all eight write observations. Export success matches its
own tag and the retained compute tag, checks the paid clean load, and
requires the independently paid window result and stock AXI B. Stock
logic preserves its control, data, memory, and timing responsibilities.

The held job result reports its three captured tags, an aggregate status,
a paid-stage mask, and the raw status of each paid stage. The mask bits
from low to high are import, compute, and export. Status 0 is success;
1, 2, and 3 are attributed import, compute, and export failures; 4 is
protocol failure. Do not interpret an unpaid stage's default zero as
success. Wrong or premature response heads are refused. A fault does not
cancel an already offered command or convert unpaid work into a receipt.
A missing or refused terminal may leave the job parked until coordinated
reset; there is no timeout, replay, or rollback contract.

The inner export may already permit a future AXI read while the outer
descriptor result is held. The outer boundary still sends no AR to
the child until its own successful receipt is accepted at a healthy
edge. It preserves a genuinely forwarded stalled AR through later faults,
and leaves any stock R untouched. An upstream-only AR during the closed
gate does not create a stock transfer. The profile admits one real AR;
the original stock window bounds access per beat.

Configure an out-of-tree `aigpu-b2-tile`, XLEN=64 build and run
`make wave16-guarded-tensor-job-unit` for owner-only tests and
`make wave16-guarded-tensor-job` for the actual mounted profile. Both
use pinned Verilator 5.050; set `W16_VERILATOR` to its executable and
`W16_P141_VERILATOR_ROOT` if needed. The mounted test compares all
64 live result bytes against a separately calculated reference, observes
the correct rejection of a readable bad CRC, and injects an actual
matching simulated PHY WRITE failure. It does not establish physical
HBM, board or silicon operation, timing, throughput, or an external ABI.

An isolated generic synthesis check verifies the descriptor owner alone
has no undriven signals or inferred latches. It is not synthesis or mapping
of the mounted pipeline and does not provide area or timing measurements.
