# Opt-in two-queue EVENT_SIGNAL dry run

`VX_cp_b2_signal_queues` composes the existing AXI-Lite CP register bank,
two ring fetch/unpack/engine paths, the separately verified event owner,
the legacy EVENT_SIGNAL resource, and the legacy completion writer. It
does not fork a scheduler, change the main CP, or attach an MMIO aperture
or device runtime. Configure both rings before using the composition.
Use coordinated global reset only, not the legacy queue-reset bits.

There are separate AXI masters for each read-only command ring, the
write-only event data path, and the shared write-only completion path.
The memory model routes those masters directly; there is no fabric
crossbar, memory coherence, or claim about host visibility outside that
model. Use legal 64-byte command lines and separate aligned event and
completion allocations. Each event writes its low 8 bytes; each stock
completion writes an entire 64-byte line at the configured queue address
and then another at address plus 64. A register sequence increment is not
the second write's terminal AXI handshake.

## Run

```sh
python3 hw/dv/cp_b2/test_cp_b2_signal_queues.py --out-dir "$(mktemp -d)" \
  --verilator /path/to/verilator
```

The pinned asserted simulation checks staged LO versus committed HI on
both queues, AXI-Lite writes in both address/data orders, stable control
readback, global/per-queue enables, distinct accepted reads and writes,
independent backpressure, and physical ring wrap with monotonically
increasing logical tails. It uses normal successful AXI responses and
scores each event and both completion acknowledgments in per-queue order,
including the untouched adjacent bytes. No EVENT_WAIT, resource beyond
EVENT_SIGNAL, queue retirement on hardware, 64-queue configuration, SoC
connection, or Wave 17 milestone completion is claimed.
