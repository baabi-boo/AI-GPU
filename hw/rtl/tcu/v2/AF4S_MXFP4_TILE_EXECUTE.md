# Opt-in AF4S tile execution

The bridge gives an AF4S reader command and its arithmetic result one owner.
The binding supplies the exact shared publisher/reader launch handshake and
the actual reader release handshake. Observing launch captures the lease job
tag; an independent caller cannot invent a conflicting job tag. The caller
supplies a tile tag, N tile, K block, selected column, packed A, A scale and
one FP32 C seed. The real reader's tile-ready decides whether a command can
be accepted, including on a failed lease which still owes a typed failure.
The bridge captures the entire caller context on the same edge as that
reader accepts the command.

There is no extra B buffer or parallel metadata FIFO. A good reader
response matching the outstanding job and tile coordinates transfers
directly with the one unchanged compact prefetch push. The compact prefetch
carries A, B, raw A/B scales and the selected C seed; the bridge retains the
identity separately. Other C columns, bias and sparse metadata are zero
because this is a dense selected-column consumer. The serial accumulator
takes the one real prefetch pop; its four actual FP32 returns update C
in order. Sticky FP exceptions are arithmetic data, not a memory error.
The memory correction bit is distinct and survives to a successful
terminal. A legitimate arithmetic quiet NaN can therefore be status 0.

Matching reader status values 1 through 6 bypass prefetch and arithmetic and
retire with zero D, flags and correction. Invalid bridge protocol uses
status 7. An alien reader echo on command acceptance or while owning an outstanding B read is
drained and poisons that owner, but does not discharge its debt; the
matching real response must still arrive before error retirement. Stray
traffic after accepted B can set the sticky protocol diagnostic, but must
not retract a terminal or change its payload. The original identity stays
held through terminal acceptance. Common reset recovers off-contract
nonprogress; there is no timeout, same-tag epoch discrimination or replay
guarantee. Reader lease release is allowed only while the bridge is idle.
The response consume edge cannot also admit a new tile.

The integration test traverses the real AF4S publisher, native
guard and B reader, a dual-channel modeled PHY, the compact prefetch and
real unchanged FEDP. A and C are explicit independent fixture inputs; the
DRAM device is not physical. This does not establish a stock kernel, a full
HBM-to-TCU model, fused K32 dot product or commercial qualification.


The exclusive internal serial result echoes the frozen owner from the same
accepted prefetch transfer; its equality is checked by assertion. This is
not evidence of recovery from corrupt echo inside that closed child. The
directed external wrong-echo test is in the waiting-for-B state; concurrent
command admission and a stray echo is asserted but not separately driven.

## Reproduce

Use a configured out-of-tree build and pinned Verilator 5.050:

```sh
make wave16-af4s-mxfp4-tile-execute W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-tile-execute.json)
records the two real successes, three ordinary failures, and one separate
directed wrong-echo case. The finite case corrects a bit in the selected
physical-model B data and verifies the exact FP32 trajectory; the next good
case verifies FF scale producing quiet NaN with transport success. The bridge
emits no prefetch or arithmetic on invalid geometry, a matched read error,
valid-ECC bad padding or a poisoned reply.
