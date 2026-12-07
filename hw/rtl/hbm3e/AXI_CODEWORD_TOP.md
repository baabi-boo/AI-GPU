# Opt-in AXI access to a declared memory codeword format

This optional top connects the existing guarded AXI bridge to one
private client of the existing two-lane codeword guard. No other AXI,
default controller, or stock GPU paths are redirected. The AXI subset
is aligned unlocked full-width INCR with one read and one write
owner, and real byte strobes for masked writes.

The trusted media controller or caller declares the provisioned
format once after coordinated reset. Only a supported declaration
matching the elaborated static format opens the port, beginning on
the next cycle. A mismatch or reserved declaration leaves the port
closed and records a sticky diagnostic until reset. No live format
changes are accepted. This does not detect, authenticate, read,
rewrite or migrate the stored format. Preserve correct provisioning
and flush outstanding AXI/guard/media work together when resetting.

AW, W, and AR acceptance are gated on both sides of the existing
AXI bridge. This is necessary even for requests the bridge would
otherwise answer locally without using the guard. Opening does not
change PHY timing or the ordinary B and R response rules.
Maintenance traffic may still run while closed. Correction pulses are
separate from AXI response status: they indicate actual successful
corrected guard read or read-modify-write completion, not reception
of the final AXI response by software.

Two separately elaborated models use fixed SECDED and logical symbol
formats with independently provisioned literal data/ECC. An ordinary
masked AXI write exercises real read-modify-write, full re-encoding and
matched write completion. Identical codeword fault offsets can produce
different outcomes because the SECDED lanes and logical symbol byte
interleaves are different. The tests distinguish the two results
from a plain matched PHY media error. None of these are physical
Chipkill, a deployed memory module or foundry/FPGA/silicon qualification.


## Reproduce the two formats

From a configured out-of-tree build, with pinned Verilator 5.050:

```sh
make wave16-axi-codeword W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-axi-codeword.json) records
**3,622 SECDED checks** and **7,290 logical-symbol checks**.
Both formats passed generic mapped synthesis structural checks; the
generic cell counts are not technology-specific timing, layout or power.
