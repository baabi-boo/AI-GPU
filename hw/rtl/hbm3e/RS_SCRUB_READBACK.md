# Directed on-demand repair in the opt-in RS codeword path

This verification drives existing guard opcode 2 through the unchanged
`VX_hbm3e_codeword_guarded_top` set to `ECC_FORMAT=1`. This setting is
explicit. It neither auto-detects media nor changes the default SECDED
configuration.

The modeled media stores a persistent corrupt codeword before the DUT
runs. Its read returns the bytes at the addressed location. One case
changes one byte symbol in each alternating Reed–Solomon interleave.
Correction must issue a full 72-byte write on the true lane with exactly
the independently known clean codeword. The medium stores the actual
observed write bytes only on a genuine matching, successful write
acknowledgment. A subsequent ordinary same-beat read must return the
original payload with no correction, not just a payload that can still
be reconstructed from corrupt storage.

The younger same-beat read is queued before the original repair read
responds. At the modeled physical interface it cannot offer its READ
before the repair WRITE is acknowledged. The peer lane completes an
ordinary read during the held write acknowledgment. After the
acknowledgment the younger read can complete with the older scrub result
still held; another manual scrub cannot be admitted until that result
is consumed. Separate clean and uncorrectable reads must not publish a
write. For the uncorrectable witness the two damaged byte symbols are
in the same alternating interleave.

```sh
make -j1 wave16-codeword-rs-scrub W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-codeword-rs-scrub.json)
separately lists full asserted simulation and two compiled controls.
This is a directed proof for one addressed repair through a modeled
PHY. It does not observe internal offers hidden by channel
backpressure, test a failed repair write, cover background walk or
refresh policy, qualify the default path, or establish DRAM device
coverage, Chipkill, rollback, or hardware performance.
