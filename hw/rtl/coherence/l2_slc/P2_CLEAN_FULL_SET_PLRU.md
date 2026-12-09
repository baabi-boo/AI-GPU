# Optional P2 full clean-set replacement

The full clean-set profile adds recency-based replacement after the
empty-way and clean demand-repair profiles. It reuses the stock four-way
tree pseudo-LRU logic. A real accepted clean installation may use the
tree only when the line misses, the lookup metadata is known and
integrity-qualified, and all four ways are live, fully clean, and belong
to the requested partition. An empty way still uses the earlier
empty-way rule. Dirty, foreign or uncertain victim choices retain the
previous fallback. A malformed command keeps its original rejection and
does not select a tree victim. The default configuration is unchanged.

The tree is reset with the profile. Insertion and read-hit recency
changes only when the resident leaf's successful clean response is
accepted for the exact owned way and set. A stalled offer is not a
touch, and public directory or CPU payment does not update the tree.
The source keeps the earlier order for a repaired hit: its local scrub
acknowledgment precedes the accepted leaf response and recency touch. The
full-set scenario does not repeat the earlier repair fault fixture. This does not change ownership,
dirty writeback, or the independent permission directory.

From an out-of-tree RV64 build, select the profile checks explicitly:

```sh
/path/to/AI-GPU/configure --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal
make wave16-l2-clean-full-set-plru W16_VERILATOR=/path/to/pinned/bin/verilator
make wave16-p2-clean-paired-sram-full-set-plru \
  W16_VERILATOR=/path/to/pinned/bin/verilator \
  W16_P141_VERILATOR_ROOT=/path/to/pinned/share/verilator
```

The mounted model widens only home 0's admitted interval to
`[0x2000, 0x2880)` and still checks the address-to-home mapping. The
scenario fills four lines into one data-SRAM set, then pays warm hits
on two of them before adding a fifth line. It observes stock touches and modeled SRAM row offers. It verifies the
remaining lines stay warm before refetching the evicted line through
modeled backing. The refetch can replace another clean SRAM row, but it
does not rewrite its independent existing directory permission.

The separately compiled comparison suppresses only warm-hit touches.
Its expected wrong victim is checked at the real bank offer, before the
checker advances the accepting clock edge. It does not establish an
accepted incorrect write or stale public response. These are scoped
modeled data and replacement checks, not measured throughput, physical
timing, or hardware qualification.
