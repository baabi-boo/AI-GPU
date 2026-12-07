# Bounded formal check of the guarded repair patrol

This check evaluates the actual patrol and its unchanged one-use
permit port in a two-beat geometry. The external guard is an abstract
registered partner. A response is attributed only to a genuine
previously accepted request. The partner may delay acceptance or a
completion; the property author does not require eventual progress.
This tests the control obligations while an operation is owned,
independently of when modeled memory would choose to answer.

The proof model must distinguish an installed but unused permit, the
first actual command offer, the accepted command, the real guard
request, the matching terminal, and the public run receipt. Before
an offer, expiry or a trusted stop may require a true permit revoke;
after an offer, the actual debt must drain. The cursor and success
counts may advance only on an owned successful terminal, and a held
public result must not transfer ownership on its own.

This is bounded controller safety for the selected parameters and
the abstract partner contract. It is not an unbounded induction,
a host/device interface proof, a liveness guarantee, a demonstration
of physical memory timing or persistence, or a proof of the guard
and PHY. Native SECDED simulation and generic synthesis remain
separate receipts.

## Reproduce

From the configured out-of-tree Make build, select the pinned Yosys
suite's executables and Slang plugin:

```sh
make wave16-hbm3e-scrub-patrol-formal \
  W16_YOSYS=/path/to/suite/bin/yosys \
  W16_SLANG_PLUGIN=/path/to/suite/share/yosys/plugins/slang.so \
  W16_SMTBMC=/path/to/suite/bin/yosys-smtbmc \
  W16_BITWUZLA=/path/to/suite/bin/bitwuzla
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-scrub-patrol-formal.json) records 23 assertions
and two source-hold assumptions carried through the exact model,
the complete depth-32 bounded run, six separate reachability models,
and the one private deadline mutation that triggers the exact
unused-grant revocation assertion. The cover queries apply to the
same model and assumptions and do not assume the safety assertions.
