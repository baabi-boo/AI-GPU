# Where the cold tile computes a signed INT8 result

The [matrix client](dxa_int8_gemm.md) asks the Verilated tile for two
4 × 4 partials per process. Each cell is a signed dot product of length
16. The host adds partials only when the matrix needs more than one
16-element slice of K.

## Follow one cell through the RTL

1. The [K-pair consumer](../../hw/rtl/dxa/v2/VX_dxa_v2_tmem_i8_kpair_consumer.sv)
   loads two TMEM rows. It issues K0 and K1 in order. Each operation
   selects four rows of A and four columns of B with eight low bytes
   per vector. Both operations request INT8 inputs and INT32 output,
   with bias, saturation and external C accumulation disabled.
2. K0 sets `is_first_k`. The [array controller](../../hw/rtl/tcu/v2/array/VX_tcu_v2_array_ctrl.sv)
   starts the accumulator at zero. It waits for the K0 writeback and
   keeps the active [tile bank](../../hw/rtl/tcu/v2/array/VX_tcu_v2_acc_tile_bank.sv).
   K1 reads that partial. The [systolic top](../../hw/rtl/tcu/v2/array/VX_tcu_v2_systolic_top.sv)
   sends `issue_uop_r.accum_en || !issue_uop_r.is_first_k` to each
   row, so K1 adds the first eight products even though the external
   operand is zero.
3. Each processing element selects the [INT8 datapath](../../hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_bf16_fedp_unit.sv).
   Its [registered dot unit](../../hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_int8_dot_acc.sv)
   uses eight signed bytes from each operand, sixteen bits per product
   and a 36-bit reduction including the selected C term. K1 marks the
   last step. The consumer retains the tile only on a valid, ready
   transfer from the array.

The [strict elaboration check](../project/dxa-cold-pair-replay.md#check-declarations-and-feature-wiring)
checks each expected row and column in the generated hierarchy. The
first import has 16 registered dot units. P237 and later configurations
add a second set of 16. The check records the source digests of the
package, dot unit and two include files. Compare those four digests with
`identity.source.files_sha256` in the formal receipt below. Matching
source identifies a common implementation. The two runs use different
defines and different frontends.

## Check the registered unit

From the [configured RV64 tile build](../project/dxa-cold-pair-replay.md#configure-once),
use the pinned executables below. This optional target runs independently
of the client and full model. It requires Linux x86-64, CPython 3.11 or
newer, Git and permission to trace the tool's file opens. Use absolute
paths containing only letters, digits, periods, underscores, hyphens,
plus signs and slashes.

```sh
make -j1 wave16-dxa-int8-dot-formal W16_YOSYS="${YOSYS:?}" \
    W16_Z3="${Z3:?}" W16_DOT_STRACE="${STRACE:-/usr/bin/strace}"
```

The target prints a fresh directory for the netlists, SMT models,
source opens, query files and Z3 transcripts. A successful `receipt.json`
binds all 48 files, 21 commands, source revisions and tool identities.
Each query has an exact expected label and answer. Missing, additional,
reordered or unknown answers fail. The wall-clock limit for the proof
is 420 seconds. Input digests are checked again at completion.

| Required checks in 15 groups | SAT witnesses | UNSAT discrepancy checks |
| --- | ---: | ---: |
| Reset, hold, enabled sampling, occupancy and reachability | 10 | 4 |
| Lane mapping, C masking and carry-save reduction | 1 | 10 |
| Signed narrowing, flags and magnitude | 0 | 5 |
| Eight lanes × 256 right-hand bytes | 2,048 | 2,048 |
| Original and mutated sign and hold behavior | 2 | 2 |
| **Total** | **2,061** | **2,069** |

In each reachable product partition, the left operand and all other lanes
are unconstrained. Two compressor identities are proved for arbitrary
36-bit inputs. The checker verifies the actual compressor nodes and
composes their sum identities. Even eight arbitrary signed 16-bit values
plus a signed 32-bit C fit in 36 bits. Separate checks cover output
clamping and wrapping. A sign mutation changes −128 × 127 from −16,256
to +16,256. A hold mutation accepts a valid bit on a disabled edge after
reset. Both counterexamples must disappear on clean RTL.

The model uses two-state positive edges with `LANES=8` and `OUT_REG=1`.
Single-edge properties range over arbitrary initial registers. Occupancy
conservation spans six edges. A separate six-edge trace starts at reset
and includes a stall, a reset with a live result and a new transfer.
These checks cover all 233 registered output bits of this leaf. Array
scheduling, four-state behavior, progress under backpressure, physical
timing and whole-processor execution remain outside this proof. Use the
[paired RTL run](../project/dxa-cold-pair-replay.md#run-one-model-with-real-smoke-tests)
to check actual matrix outputs and transaction records.

## Obtain the pinned executables

The proof checks the product roster with SHA-256
`33225033a6b5e7cc8d5cdd8650278791a21784a104186ea7dbbe11e87afb2ca0`.
It uses Yosys 0.69 with built-in Slang, Z3 4.13.3 and strace 6.13.
The trace checks actual input files because this Slang frontend omits
them from the Yosys dependency export. No system installation is needed.

On Debian trixie amd64 use curl, tar, bzip2, dpkg-deb, sha256sum and the
runtime libraries `libc6 libffi8 libgcc-s1 libstdc++6 libtcl8.6 libunwind8 zlib1g`.
Run the following from the external build directory. Keep the same shell
for the Make command above.

```sh
set -eu
DOT_TOOLS=$(mktemp -d "$PWD/registered-int8-tools.XXXXXX")
(
    cd "$DOT_TOOLS"
    pin=6cff3efdc1b721e4fec9165801ecd405be34dd11
    url="https://raw.githubusercontent.com/vortexgpgpu/vortex-toolchain-prebuilt/$pin"
    deb=https://deb.debian.org/debian/pool/main
    curl -fsSL --retry 2 --max-time 120 "$url/yosys/ubuntu/focal/yosys.tar.bz2.partaa" -o yosys.tbz
    curl -fsSL --retry 2 --max-time 90 "$deb/z/z3/z3_4.13.3-1_amd64.deb" -o z3.deb
    curl -fsSL --retry 2 --max-time 90 "$deb/s/strace/strace_6.13+ds-1_amd64.deb" -o strace.deb
    sha256sum -c - <<'ARCHIVES'
6c2287e720809dd1e873e14247439d9261a3e23ee13476ca7d5c11c3310ec361  yosys.tbz
4330fbffdcb23b708fa3008cde5ba00f63fe0a75bd67ac469ce16f2bd4213a1d  z3.deb
cae290b67cf835350a2cde58ca332256fba475784b3e02a9a8677d73eaf47511  strace.deb
ARCHIVES
    tar -xjf yosys.tbz yosys/bin/yosys
    dpkg-deb -x z3.deb debian
    dpkg-deb -x strace.deb debian
    sha256sum -c - <<'EXECUTABLES'
9011c9eb6af6df71dcedd4b8a35c4ffc28d882ac224907978e2fcea0380493bb  yosys/bin/yosys
c28f5598836fe6312ed4b25a98525fb58e2800d4c4f8117a1daeb04e6327686c  debian/usr/bin/z3
69f88291a4e47f258b8e32b089c919a247509f063ef3d6afe5389939051102b3  debian/usr/bin/strace
EXECUTABLES
)
YOSYS="$DOT_TOOLS/yosys/bin/yosys"
Z3="$DOT_TOOLS/debian/usr/bin/z3"
STRACE="$DOT_TOOLS/debian/usr/bin/strace"
printf 'Pinned executables under %s\n' "$DOT_TOOLS"
```
