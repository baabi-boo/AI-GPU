# Experimental signed INT8 GEMM on the DXA cold K-pair tile

`dxa-int8-gemm` runs **host tiling and host K reduction** around the
file-fed, paired Verilated tile. Every contribution to C comes from the
model's binary stdout. Two scalar checks use the original operands and
can reject the run. Neither supplies a missing record or a replacement
cell. The executable has no dependency on a framework or the public
runtime bindings.

A pair has one fresh model process and one joint reset. Four launches of
two jobs each demonstrate **four separate pairs**. This scope excludes a
persistent device queue, a third job per reset, stock ISA execution,
processor parity, FPGA results and physical throughput.

For a full model build with checked predecessors and interruption recovery,
follow the [cold-pair replay guide](../project/dxa-cold-pair-replay.md).
The direct development build below skips those predecessor comparisons.

## Build and smoke test

Use a clean checkout, Linux with `/proc`, GNU `env`, Git and CPython 3.11
or newer. Start at the source root and keep the build outside it. Set
`VERILATOR` to the absolute path of the pinned 5.050 executable when
building a model.

```sh
SRC=$(pwd -P)
BUILD=$(mktemp -d "$(dirname "$SRC")/dxa-int8.XXXXXXXX")
cd "$BUILD"
"$SRC/configure" --xlen=64 --profile=aigpu-b2-tile
make -j1 -C hw
make -j1 wave16-dxa-int8-gemm
make -j1 wave16-dxa-int8-gemm-test
```

The last command is **host-only**. It tests independent scalar and
wire-layout calculations, all 65,536 signed byte products, zero fill,
repeated data, odd tails, cancellation, framing and SECDED mutations,
sum-preserving column swaps, file admission, publication and process
cleanup. Artificial unit inputs exercise the fields of the source
revocation report and the CFG response schedule. It launches no tile.

For a single development build through the P244 second host endpoint,
run the following in that same configured directory. This builds the
real product model with its assertions. The strict profile allows 230
seconds for translation and 900 for serial compilation. On a slower
host add `--resource-profile serial-extended` to the model builder for
1,350 seconds of serial compilation. The translation limit and other
180-second stage limits stay fixed. Reuse an existing compatible ELF
and its retained build directory if available.

```sh
mkdir p244
python3 -I -S -B "$SRC/sim/common/dxa_cold_kpair/build_dxa_cold_kpair_sim.py" \
  --source "$SRC" --configured "$PWD" --output "$PWD/p244" \
  --verilator "$VERILATOR" --raw-profile 3 --result-egress \
  --paid-lease-retire --paid-source-retire --paid-boot-rearm \
  --second-stock-lease --require-import-write-origin \
  --second-import --second-readback --second-compute --second-writeback \
  --second-result-readback --second-result-auth --second-result-write \
  --second-result-verify --second-result-write-close --second-host-result
ELF="$PWD/p244/dxa-cold-kpair-sim"
make -j1 wave16-dxa-int8-gemm-smoke W16_DXA_MODEL="$ELF"
```

The same command can run the larger numerical and fault corpus, the
two-layer example or the slower 100-launch encoding comparison. Each
target creates separate receipts in a new directory under this build.

```sh
make -j1 wave16-dxa-int8-gemm-qualify W16_DXA_MODEL="$ELF"
make -j1 wave16-dxa-int8-gemm-network W16_DXA_MODEL="$ELF"
make -j1 wave16-dxa-int8-gemm-compare W16_DXA_MODEL="$ELF"
```

The smoke target requires the actual ELF with its original adjacent
`build-receipt.json` and ten build logs. Any adjacent `build-failure.json`
entry, even a dangling symlink, makes the build ineligible. The client
checks for it at admission, after model use and just before renaming C.
Use a fresh successful build if the two markers conflict.
The client checks the ELF digest,
feature chain, ordered RTL roles, source hashes, implicit inputs, tool
identity and build-stage results. It reconstructs the ten recorded
argument lists, including the Verilator options, split build recipe,
compiler flags, out-of-tree configuration, includes and link order.
It rejects frontend warnings or errors and checks the member logs,
archive ownership and dependency-file digest inventory. When the receipt
contains `compile_inputs_sha256`, the client requires exactly the generated
model C++ files, model and runtime objects, four host objects and two
archives, each with a nonzero lowercase SHA-256 digest. The report's
`model.compile_inputs` records the entry count, check scope and SHA-256 of
the map serialized as sorted compact JSON. Older receipts without this
map report zero entries and a null digest. The portable client checks
the recorded paths and digest syntax. To verify bytes of the original
compilation inputs, run the release checks with the full build directory.

The client embeds the C++ role order, include path and three translation
input hashes from `sw/common/dxa_cold_product.py` at build time. It checks
the recorded `bin/verilator` command, exact version line and identities
of `verilator_bin`, `verilated_std.sv` and `verilated_std_waiver.vlt`
in the original Verilator source records. A local build that reports
the same version with different input hashes is outside this evidence
profile. There is no hash claim for the launcher script itself.

Current receipts must include the shared supervisor digest and all
resource fields. Each successful stage needs a positive elapsed time
within its recorded deadline. Even a small overrun including supervision
and log hashing needs a fresh build for this check. Older receipts without
timing fields are identified separately. Total reported build-stage time
excludes work between stages.

For C++ code the portable comparison covers four translation units and
the applicable frame, runner, TMEM and source evidence headers. It does
not compare every transitive header. For example, verify
`experimental/dxa_cold_kpair_client.h` and `dxa_hbm_phy_media.h`
separately when evaluating a model built at another revision.

The report records **both** source commit/tree pairs. Treat the model,
source and build directory as trusted. Receipt checks detect
mismatches and do not authenticate an untrusted executable.

The same command accepts later complete builds with paid second TMEM
retirement, paired source windows, held read-failure diagnosis and
optional source revocation. It selects the strongest mode named by
the receipt. Error-side source revocation requires the compilation input
inventory. See the [P244 wire contract](../project/dxa-cold-second-paid-host-result.md),
[P245 retirement](../project/dxa-cold-second-tmem-lease-retire.md) and
[P246 source-window replay](../project/dxa-cold-second-source-windows.md)
for the ordered builds and compiled-off gates. A direct build only
exercises the selected profile. Predecessor comparisons need those
additional gates.

### Optional arithmetic proof

[Follow a cell through both K steps](dxa_registered_int8_dot.md) and
run `wave16-dxa-int8-dot-formal` to check the signed arithmetic and
registered transfers of the eight-lane dot unit with Yosys and Z3.
The proof uses separate tools and requires no compiled tile.

### Optional gzip leaf check

```sh
python3 -I -S -B "$SRC/hw/dv/hbm_de/test_dxa_int8_gzip.py" \
  --tool "$PWD/dxa-int8-gemm" --verilator "$VERILATOR" --out gzip-proof
```

This separate, smaller RTL check runs the archived client's stored
and fixed-strategy members through the public pins of `VX_de_gzip`.
It binds the four product RTL files and the pinned Verilator inputs,
enables assertions and uses two different stall schedules. The C++
fixture sees only the member bytes. Python verifies each provisional
byte against a tile checked from the original A and B. The decoder
must reject corrupted headers, CRC32 and ISIZE, then accept a fresh
member without another reset. Trailer errors can occur after all 128
provisional bytes. Only a paid success authorizes those bytes.

`gzip-proof/receipt.json` records each launch, member counts, holds
and byte totals. This test has no TMEM, host result, K reduction or
matrix-model launches. The independent `wave16-de-gzip` gate keeps
its existing corpus and library requirements.

Append `--tail` and use a fresh output directory to include the third
encoding. Each stall schedule then covers 702 members, including 12
malformed streams and their immediate recovery trials. The original
two-mode test retains 468 members per schedule. In the configured
build directory the equivalent extended leaf command is
`make -j1 wave16-dxa-int8-gemm-gzip-tail W16_VERILATOR="$VERILATOR"`.

The standalone leaf driver checks the exact 5.050 launcher, version
and translation inputs against the client source contract. Exercise
its host-only stale-cache and wrong-launcher controls with
`python3 -I -S -B "$SRC/hw/dv/hbm_de/test_dxa_int8_gzip_loading.py"`.
This command does not start a simulator.

## Run a matrix

```sh
./dxa-int8-gemm example --m 8 --k 32 --n 8 --seed 246 --dir input
./dxa-int8-gemm --model "$ELF" --m 8 --k 32 --n 8 --seed 246 \
  --a input/A.i8 --b input/B.i8 --out C.i32le --report evidence.json \
  --trace-dir trace
./dxa-int8-gemm verify --m 8 --k 32 --n 8 --seed 246 \
  --a input/A.i8 --b input/B.i8 --out C.i32le
```

`example` fills A and then B with one Python `Random(seed)` stream
using `randrange(-128, 128)`. It defaults to 246. `verify` is host-only.
For your own operands omit `--seed` on both the run and verification.
A supplied seed requires the inputs to match the generated example
byte for byte. Each numeric argument is an unsigned decimal without a
sign or leading zeroes. The seed is bounded to 32 bits.

| File | Layout | Exact bytes |
| --- | --- | ---: |
| A | signed INT8, M rows of K | M × K |
| B | signed INT8, K rows of N | K × N |
| C | signed little-endian INT32, M rows of N | 4 × M × N |

M, K and N are positive. The client rejects K × 16,384 above signed
INT32 maximum. It also caps useful tiles at 512 and the sum of the three
file sizes at 98,304 bytes. The tile limit gives K ≤ 8,192 for even the
smallest output. The planner emits `ceil(M/4) × ceil(N/4) × ceil(K/16)`
tiles in increasing row, column and then depth order. If that number is
odd, a separate all-zero second slot must produce exactly 16 zeros.
Padding contributes no useful operations.

Each tile starts with 128 zero bytes. At depth `p + 8s + l` the byte
for A row `r+i` is written at `64s + 8i + l` and the byte for B column
`c+j` at `64s + 32 + 8j + l`. Here `s` is 0 or 1 and `l` runs from 0 to
7. Only in-bounds cells are written. The two 64-byte rows target TMEM
rows 3 and 6, words 24 and 48 across banks 0 through 7. B is transposed
only in these wire groups.

Each image uses one gzip member of at most 161 bytes. The default
`--encoding stored` produces 151 bytes including CRC32 and ISIZE.
`--encoding fixed` uses raw DEFLATE with zlib's `Z_FIXED` strategy and
the same deterministic wrapper. The encoder can still select a stored
block for incompressible data. The first member starts at `0x25f` and the
rearmed second member at `0x240` inside `[0x240,0x300)`.

`--encoding tail` selects a deterministic strategy for each tile. It
keeps an ordinary fixed-strategy member of at most 32 bytes. Otherwise
it stores the entire image when any byte in the second row is nonzero.
For the remaining tiles, a nonfinal stored block carries the prefix
through the first byte of the trailing zero run. A final fixed block
compresses the remaining zeros using that prefix as history. The
decoder sees one standard gzip member with no external dictionary.
Each tail slot records the ordered `deflate_blocks` and the first
`deflate_type`. The thresholds aim to reduce literal decoding on this
RTL and can cost extra bytes or cycles on other distributions. Keep
the same zlib version for byte-for-byte comparisons.

## Evidence and failure handling

Use private, stable directories and regular files without symlinks.
End each path with a name. A trailing slash, `/.` or `/..` is invalid.
For a path such as `inputs/../result`, `inputs` must be an existing
directory and the literal path must resolve to the same location as
its normalized spelling.
C and the report must have distinct paths and cannot alias operands,
the client, the model or its build files. The model directory's
`obj` and `file-proof` subtrees are reserved. Operands can share a
read-only input but must not be hard-linked into reserved build files.
An existing destination must have one hard link.
New trace and example directories must not
already exist. `--trace-dir` retains both gzip inputs, `stdout.bin` and
`stderr.log` under `pair-0001` and subsequent directories. Each pair's
input files are checked against the submitted bytes after the child exits.
Reports and traces can contain input and result data. Protect them accordingly.

The file runner's epochs and tags restart in every child. Within one
invocation the client checks the entire 200-byte `DXARSLT1` envelope,
its exact record identities and order, both signed payloads, held and
paid handshakes, and the raw second transfer audit including the clean
SECDED codeword. Retirement and source modes additionally require their
observed allocation, permission, byte-stream and transaction records.
The paired source check reconstructs each lane's alternating fragments
and first free Guard tag from the frozen classes. The file runner
admits one descriptor at a time, starting with lane zero. Two fixed
hops lead to the idle admission port of an eight-slot Guard. Other
clients are fenced, and at most two slots are in use. The checker
requires alternating admissions. Dispatch and reply stalls can still
differ by lane. A request on the same lane and cycle as the previous
response, skipped free tags and reordered beats are invalid.

The second verification read must issue and return the predicted PHY
token. Channel one carries the odd beats. Only two adjacent fragments
can be outstanding, with eight intervening reads of beat 10 between
beats 9 and 11. The Guard serializes requests to the same beat. Thus each
odd beat reaches the controller with slot zero available. Two boots
write and verify beats 9 and 11, accounting for eight accepts. The write
and read of beat 13 add two. The first result uses beat 12. Add one
accept for each source fragment on an odd beat. The low three bits of
this total give the generation, above three zero slot bits. This check
applies to the clean file path and the injected read error. Generation
wrap and per-process reset prevent this token from identifying jobs
across invocations.

For successful, uncorrected second-source reads the client checks minimum
delays in this file runner. Installation payment to consumption, last
byte to feeder terminal and terminal to observed handoff each take at
least two cycles. A Guard read needs at least 16 cycles, with four to
issue a row hit, eight in the modeled medium and four on return.
Payments for the same physical beat are at least 14 cycles apart because
the native reply releases the beat two cycles before the window payment.
The checker permits replies for different beats in either order.

In this path, the first two requests enter the Guard three and four
cycles after source consumption begins. Two registers separate a Guard
payment from the earliest serializer load. The first fragment loads as
soon as it arrives. A load frees one reader slot, which reissues on
the next edge when more input remains. The new request reaches the
Guard two edges later. Thus admission of fragment `i+2` reveals the load
of fragment `i` three cycles earlier. The next fragment cannot replace
it until all its bytes have transferred, at most one per edge. An
eight-byte fragment allows a gap of eight cycles or more between
loads. Byte stalls can extend that gap. There is no later admission for
the final two loads. The checker propagates their earliest possible edges
and checks that the bytes can drain by the recorded last-byte deadline.

The file runner uses a fixed schedule for the two configuration (CFG)
sockets. Both requests follow the command by one cycle. During install,
lane zero pays at +4 and lane one at +7. During disable the lanes pay in
reverse order. The typed report appears at +8 and pays at +19 after
eleven held cycles. Healthy source close adds a separate acknowledgement
two cycles later, then four quiet cycles. These checks apply to the
file runner. A standalone owner test can drive other stall schedules.

The first-only 64-byte format is refused by the matrix decoder. The
manifest uses a fresh run ID plus slot to connect origins, dimensions,
input digests and payload digests. The wire carries neither coordinates
nor cryptographic input identity. Fresh directories, bounded streams,
typed evidence and independent arithmetic checks bind a local run.

A Python integer accumulator accepts each declared depth exactly once
and checks INT32 range before serialization. The host checks every
result cell again across the full K dimension. The command stages and
flushes C, writes the report, then atomically replaces C. These are two
separate files. A closed console pipe at this point suppresses the
optional success notice and preserves exit zero. After interruption
require exit zero, a complete report and an output matching its SHA-256
before consuming C. The command
leaves prior C untouched on rejection and writes a failed report where
the report path is safe and writable. Syntax errors and paths whose
separation cannot be established (including symlink loops) are diagnosed
on stderr and may leave an earlier report in place.
Exit 64 denotes syntax, exit 1 a rejected
run and exit 2 a checked second result read failure.

The child time limit is 90 seconds and the matrix launch budget is 600
seconds. The client bounds binary stdout to 200 bytes and diagnostic
stderr to 65,536 bytes and rejects oversize streams. It supervises its
own process group, adopts orphaned descendants and reaps them on failure.
Launch the standalone command with default SIGCHLD handling so every
child exit status is available.

`plan` counts two operations per multiply-add and includes all lane,
edge and dummy padding. `observed` reports launches, resets established
by complete diagnostics, submitted gzip bytes, decoded bytes and
modeled cycles and PHY transactions. Accepted work counts only pairs
whose payloads and evidence both passed. The runner counts cycles after
four joint reset edges. Host elapsed time spans admission through
verification and excludes final publication and build time. Per-child
time includes process startup. Keep these times distinct from simulated
cycles and modeled media transactions.

## Extended verification and a real read failure

```sh
DV="$SRC/hw/dv/hbm_de/test_dxa_int8_gemm.py"
python3 -I -S -B "$DV" --tool "$PWD/dxa-int8-gemm" --model "$ELF" \
  --out qualification --qualify
python3 -I -S -B "$DV" --tool "$PWD/dxa-int8-gemm" --model "$ELF" \
  --out rejected --inject-pair 4 --m 8 --k 32 --n 8 --seed 246 \
  --a input/A.i8 --b input/B.i8
```

The DV driver can take your own files and any valid one-based pair.
It runs the packaged client in process and adds only
`--fail-second-result-read` to that launch of the real model. This
control is absent from the production command. A successful negative
test requires the child and the client to report exit 2, read status 5,
zero model stdout bytes, no later launches, and the prior C sentinel
unchanged in content and inode. Inspect `rejected/receipt.json` and the
per-case report and streams. The first result can already be internally
paid. The failed pair yields no usable cells. A failed destination read
revokes the second destination read grant while retaining the write
grant and allocation. The original source-window mode leaves both source
grants installed. A build with `--second-read-failure` records this
quarantine in a separate paid `SECOND_READ_FAILURE` terminal and checks
64 quiet cycles.

In every paired-window run, verification payment follows the handoff
by at least 35 cycles and the source terminal by at least 116. The
first bound covers the read, CFG install and disable, and held report.
The second adds four earlier reports of at least 12 cycles each (input
readback, writeback, result readback and authorization), 31 cycles for
the guarded write and two command edges. A paid failure report gives
the verification cycle directly. For the original failed read, the last
clock supplies an upper bound. On success the second host payment
requires at least 29 more cycles, including five edges for write close,
two for the host and eleven held edges for each. These checks allow stalls.
They validate selected timing constraints and cannot reconstruct every
transfer.

When the model also enables `--second-source-error-revoke`, that same
terminal must still report both source grants installed and neither
revoked. After the quiet interval a separate error-side command must
disable each source grant and receive both matching physical CFG
responses. The client checks the individual disable edges, a held
`SECOND_SOURCE_ERROR_REVOKE` report and another 64 quiet cycles. The read
error and reset requirement survive. A source disable cannot release
the write grant, retire TMEM, authorize reuse or make the failed
result visible. The process ends without accepting any failed-pair data.
An unpaid report, a missing CFG response or a concurrent protocol
fault cannot qualify as a checked read error. These are rejected runs.
Inspect the affected pair's `events` for a checked failure and keep
`--trace-dir` when diagnosing a rejected run.

The second write precedes the failed read. Its paid TMEM row, readback
and physical codeword must agree. The client also recomputes the sixteen
signed cells directly from A and B before it labels a read failure as
checked. It reports `audited_write_sha256` for those diagnostic bytes.
They never enter the K reduction or accepted payload counts. A different
row with a matching codeword produces exit 1 and the first mismatching
cell in the report. Smoke tests this by substituting three related audit
records from a different real transfer in memory. The original captures
remain intact.

Smoke compares the compact replay against all ordinary records of the
audited run. The five optional pin records are absent from compact
mode. The legacy `--binary-result` replay returns exactly the first
64 bytes of payload and still pays boot rearm and the second lease.
Its second lease is live. There is no second import or host payment.
Odd workloads use the checked two-record padding policy.

Smoke also covers a corrupted second CRC, a late held-host fault
where the selected model allows it, and failures in the middle and
final pairs of an uneven workload. The extended run
adds signed limits, basis vectors, cancellation, tail lanes and fresh
deterministic random cases. It also challenges model admission using
private copies of the receipt, logs and executable. Controls include
an extra forced include, compiler override, altered split size,
changed Verilator input hashes and a missed deadline. Archive member
swaps and inserted frontend errors carry updated log hashes to
exercise the content checks. These copies are never launched.
Mutated diagnostics and receipt checks are host tests
and contribute zero additional RTL launches.

An additional `--qualify` trial launches two genuine pairs and swaps
columns **only in the host copy** of the second frame. The original
model must exit zero with complete payments and exact results. The
driver retains `native-stdout.bin` and `native-stderr.log` in
`host-column-swap/trace/pair-0002` beside the changed `stdout.bin`.
The sum is unchanged. The client must still identify the first wrong
cell, provide the replay bytes, exit 1 and preserve prior C. This
is a host checker test with successful model transfers. Its separate
evidence is under `host_perturbation`.

## Check a 1,041-term reduction

This optional test uses 65 full depth slices and a final slice with
one live lane. The inputs encode the slice number in two rows. The
66 partial tiles must all differ. Each final cell is a distinct odd
integer whose magnitude exceeds 2²⁴. Converting any of them to
IEEE binary32 and back to INT32 loses precision.

Start in the build directory with the same `SRC` and `ELF` as above.
Allow for 33 fresh model processes within the command's 600-second
job deadline. Only the command that takes `--model` runs RTL.

```sh
DEPTH="$SRC/hw/dv/hbm_de/dxa_int8_depth.py"
GEMM="$PWD/dxa-int8-gemm"
python3 -I -S -B "$DEPTH" generate depth
(
  set -eu
  cd depth
  "$GEMM" --model "$ELF" --m 4 --k 1041 --n 4 --a A.i8 --b B.i8 \
    --encoding stored --out C.i32le --report report.json --trace-dir trace
  "$GEMM" verify --m 4 --k 1041 --n 4 --a A.i8 --b B.i8 --out C.i32le
  python3 -I -S -B "$DEPTH" check . --rounded-control rounded.i32le
  code=0
  "$GEMM" verify --m 4 --k 1041 --n 4 --a A.i8 --b B.i8 \
    --out rounded.i32le 2>rounded.log || code=$?
  test "$code" = 1
  grep -Fx 'dxa-int8-gemm: cell [0,0], K [0, 1041]: expected 16980489, observed 16980488' rounded.log
)
```

The independent host checker decompresses each member, checks every
input byte and validates both record headers. It derives all 1,056
partial INT32 cells from a closed form using the two row changes and
the constant columns of B before the last lane. It sums the observed
payloads and compares all 16 cells to the published C. The operation
counts are 33,312 useful and 480 padded. The optional rounded file
contains deliberately changed final results for a host-only rejection
test. The checker never substitutes those values for device output.

## Host-orchestrated integer network

```sh
python3 -I -S -B "$DV" --tool "$PWD/dxa-int8-gemm" --model "$ELF" \
  --out network --network
```

This example calls the same public command twice. The first layer
computes `X[5,19] × W1[19,9]` over six fresh pair processes. The host
adds a per-column bias, divides by 256 with floor rounding and clamps
each value to [0,127]. The second command reads that exact `H.i8` file
and computes `H[5,9] × W2[9,5]` over two more pair processes. The host
adds the final per-column bias. All bias additions use wide Python
integers with a signed INT32 range check. Only the matrix products use
the RTL model. The two GEMMs include host tiling and K reduction.

Each input starts its own Python `Random` stream. `X`, `W1` and `W2`
draw signed bytes with seeds 4127, 8129 and 12239 respectively. `b1`
uses seed 16381 and inclusive bounds [−4096,4096]. `b2` uses seed
20507 and bounds [−8192,8192]. A separate scalar implementation
checks all 45 preactivations, 45 hidden values and 25 signed logits
from the original inputs. Inspect `network/receipt.json` and
`network/healthy/logits.i32le`. Use `--encoding fixed` for a second
transport trial in a fresh directory.

The control run places a valid prior product at the first layer's
destination, then triggers a real second read error on pair six.
It requires the prior bytes and inode to survive, the client to exit
2 and the host to stop before producing `H`, invoking the second
layer or publishing logits. These six additional model starts test
failure containment. This example uses deterministic synthetic
weights and host activation. It provides no training, framework or
stock ISA evidence.

## Matched gzip comparison

```sh
python3 -I -S -B "$DV" --tool "$PWD/dxa-int8-gemm" --model "$ELF" \
  --out comparison --compare-encodings
```

Use the same machine and a stable CPU assignment. On Linux you can
prefix the command with `taskset -c CPU_NUMBER` using one allowed CPU.
The test uses one archive, model and assertion configuration. It runs
100 fresh model processes, including deliberate read failures. Allow
time for a longer run than smoke.

The dense and two masked M=4, K=16, N=8 fixtures use signed values
from seed 0x597a. Each mask retains two or one nonzero lanes per four
at different offsets across rows and columns. A separate M=4, K=19,
N=8 fixture uses seed 0xa179 and requires host K reduction. The driver
checks that the operands, decoded tiles, accepted partials, final
output and useful operation counts agree across the two gzip modes.
Encoded inputs can differ. Inspect `deflate_types` for the first block
of each actual member. Type 0 is stored, even if zlib selected it
under `fixed`. Type 1 uses fixed Huffman codes.

Each case and mode has one first-use trial and eight warm repetitions
with alternating order. Every repetition starts a new command and
fresh model processes. The OS caches remain enabled. Read failures
on the final pair of each case and mode are separate controls.
`comparison/receipt.json` retains all records in `workloads`.
`warm_summary` reports minimum, median and maximum, including the
paired difference `fixed_minus_stored` within each repetition.
No host timing or cycle advantage is assumed.

`call_wall_ns` includes command startup and output publication for
healthy trials. The fault driver calls the packaged client in process.
`elapsed_host_ns` uses the client's own measurement interval.
`children_cpu_us` covers process CPU during each trial and
`children_peak_kib_so_far` is a cumulative peak across children.
Host scheduling noise can dominate process time. Compare modeled
cycles and paid PHY transactions separately. `accepted_payload_bytes`
counts accepted 64-byte records. `useful_partial_bytes` excludes edge
padding while including each depth contribution. `dense_output_bytes`
counts only the final published matrix.

### Compare the tail strategy

Run `make -j1 wave16-dxa-int8-gemm-tails W16_DXA_MODEL="$ELF"` from
the build directory. To choose the output directory explicitly, use
the equivalent command below.

```sh
python3 -I -S -B "$DV" --tool "$PWD/dxa-int8-gemm" --model "$ELF" \
  --out tails --compare-tails
```

This separate test runs 75 fresh model processes. It uses signed
M×K×N shapes 4×5×8, 3×7×5 and 4×19×8 with seeds 0x63a8, 0x7324
and 0xa179, plus a 4×16×8 control with both operands set to −128.
Each case runs in all three modes once, then three more times in
rotating order. A fifth round injects one real final-pair read
error per case and mode. The same checks on the native records,
dense output and whole-output rejection apply. Each mode must
reproduce its submitted bytes across all rounds. All modes must
agree on decoded tiles, accepted partials and final output within
the healthy and injected groups.

`tails/receipt.json` contains the raw counters for all trials.
In `warm_summary`, `tail_minus_lower` subtracts the lower of stored
and fixed for that metric in the same round. `change_percent` divides
that difference by the same baseline and multiplies by 100. A
negative cycle change means fewer modeled cycles than both controls.
The choice of control can differ between metrics. The comparison
keeps host tiling and reduction, one fresh process per pair and
the same RTL and assertion configuration throughout.
