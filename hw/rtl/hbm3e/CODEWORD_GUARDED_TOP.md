# Opt-in guarded HBM codeword path

`VX_hbm3e_codeword_guarded_top` wires the published shared beat guard
directly to the opt-in [two-channel codeword array](CODEWORD_ARRAY.md).
There is one reservation table for all clients and no new codec, scheduler,
payload buffer, or read/modify/write implementation. Nothing is connected
to the default native, AXI, DMA, or other system configurations.

## Boundary

- The requester interface is the shared guard's valid/ready interface.
  For ordinary workloads, opcode 0 reads a full beat and opcode 1 writes
  it using 64 byte enables. Byte 0 is data bits 7:0 and strobe bit 0.
  A partial write reads the existing codeword through the selected lane
  and codec, then the guard merges the corrected bytes and requests a
  full re-encode/write. An all-ones mask avoids the read; an all-zero
  mask is a local no-op. A failed partial read does not write back.
  Operation, original client-local tag, read data, correction, and error
  follow the ordinary guard result. The existing control opcode wiring
  is passed through unchanged; this checkpoint does not attach or
  qualify maintenance walkers or other clients.
- The physical **beat** number is `{row[14:0], bank[2:0], col[5:0], lane}`.
  The two lanes are provisioned in one static format, 0 SECDED (default)
  or 1 explicit RS symbol mode. Both use 512-bit raw data and 576-bit
  codewords, but their media encodings are incompatible. The wrapper
  does not detect, convert, or migrate contents. Unsupported format 3
  is reported as reserved and cannot admit a client operation.
- Every requester accessing the same address must traverse this guard.
  Its reservation covers the complete read/merge/write, ending only
  after the matching native terminal acknowledgment; an early encoder
  result or accepted WRITE command is insufficient. Client result
  retirement is separate: another client can read the newly committed
  beat even while the older writer's result remains held. There is no
  all-client or cross-channel response ordering. An unrelated eligible
  beat can progress on the peer lane while an older same-beat operation
  is waiting. This does not remove head-of-line blocking when the
  guard's one held native offer targets a busy lane.
- The modeled media sees the array's two independent command/return
  ports. A matching 8-bit lane-local token and `phy_cpl_write` direction
  are required for each accepted READ or WRITE. Preserve both lanes'
  reset and token-wrap conditions. This is not the default native PHY
  ABI. No inferred memory update or rollback follows a controller or
  requester result. The modeled sink commits accepted writes at their
  genuine, successful modeled acknowledgments, not at command offer.

Defaults for this wrapper are three clients, 8-bit client-local tags,
and four guard slots. The downstream array holds one operation per
lane. These are verification geometries, not performance claims.

## Verification

```sh
python3 -B hw/dv/hbm_de/run_hbm3e_codeword_guarded_top.py --out-dir "$(mktemp -d)" \
  --verilator /path/to/verilator --yosys /path/to/yosys --negative
```

Both asserted runs use actual guard, array, channel, scheduler and their
selected codec. The scoreboard independently provisions literal media,
checks every byte of each encoded write, commits the **actual** command
bytes at the successful return, and reads from that stored image.
The partial mask changes 16 bytes across all eight 64-bit groups;
independent fixtures and a separate byte-by-byte predicate check both
changed and preserved bytes. A younger read waits for the real older
commit on one lane while a full write and read complete on the other.
Tests also cover duplicate tags on different clients, simultaneous held
client results, a correction observed during a successful merge, a
transport-rejected merge, and zero strobes. Generic synthesis and live
wiring mutations check only this opt-in RTL boundary. They give no
physical PHY, device, system binding, timing, or throughput evidence.
