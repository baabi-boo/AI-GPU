# Optional P2 clean demand repair

The paired cache already corrected a correctable data error on a demand
read. The optional repair profile also restores the affected words in
the owned SRAM sector before reporting the corrected hit. The existing
read owner holds the selected set, physical way, and corrected payload.
The added qualifier authorizes a local repair only for a known clean
demand hit, a valid correctable decode, no uncorrectable error, and a
fully known nonzero decoder word mask.

The bank accepts a write tagged as scrub with the exact affected word
mask. A normal corrected hit is held until the bank returns the
matching registered write acknowledgment, including the scrub tag and
selected set and physical way. The response still reports correctable
ECC for that first read. This operation neither changes directory or
data tags nor writes the other sector. It does not generate backing
memory traffic. Dirty demand, dirty victims, uncorrectable errors,
normal clean hits, and the default path keep the original behavior.

From an out-of-tree RV64 build:

```sh
/path/to/AI-GPU/configure --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal
make wave16-l2-clean-demand-repair-admit \
  W16_P141_IVERILOG=/path/to/iverilog W16_P141_VVP=/path/to/vvp
make wave16-p2-clean-paired-sram-demand-repair \
  W16_VERILATOR=/path/to/pinned/bin/verilator \
  W16_P141_VERILATOR_ROOT=/path/to/pinned/share/verilator
```

The standalone checker exercises all binary flag/mask combinations, all
four-state mask values for the qualified case, and all 1,024 four-state
flag tuples crossed with seven prescribed masks. The mounted test deliberately stores one simulated
correctable word through the normal fill encoder. It observes the real
bad stored codeword, the warm decoder's mask, one local masked scrub
and matching acknowledgment, the original public corrected data, and a
later warm read returning from the repaired row without another scrub.
A separately compiled original no-repair control uses the same
verification-only stored word. After the genuine correctable decode,
its corrected endpoint `READ_HIT` was offered without a local scrub
acknowledgment. The checker stopped before that clock edge; it did not
observe acceptance or a subsequent typed or public payment. The fault fixture is not part of
the fault-free production source closure. These are modeled reliability
checks, not physical fault behavior or hardware qualification.
