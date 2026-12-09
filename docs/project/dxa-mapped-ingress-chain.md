# Mapped warm writer handoff and checked metadata ingress

P207 fixes two live checks whose comparisons against literal X collapsed
under the pinned generic lowering. The handoff previously marked a known
cold B as unexpected and could not switch to the warm writer. The ingress
previously accepted a legal doorbell on the wire but returned BAD_INGRESS
instead of reaching the real P32 decoder and metadata reader. Both repairs
test whether parity is one of the concrete binary outcomes instead. An
unknown cold BRESP still faults and cannot hand off; raw B readiness is
unchanged. An unknown ingress identity still pays a typed BAD_INGRESS result
and never fetches. These changes add no state and do not admit more shapes.

- **Handoff:** 62 bounded mapped observations verify both split AW/W orders,
  held and paid original B responses, no route change for binary errors, and
  forwarding of warm writes alongside the independent cold read path. The
  old map fails to switch on the actual paid prior HI.
- **Ingress:** 61 mapped observations exercise two actual single-beat AXI
  read transactions through the reader and P32, using fixture-provided R data.
  The checked stage and original typed result are each observed through
  their own READY edge. Separate traces cover a real matched read error and invalid
  ticket/epoch. The archived old map had six verified false-denial properties
  and fails the actual AR reachability check on that known legal command.
- **Four-state:** pinned Icarus replays 142 handoff and 70 ingress checks
  separately for the old and repaired source. The ingress test only uses a
  reversible encoding-preserving enum alias to work around the frontend's
  ternary typing. This alias is not in product RTL.
- **Mounted model:** 25 existing modeled cases repeat their exact output
  (2,646,081 checks and 108,472 cycles), with the existing independent
  wrong-owner response control. The separate narrow cold CLI repeats
  seven real executions and all 24 baseline files. The cold build includes
  the repaired ingress and fixed writer, but not the warm handoff or shared
  warm writer composition.

These are two independent generic boundary runs plus model simulation, not
an end-to-end mapped board, STA, physical HBM, or hardware qualification.
No production lines were added by the expression-only repairs. Verification
lines are counted separately.

Named measured source: [`2fa293f`](https://github.com/baabi-boo/AI-GPU/commit/2fa293fb7370f1b92bfe19f6ded4568010be8a25). After preparing the B2 RV64 `hw`
configuration in a new build directory:

```sh
make wave16-dxa-mapped-ingress-gates W16_BMAP_YOSYS=/path/to/yosys W16_P195_IVERILOG=/path/to/iverilog
make wave16-dxa-mapped-ingress-mount W16_VERILATOR=/path/to/verilator W16_P195_IVERILOG=/path/to/iverilog
```

[Measured hashes and case limits](evidence/b2-wave-16/w16-dxa-mapped-ingress-chain.json).
