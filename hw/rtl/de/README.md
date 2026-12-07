# Wave 16 byte-stream decompression engine

`VX_de_top` connects one raw block parser at a time to a shared LZ history
and backpressured byte output. The implementation is serialized rather
than a throughput claim: history is an inferred synchronous memory, and
an overlapping copy produces at most one byte every two cycles.

| Descriptor codec | Wire format |
| --- | --- |
| 0 | [LZ4 raw block](https://github.com/lz4/lz4/blob/dev/doc/lz4_Block_format.md), no external dictionary |
| 1 | [Snappy raw block](https://github.com/google/snappy/blob/main/format_description.txt), including its varint length |
| 2 | [Raw RFC 1951 DEFLATE](https://www.rfc-editor.org/rfc/rfc1951), stored/fixed/dynamic blocks, no preset dictionary |
| 3 | Reserved; returns unsupported. No NVIDIA Bitcomp compatibility is claimed. |

No container or checksum processing: no LZ4 Frame, Snappy framed stream,
zlib/gzip wrappers, external dictionary, or hardware-Bitcomp format. The
consumer supplies one exact compressed byte count per descriptor and the
exact expected decompressed byte count. Limits are unsigned 32-bit counts;
a request can produce no more than the declared output budget. The default
history exposes 65,536 bytes of past output; larger Snappy backreferences
are explicitly rejected. The smaller-history parameter is for constrained
instances and narrows the set of compressed files that can be accepted.

## Stream contract

- Request is latched on `req_valid && req_ready`. Only one job is active.
  Hold request fields and input bytes while valid and not ready. Input
  handshakes account for each byte once; no extra delimiter is needed.
- Output is provisional until the response succeeds. `out_last` identifies
  the descriptor's final byte when there is one, not the success of the
  parse. Hold destination publication until the response. If a consumer
  writes early, it must handle a failed job with partially updated memory.
- Even on failure the engine drains the rest of the descriptor's input before
  responding. A source that cannot provide its remaining bytes (e.g., an
  upstream read failure) must abort the transaction using the engine reset;
  it must not wait for a completion while withholding promised input.
- Responses are held stable until accepted. Only the next request can open
  a fresh history context. A reset discards outstanding output/response and
  invalidates the old job's history without clearing the physical array.

| Response | Meaning |
| --- | --- |
| 0 | Exact compressed consumption and expected decoded length, no parse error |
| 1 | Malformed or truncated codec stream |
| 2 | Descriptor/stream length mismatch, overflow, or trailing input |
| 3 | Zero, future, or larger-than-configured-history distance |
| 4 | Reserved/unsupported codec |

## Verification

Run from the repository root with Verilator, a C++ compiler, Python 3.10+,
and native liblz4/libsnappy runtime libraries installed:

```sh
out=$(mktemp -d)
python3 hw/dv/hbm_de/run_de.py --out-dir "$out" --negative --yosys "$(command -v yosys)"
```

`--yosys` (optional) checks synthesis elaboration and inferred storage, not
mapped timing/area. `--negative` (optional) compiles both original and
one deliberately broken temporary RTL copy and requires the real
backpressure SVA to fail with its specific label on the latter. Ordinary
simulation builds always use both `--assert` and `-DASSERTIONS`.

The corpus uses independent reference compression and decompression with
liblz4, libsnappy and zlib. Directed valid bitstreams also go through the
reference decoder. Randomized gaps/backpressure, overlap, window wrap,
maximum distances, stored/fixed/dynamic block transitions, dynamic tables
and malformed transactions are checked byte-for-byte. The runner retains
input hashes, commands' logs, tool versions, and the vector digest in its
out-of-tree artifact directory.
