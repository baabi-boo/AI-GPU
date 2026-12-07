# Wave 16: Memory and tensor transfers

Wave 16 is **in progress**. The verified LOC snapshot is pinned to
[W16-A](https://github.com/baabi-boo/AI-GPU/commit/237c109b022b3b787a82229f42d9956b81700ace):
73,311 production lines and 28,379 separate verification lines. Wave 16 adds
the backing-memory controller, streaming decompression, and five-dimensional
tensor transfers. The standalone checkpoints do not certify the complete
memory path.

## W16-A: standalone checkpoint

The default scheduler and SECDED codec passed pinned Verilator 5.050 lint
and assertion-enabled simulation, and slang-enabled Yosys synthesis with
structural checks:

| Target | Passed checks | Scope |
| --- | ---: | --- |
| Pseudo-channel scheduler | 47,258 | Legal command timing, same-bank order, stalled output, refresh and aged-transaction progress in directed and seeded workloads |
| Extended Hamming (72,64) codec | 45,568 | Clean encoding, every single-bit fault and every double-bit pair on 16 test words |

The main scheduler workload accepted 2,155 requests and observed exactly
2,155 matching read/write command handshakes. That is command-sink
accounting, not the count of completed memory data transfers. The
[source-bound evidence](evidence/b2-wave-16/w16-a.json) records the four
reviewed inputs, tool versions and the bounded scope.

From an out-of-tree configured build, run:

```sh
make wave16-a W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

Use the project's pinned Verilator 5.050 and a Yosys installation that
provides the Slang plugin. This named build target creates a new evidence
directory per run and leaves the default legacy GPU build unchanged. It
fails on a failed process, a simulator warning or error, an invalid test
counter record, or an input changing during the run. It doesn't mark the
wave complete. The integrated controller and DXA/TMA tests remain separate
from the standalone checkpoints.

## W16-DE: standalone raw decompression checkpoint

The [byte-stream engine](../../hw/rtl/de/README.md) accepts raw LZ4 blocks,
raw Snappy blocks with a 64 KiB default history, and raw RFC 1951 DEFLATE
(stored, fixed and dynamic blocks). A descriptor gives exact compressed and
expected decoded byte counts. There is no container, checksum, or external
dictionary support. Codec ID 3 is reserved and returns unsupported; this
checkpoint provides no Bitcomp or vendor-format compatibility.

Independent liblz4, libsnappy and zlib reference fixtures drove 221 jobs
(186 expected successes and 35 expected rejections). The C++ scoreboard
compared 947,124 decoded bytes and passed 8,043,766 checks in the
assertion-enabled simulator. A deliberate held-output mutation failed the
named RTL assertion; the original reached and passed the tested stall. The
runner also rejects ambiguous result counters and malformed corpus records.
The [source-bound evidence](evidence/b2-wave-16/w16-de.json) records the
corpus hash, exact inputs and gate scope.

From an out-of-tree configured build, with native liblz4, libsnappy, zlib,
and a C++ compiler available, run:

```sh
make wave16-de W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

The target retains a fresh per-run directory (configurable with `W16_DE_OUT`)
and leaves the default build unchanged. It uses Verilator 5.050 for strict
lint and assertion-enabled simulation. Yosys checks frontend elaboration and
inferred memory structure, not mapped area, timing or a hardware throughput
target. The test is isolated from HBM and 5D DXA/TMA. Decoded bytes can stream
before the final response; a downstream destination must not treat them as
committed on a decode failure.

## Native memory boundary

The [coherent SoC](../../hw/rtl/ucie/bridge/VX_p2_coherent_soc_top.sv) already
exposes one backing-memory request and response interface per L2 slice. The
[packed types](../../hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv) specify:

| Direction | Payload |
| --- | --- |
| Request | Valid, read/write, 8-bit local transaction ID, 48-bit physical byte address, 512-bit write data, 64 byte strobes, partition ID and poison |
| Response | Valid, echoed transaction ID and address, 512-bit read data, error and poison |

Request and response each have their own ready signal. A transfer happens
only when valid and ready are both asserted; a producer must keep the payload
stable while waiting. The backing-memory adapter must track the issuing slice
with the local ID, so equal IDs from different slices do not alias. Scheduling
a DRAM command is not completion: data and status must complete on the
downstream path before a response can be returned. A poisoned or uncorrectable
read must not be reported as a successful data return. Partial writes must
preserve unselected bytes and coordinate with scrubbing.

Those are integration requirements, not claims that a completed adapter or
physical HBM PHY is present. The current scheduler works within one
pseudo-channel command domain. Its initial contract is device timing,
backpressure and request selection, not AXI data transport or measured memory
performance. SECDED is distinct from a deployed Chipkill mode.

## Verification sequence

1. **Memory primitives.** Verify legal scheduler command order under stalls
   and refresh, plus SECDED correction and detection against a reference.
2. **Native memory path.** Drive requests through the coherent boundary into
   the adapter, scheduler and a memory model. Verify data, ID routing, byte
   masks, read-after-write behavior, backpressure and error/poison delivery.
3. **Streaming clients.** Verify each decompression format independently,
   including truncation and output bounds. Verify five-dimensional address
   generation, multicast to destinations with different readiness, and one
   completion after the intended writes. Exercise compressed and uncompressed
   traffic through the integrated path.
4. **Complete scope.** Qualify multi-channel operation, the declared AXI
   interface scope, the full ECC/scrub path, all planned codecs and DXA/TMA
   integration before changing the wave status.

The [wave ledger](b2_program_ledger.json) requires warning-free Verilator
lint, a passing RTL simulator/unit suite, zero assertion failures, clean Yosys
synthesis checks, and independent RTL review. A completed checkpoint identifies
the exact source and tests it qualified; unrun gates remain open. The
[program tracker](../../ci/project/b2_program_tracker.py) counts production
and verification separately. No Wave 16 result implies FPGA measurement,
silicon measurement, physical timing closure, or foundry sign-off.
