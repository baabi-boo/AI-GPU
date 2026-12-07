# Opt-in AF4S B operand publication

`VX_de_fp4_b_publish` is a single-job publication boundary for column-major
B weights with **N=16, logical K=64**. Its layout v1 is the B-side buffer
contract of the existing [stock host metadata helper](../../../sw/libs/aigpu_quant/fp4_sparse/tcu_layout/README.md).
This RTL does not call or launch the stock kernel, modify an ISA path,
or wire a default runtime, TCU, DMA, or cache path.

## Private spans and transfer ownership

An accepted command supplies a requester job tag, the AF4S frame's physical
byte address and length, the exact shape, and three separately protected
destination spans. Bases and capacities describe the bytes available to
this one job, not OS allocations known to the wrapper.

| Span | Used bytes | Base alignment |
| --- | ---: | ---: |
| Exact AF4S frame containing 32 blocks | 72–584, validated by the existing decoder | Byte |
| B packed weights | 512 | 16 bytes |
| AF4S raw scales (private intermediate) | 32 | Byte |
| MX_B packed B metadata | 128 | 32 bytes |

Used intervals must fit the widened native byte aperture, must not
overlap, and may touch at exclusive ends. Default addresses have 25
native beat bits plus 6 byte offset bits. The caller must reserve and
keep all destination bytes private and stable until publication; external
writes to those bytes during a job are not supported. Physical reads may
fetch full beats but neither neighboring unrelated bytes nor raw scales
appear in a publication descriptor.

Bind all five ports to one published common guard using `CLIENTS=5`
and the same `CLIENT_TAG_BITS` at both boundaries. The tested default
tag width is 8. Source reads, B writes and raw-scale writes use dedicated
ports 0–2 of the **unchanged native AF4S stage**. Its result requires
completed exact decode and all matched weight and scale terminal writes;
the publisher checks 32 blocks, 512 weight bytes, and 32 raw-scale
bytes before proceeding. Ingress ready and a made-ready write are not
destination completion.

After this match, port 3 reads the committed raw scale bytes through
the published DXA byte feeder/read adapter. Port 4 writes the exact four
32-byte tiles to independent private MX_B storage. Each tile reserves a
client-local guard tag until a matching terminal write acknowledgment.
A matching error is terminal and fails the job without publication.
An echo with the wrong tag or direction does not retire an accepted
raw-scale read or metadata write. The job still needs the real echo
to drain it, then fails; otherwise use coordinated reset. An early echo for an unaccepted metadata put
cannot become a successful completion. The modeled sink must not
return stale echoes across reset or tag reuse; no timeout or fallback
authorizes publication.

## Exact metadata and result

B raw bytes are not copied or modified after staging. For column `n`,
the AF4S block index is `2*n+kb`, where `kb=0,1` selects 32 logical K
values. Output metadata uses column tile first, then K block. For
local column `j` in tile `(tile_n,kb)`, metadata at
`32*(2*tile_n+kb)+j` is raw scale `2*(8*tile_n+j)+kb`.
The remaining 24 bytes of every tile are exactly zero. Scale bytes
are opaque, including 0xff. The two addressing bases, column/K order,
and little-endian words match the bounded host packing profile.

A valid success offers a single descriptor with original job tag,
layout version 1, B base and 512-byte size, MX_B base and 128-byte
size, and a corrected-read flag if the frame or raw-scale read was
corrected. A consumer may acquire it on `rsp_valid && rsp_ready &&
rsp_publish`, never from ready/valid on a lower interface. The whole
result is stable while held; no subsequent command is accepted until
it transfers. Nonpublishing replies provide the tag/status but no
addresses, byte counts, layout version, or corrected result.

Statuses 1–8 retain native stage error codes (3 can also be rejected
during frame-length preflight); 9 is an unsupported shape, 10 is
invalid alignment/spans/capacity, 11 is a contradictory successful
stage receipt, 12 is a failed raw-scale read (including a poisoned
echo), and 13 is a failed metadata write (including a poisoned echo).
A failed or canceled job can leave bytes in private destinations.
Do not publish or treat a result as rollback, coherence, or an
allocation/lifetime guarantee. Reset must flush the stage, guard and
memory endpoints together, and the owner reclaims private allocations.

## Verification

```sh
python3 -B hw/dv/hbm_de/run_de_fp4_b_publish.py --out-dir "$(mktemp -d)" \
  --verilator /path/to/verilator --negative
```

The bench uses the real C++ AF4S producer and the existing B metadata
packer plus an independent byte predicate. It exercises the real loader,
decoder and repack/publication logic with a five-port guarded-client
memory model, independent terminal write acknowledgments for both staged
planes, a held final metadata put, an already-offered second job,
exact published B/scale/metadata and neighboring bytes, failed and
contradictory replies, and reject-before-traffic cases. A separate strict
elaboration checks the published five-client guard configuration. This
is not full-guard/PHY or a stock TCU/kernel run, and conveys no hardware,
timing, coherence, rollback, or NVIDIA Bitcomp qualification.
