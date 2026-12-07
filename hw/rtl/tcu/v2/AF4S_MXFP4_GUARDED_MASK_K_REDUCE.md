# Opt-in guarded AF4S vector reduction across K32 tiles

The vector owner combines the unchanged guarded A source with the unchanged
masked B-tile executor. It captures one range of consecutive K32 tiles and
one nonzero column mask under the actual published lease. The full-width
range, column selection and geometry are validated before issuing A or B.
A zero mask is distinct from a bad range. The lease remains held across
tile boundaries and until the final result is accepted.

Each legal K tile begins with a real tagged A read from guard client 6.
Only a matching, successful A terminal can transfer a command to the
masked executor, which fetches the corresponding B tile once via client 5.
Both private endpoints already enforce their underlying read protocols.
There is no additional A or B tile queue and no second copy of the
arithmetic pipeline.

Once the entire selected output vector returns successfully, the owner
adopts its FP32 words as the next K tile's seeds. It also ORs arithmetic
flags per selected column, credits one completed K tile and accumulates
distinct A-side and B-side correction diagnostics. It does not credit
individual columns as whole K tiles. A successfully rounded NaN remains
numeric output rather than a memory fault. Unselected lanes are zero.

A true A error skips the B command for that K tile. A separate true B
error stays typed as B. Either stops future A demand and reports the
preceding completed count and failed absolute K index. No partial vector,
FP flags or correction diagnostic is presented as a success. The
complete final reply stays stable under backpressure. No same-edge
refill or lease release is allowed on its consume edge.

The directed comparison used the same implementation, actual AF4S host
encoder and fixed modeled memory contents for a three-column masked
request and for the same three columns submitted in separate one-hot
requests. It scores the actual per-group FP32 values and per-column
terminal flags, not just aggregate counts. These are modeled memory
requests, not measured throughput or hardware timing. A and B memory
contents are initialized by the test; stock/default kernels, a physical
writer, reset/replay recovery and a fused dot are out of scope.


## Run the directed verification

From a configured out-of-tree build with pinned Verilator 5.050:

```sh
make wave16-af4s-mxfp4-guarded-mask-k-reduce W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-guarded-mask-k-reduce.json)
records 3 A and 27 B reads for one three-column, three-K masked run, versus
9 A and 81 B reads for three one-hot runs on the same model. The 36 actual
intermediate group results and the three final selected columns agree.
The true A and B failures at K2 credit exactly K1 and never request K3.
Only the A failure suppresses K2 B before admission. Zero-mask and overflow
checks perform no memory traffic. No ECC correction was injected in this
combined fixture; earlier single-source evidence covers correction.
