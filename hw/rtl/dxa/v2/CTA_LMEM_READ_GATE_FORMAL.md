# Bounded proof of typed CTA read ownership

This proof instantiates the released read gate and the real
`VX_lsu_mem_if`, in two independent small geometries: one CTA and
three CTAs, six logical byte address bits, and two physical rows.
Each LSU port still has four 64-bit lanes and an eight-bit returned
tag. The harness observes the external interfaces, not private DUT
registers. Its independent bookkeeping tracks accepted launch and
completion, range eligibility, issued reads, owed returns, local
denials, and release.

The environment starts with two reset clocks. After that it assumes
only that an external producer retains a held valid request or response
and its payload until acceptance. It does not assume that a ready
signal eventually asserts, that a CTA or aggregate record arrives, or
that a raw stock-format response has a matching tag or scalar mask.
The joined-launch wire is constructed from the offered launch and the
real ready signal, so an illegal launch pulse is not part of this proof.

The asserted BMC checks steps 0 through 32 with a separate consistency
check of assumptions at every step. Nine independent SAT queries test
reachability by asking whether each sticky witness must remain zero
at step 32. A concrete model with the corresponding output equal to
one is the evidence. A generic solver failure is not a witness, and
none of the goals is constrained to one. The witnesses include reverse
sparse delivery, foreign requests, held data and release, matching
preflight cancellation and reuse, typed full-count failure, two
malformed raw echoes before the owed return, out-of-range rejection,
quarantine and the single-CTA geometry.

Two separately built negative controls check the address and raw-return
oracles: a premature address narrowing violates the independent
range response check, and omitting the scalar response mask violates
the independent debt/ready check. Neither modified RTL is delivered
as production source.

This is bounded interface evidence for a reduced geometry. It does not
prove liveness, all widths, actually written memory bytes, stock barrier
behavior, same-tag replay defense, arbitrary resets, hardware timing,
or device integration. The separate integration test remains the
evidence for real banked stock reads and actual codec/DMA behavior.

## Reproduce the named proof

Run from the configured build outside the checkout, with the pinned
Yosys, Slang and Bitwuzla tools:

```sh
make -j1 wave16-dxa-cta-read-gate-formal \
  W16_YOSYS=/path/to/yosys W16_SLANG_PLUGIN=/path/to/slang.so \
  W16_SMTBMC=/path/to/yosys-smtbmc W16_BITWUZLA=/path/to/bitwuzla
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-cta-read-gate-formal.json)
records all nine separate witness queries and two independent controls.
