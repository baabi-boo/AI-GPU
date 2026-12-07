# Optional B2 CP local address geometry

`VX_cp_b2_queue_aperture` decodes a **full 16-bit CP-local byte address**.
The opt-in local aperture is 8 KiB aligned and zero-based. This does not
move or replace the legacy 4 KiB window, create a register bank, or enable
any hardware queues. A future caller must supply the full local address;
passing only its low bits would lose information before this decoder.

| Local bytes | Geometry |
| --- | --- |
| `0x0000–0x003f` | Stock global block |
| `0x0040–0x00ff` | Reserved; no hit |
| `0x0100–0x0fff` | Stock queue blocks 0–59, stride `0x40` |
| `0x1000–0x10ff` | Opt-in queue blocks 60–63, same stride |
| `0x1100–0x1fff` | Inside the larger aperture, but reserved |
| `0x2000–0xffff` | Outside; no hit or low-address alias |

Only four-byte-aligned word starts hit. `global_hit` and `queue_hit`
are disjoint; `in_aperture` alone is not a register hit. `queue_id` is
valid only on a queue hit; on a global hit or miss it is zero. The
six-bit `byte_offset` is the byte within the selected 64-byte block and
zero on a miss. Queue word zero can therefore be distinguished from a
miss using `queue_hit`.

The legacy `0x100 + 0x40*qid + byte_offset` rule also covers the added
four blocks. Queue 59's final aligned offset is `0x0ffc`; queue 60
starts at `0x1000`; queue 63's final aligned offset is `0x10fc`.
Doorbell staging/commit offsets remain `+0x20/+0x24`. Reserved pad
words **within** a mapped block still decode geometrically like the
stock register bank; their register semantics are not defined here.

## Verify

```sh
python3 hw/dv/cp_b2/test_cp_b2_queue_aperture.py --out-dir "$(mktemp -d)" \
  --verilator /path/to/verilator --yosys /path/to/yosys
```

The harness verifies all 65,536 byte input addresses and never uses a
truncated address as its reference. It checks each aligned field maps
only once. On the low 4 KiB it additionally compares real AXI-Lite reads
of the unchanged stock register bank, elaborated for 60 blocks so the
whole old geometry can be checked; this does not change the stock
shipping queue count. Distinct sequence words check the old queue
identity at every `+0x28` address. The runner binds the exact legacy
register, interface, and aperture-source bytes, plus the parsed HDL
inputs, and structurally synthesizes the new decoder alone.
