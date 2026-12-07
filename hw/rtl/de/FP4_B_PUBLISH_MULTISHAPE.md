# Opt-in multi-shape AF4S B publication

Set `ENABLE_MULTI_SHAPE=1` at elaboration on `VX_de_fp4_b_publish`.
The parameter defaults to zero; the existing N16/K64 ports, error priorities,
fixed 32-byte scale buffer, and command/result scheduling remain in that
default. The model-facing ABI and layout version 1 are unchanged. There is
no runtime mode selection or connection to a default TCU or DMA pipeline.

## Shape and extents

Require positive `N` divisible by 8 and positive **logical** `K` divisible
by 32. Let `KB=K/32` and `L=N*KB`. Validate the full unsigned product
before narrowing; a single job supports `8 <= L <= 1024`.

| Private interval | Used bytes | Alignment |
| --- | ---: | ---: |
| AF4S frame with L exact blocks | 8+2L through 8+18L, validated by the decoder | Byte |
| B payload | 16L | 16 |
| Raw scales | L | Byte |
| Packed MX_B | 32 × (N/8) × KB = 4L | 32 |

Separate destination capacities must cover the used lengths. All four
half-open intervals must be disjoint and within the widened native byte
aperture. Touching endpoints and an end exactly at the aperture limit are
legal. Nonmatching shape returns 9; malformed source length returns 3;
bad alignment, overlapping/overflowing intervals, or insufficient
capacity return 10. These cases issue no guard requests.

For column `n` and K-block `k`, AF4S block `n*KB+k` contains 16
unchanged B bytes and one opaque raw scale. The packed column stride is
`K/2` bytes. Metadata tile `tn*KB+k` stores the eight raw scales
`(8*tn+j)*KB+k`, in increasing local column `j`, followed by 24
exact zero bytes. Scale 0xff and signed weight nibbles are not interpreted.

## Ownership and bounded gather

One shared physical beat guard owns the existing five client ports.
The unchanged native stage owns the frame, B puts, and raw-scale puts;
stage success is checked against exact `L/16L/L` and requires both sets
of terminal put acknowledgments. Only then does the existing DXA byte
feeder read L committed raw scale bytes. The publisher loads them once
into a bounded 1,024×8 synchronous scratch. One port serves mutually
exclusive load and gather phases. Each tile gathers eight checked
addresses, zero-pads the remaining bytes, then issues one held masked
put using the existing writer. It does not buffer B or rewrite either
staged plane. A later job overwrites only its used scale extent and
cannot address a prior job's bytes.

Aligned 1/2/4/8-byte source reads and 16/1/32-byte writes fit the common
64-byte beat. There is no new burst or transfer protocol. All L/8 puts
must settle through matching terminal acknowledgments. The configured
multi-shape client tag width must be at least seven bits (the ordinary
default is eight), enough for distinct tile tags within one job.
Reset and reuse must flush old returns; the design does not authenticate
arbitrarily stale echoes. An unexpected echo does not complete a live put;
wait for its conforming terminal acknowledgment or use coordinated reset.

Only the held successful descriptor carries layout, addresses, lengths,
and the corrected-read flag. Errors expose the original tag/status but
no descriptor. Matching raw reads or metadata writes can fail; prior
successful stores may remain private. Neither failure nor reset rolls
memory back, and no default cache visibility or consumer execution is
promised.

## Verification

```sh
python3 -B hw/dv/hbm_de/run_de_fp4_b_publish_multishape.py \
  --out-dir "$(mktemp -d)" --verilator /path/to/verilator
```

The opt-in model uses the existing AF4S producer and host metadata packer,
plus an independent packing predicate. It exercises N8/K4096 (maximum
1,024 blocks, MX_B reaching the aperture end and all 128 distinct tags at
the minimum seven-bit width), then N24/K160 (3×5 tile ordering, without
clearing the scratch). It checks physical-byte masks
and neighboring bytes at the guarded-client boundary, both plane fence
orders, final metadata ACK and held-result backpressure, matched error,
contradictory echo drainage, and preflight overflow/alias rejection.
Replay the unchanged fixed publisher and real-guard runner separately
with the parameter omitted. This is not a physical/device, stock TCU,
cache-coherence, rollback, or Bitcomp claim.
