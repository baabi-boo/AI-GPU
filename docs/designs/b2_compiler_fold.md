# Cooperative row reductions

The [B2 compiler](b2_compiler.md) lowers sum, mean, variance, min, max,
argmin, argmax, top-k indices, logical any and logical all to eight-lane
Vortex butterfly programs. Use `rv64.Options(fold=fold.Policy())` or
`--fold` to enable this backend. A cooperative sum can round differently
from the default sequential accumulation. The host planner, native
code generator and replay share one concrete choice of participating
warps, input ownership and arithmetic precision for each stage.

## A cancellation example

Set `SRC`, `APP_BUILD` and `SIM_BUILD` as in the RV64 guide. Here the
first row sums exactly to two. With four samples per lane, a single
FP32 accumulator loses the first small addend after 2³⁰. Its result is
one. The mean in the next stage sees that stored result, so it computes
2.5 correctly on those inputs. FP64 accumulation gives a mean of three.

The first commands need only Python and NumPy. The final commands
build, link, inspect and execute a native module on RV64 SimX.

```sh
set -eu
export PYTHONPATH="$SRC/compiler:$SRC/python" PYTHONDONTWRITEBYTECODE=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
work=$(mktemp -d "$APP_BUILD/fold-demo.XXXXXXXX")
cd "$work"
python3 - <<'PY'
from pathlib import Path
from aigpu_cc import Builder, Tensor, dumps

b = Builder("two_reductions")
x = b.input("x", (2, 4))
s = b.op("sum", x, name="partial", axes=(1,))
g = b.finish(b.op("mean", s, name="answer", axes=(0,)))
data = Tensor.from_array([[2.**30, 1., -2.**30, 1.], [1., 1., 1., 1.]], g.types[x])
Path("source.json").write_bytes(dumps(g))
Path("in").mkdir()
Path("in/x.bin").write_bytes(data.data)
PY
python3 -m aigpu_cc.rv64 fold route source.json --node partial --index 0 1 --fold-chunk 4
python3 -m aigpu_cc.rv64 fold exact source.json --node partial --row 0 --inputs in
python3 -m aigpu_cc.rv64 fold calibrate source.json --node partial --chunks 1 4 --inputs in > trials.json
python3 -m aigpu_cc.rv64 fold assess source.json --fold-chunk 4 --inputs in > narrow.json
python3 -m aigpu_cc.rv64 fold assess source.json --fold-chunk 4 --fold-wide --inputs in > wide.json
python3 - <<'PY'
import json
from pathlib import Path

trials, narrow, wide = [json.loads(Path(name+".json").read_text()) for name in ("trials", "narrow", "wide")]
assert trials["passed"] and len(trials["trials"]) == 8
assert narrow["failures"] == 1 and narrow["checks"][0]["first_failure"]["row"] == 0
assert wide["passed"]
print("Selected", trials["trials"][trials["selected"]]["policy"])
PY
python3 -m aigpu_cc.rv64 compile source.json --build "$APP_BUILD" --runtime "$SIM_BUILD" \
    --fold --fold-warps 2 --fold-chunk 4 --fold-wide --timeout 420 -o module
python3 -m aigpu_cc.rv64 inspect module --format fold-ir
python3 -m aigpu_cc.rv64 run module --build "$APP_BUILD" --runtime "$SIM_BUILD" \
    --inputs in --build-timeout 420 --timeout 420 -o run
python3 -m aigpu_cc.rv64 verify-scheduled module --inputs in --run run
```

## Device schedule

Each independent reduction row fixes all non-reduced axes. Reduced
axes are traversed in canonical logical order, even for discontiguous
inputs or physical column layout. The planner groups one, two, four
or eight complete warps per row, subject to divisibility of the CTA.
A block of 32 threads with two warps per row holds two independent
rows. Blocks process further tiles at a grid stride. A final incomplete
tile keeps every lane participating in shuffles and fences. Its
absent rows perform no global reads or writes.

For `C` adjacent positions per lane and `P` row workers, worker `w`
visits intervals starting at `w*C + k*P*C` in increasing order, clipped
to the row extent. Three XOR steps at distances four, two and one merge
lane partials within each warp. Multi-warp teams exchange one partial
per warp in volatile CTA-local memory. Each warp reads a repeated vector
of the participating leaders and reduces that vector across the low
bits of its lane number. There is a CTA fence before the reads and
another before reusing the storage. A single leader writes each output.
Each thread records one completion item for each tile it participates
in, even if all its loads are masked.

* Floating sums, means and two-pass variances accept FP16, BF16 and
  FP32 storage. The optional wide mode uses binary64 arithmetic through the final
  division, followed by one conversion to FP32. The variance centers
  on its computed mean and divides by the width minus the correction.
  The square and following addition have separate rounding points.
* Integer sums use signed 64-bit partials. Tensor and operand bounds
  keep the exact partials representable. The leader checks the final
  signed 32-bit result. Logical reductions exchange one unsigned word.
* Selection carries the logical reduction index along with the value.
  Argmin and argmax prefer the earliest index on ties. Value extrema
  select the last equal ordered value. Both select the first NaN in
  logical order. Min and max reload the winner's original storage
  word, preserving BF16/FP16 NaN payloads and signs of zero.
* Top-k makes one complete pass per rank. Its next candidate must
  follow the previous pair in value and original-index order. This
  keeps ties stable in either direction. Any NaN raises an unordered
  input fault. Overflow and unordered inputs withhold returned outputs.
  Failure receipts identify the responsible tile, row and worker.

The native translation unit uses inline butterfly instructions with
volatile word exchange and tied operands around convergence points.
The module reader checks linked opcodes and exact counts of static
shuffle and barrier sites. The profile lists the sites and static
costs separately from observed SimX counters. Linked instruction
counts alone cannot prove arithmetic correctness.

## Scheduling and traffic

`--fold-warps` fixes the team size. Without it the planner evaluates
all divisible warp counts. It chooses the admissible schedule with
smallest estimated serial depth, then work and team size.
`--fold-chunk` accepts powers of two from 1 through 32. Its default is
one. `--fold-wide` enables FP64 accumulation for the three floating
statistical reductions. `--fold-min-width` leaves shorter rows on the
ordinary path. `--fold-local-bytes` caps exchange storage per CTA.
A policy must affect at least one live reduction. Wide precision
requires at least one applicable floating reduction. Cumulative sums
and logsumexp retain their existing scalar implementations.

Use `python3 -m aigpu_cc.rv64 fold COMMAND source.json` for diagnostics.
Each command implies the cooperative policy. Use `--node NAME` to
select a scheduled reduction when a graph contains several.

| Command | Output or options |
|---|---|
| `ir` | Text summary of the complete schedule |
| `plan` | Resource estimates and rejected warp counts |
| `route` | Source reader and destination leader for `--index I J ...` or `--row R --position J` |
| `task` | Worker interval, visits and completion owner for `--item I` |
| `requests` | One logical memory request per JSON line |
| `locality` | Cache model and LMEM bank arbitration |
| `capture` | Partial words and winning indices for `--row R --iteration P` |
| `simulate` | Full scheduled graph replay on the host |
| `exact` | Integer rational and final binary32 word for one row |
| `calibrate` | Per-stage search over supplied operands |
| `assess` | All floating statistical stages on one graph replay |

The memory diagnostics use `--first` and `--count` to slice CTA tiles.
A request budget is checked before emitting any access. Min and max
need `--inputs DIR` or `--checkpoint FILE` to resolve data-dependent
winner addresses. Other memory traces use static addresses alone.
LMEM values of eight bytes are modeled as two four-byte word groups.
A selected value and index use separate planes. The locality model
visits tiles and passes in logical order, with an initially empty
cache. It does not predict arbitration across concurrently active CTAs.

## Arithmetic assessment and selection

Capture, simulation and precision diagnostics take the same inputs
as the native run. The scheduled host interpreter preserves each
lane's ordered accumulation across bounded packet windows and then
evaluates the leader's dependency tree. Arithmetic NaNs use canonical
RISC-V storage. The work budget also includes masked positions in
the host's rectangular input packets. The default packet has at most
65,536 gathered elements. Several working arrays are live per packet.
The element cap is a logical shape limit.

`fold.correctly_rounded` decodes finite inputs as integer multiples
of 2⁻¹⁴⁹. A variance uses the identity
`(n * sum(x²) - sum(x)²) / (n * (n - correction))` in exact integers
with the unit scale retained. The final conversion rounds the rational
directly to nearest-even FP32, including subnormal ties, signed
underflow and overflow. The cancellation metric is the floor of
`log2(sum(abs(x))/abs(sum(x)))`. Exact cancellation of nonzero
terms is recorded separately from all-zero input. For variance,
the metric describes the mean's sum.

`fold.calibrate` takes a scheduled program and one through sixteen
representative operand tensors. The CLI uses the single operand
produced by replaying the requested stage's dependencies. It tests
explicit warp counts, packet widths and precisions under a total work
budget. `--chunks` and `--precision` change the search. The default
requires correctly rounded finite outputs, treating both signs of
zero as equal. Use `--ulps`, `--signed-zero` and `--allow-infinity`
to change the gate. NaNs always fail. A completed study reports
`passed` and the selected index, which is null when no trial passes.
Call `Study.require()` to obtain a concrete program or raise.

A calibration concerns a single operation with fixed inputs. Changing
a shared policy can change earlier stages. Use `fold assess` to check
each floating reduction on the operands actually produced by its
scheduled predecessors. Each check includes the reference and observed
digests and the first failing rational, when present. The Python
`rv64.assess_folds(...).require()` returns the complete scheduled
replay on success. These gates cover only the supplied samples.

For a measured whole-graph comparison, use `prune`, `measure` and
`verify-measurement` with `--fold` plus `--fold-teams`, `--fold-chunks`
and `--fold-precisions`. The measured search retains the ordinary
graph's CPU reference and explicit tolerance contract. Use
`verify-scheduled` separately to require equality with the chosen
arithmetic order.

## Checks

```sh
cd "$APP_BUILD"
python3 -W error -m unittest discover -s "$SRC/tests/compiler" -p 'test_fold*.py'
python3 -B -u "$SRC/tests/compiler/test_fold_simx.py" --build "$APP_BUILD" --runtime "$SIM_BUILD"
```

The live driver checks all ten reductions, low-precision storage,
nonfinite and tie handling, multiple CTA and single-warp configurations,
overflow and unordered fault receipts, subsequent recovery, a two-point
timing study and verified reopening of its native evidence.
