# RV64F register allocation for pointwise programs

This [B2 compiler](b2_compiler.md) backend turns a single-result FP32
expression into one per-element instruction stream. Register assignment,
reloads, spill slots and all floating-point instructions belong to
`aigpu_cc.scalar`. The existing Vortex C++ toolchain compiles the grid,
integer addresses and dispatch and links the embedded assembly. Each
active thread owns one logical element at a time. This is a bounded
straight-line backend. It does not allocate general control-flow graphs,
integer registers or machine registers for other kernel families.

## TensorIR

`scalar.Formula.build(arity, steps)` accepts up to eight input tensors and
32 unary or binary instructions. Operand numbers start at zero with the
inputs, and instruction number `i` defines `arity+i`. Every operand must
already exist. The final value is the result and every other definition
must contribute to it. Supported unary operators are negation, absolute
value, square and square root. Addition, subtraction, multiplication and
division use TensorIR broadcasting. Unary steps retain the physical input
layout and binary steps use the canonical row layout. A formula can reuse
a single input many times or bind several different parameters to it.

`formula.append(builder, *operands)` emits a checked `scalar_map`. Its
ordered `s00`, `s01`, … attributes encode each opcode followed by virtual
operand numbers. The operation survives interchange and uses the map
backend on RV64 even when automatic fusion is disabled. Constant folding
and dead-code elimination can remove a map before lowering. The packet
reference evaluator interprets the source operations. Reverse mode
reconstructs the local values needed for differentiation and accumulates
cotangents across aliases, fan-out and broadcast axes. The usual derivative
rules at domain boundaries still apply.

`formula.expand(builder, *operands)` emits ordinary TensorIR operators.
Passing `rv64.Options(maps=scalar.Policy())` enables automatic fusion,
including ordinary graph expressions without a Formula object. Starting
at a live consumer, the pass adds same-shape eligible producers only if
every use is internal and the producer is not a public output. Different
input shapes remain legal at the boundary. The compiler records each
graph rewrite and replans lifetimes before generating device addresses.

## Allocation and code selection

1. Exact common subexpressions, redundant sign injections and negated
   right operands can be simplified. The selector preserves the arithmetic
   operand order and rounding boundaries. There is no multiply-add
   contraction. Numeric instructions use round-to-nearest, ties to even.
   The machine replay canonicalizes arithmetic NaNs, while sign injection
   preserves payload bits. IEEE exception flags are outside the interface.
2. `aigpu_cc.regalloc` computes live intervals and interference for each
   permitted topological order. The order can follow the source, visit
   producers with higher Sethi-Ullman numbers first or greedily reduce
   the live frontier. The linear
   allocator uses next-use distances. Graph coloring assigns compatible
   vertices the same register and reserves temporaries when required.
   Either allocator can reread an immutable input or recover a saved
   intermediate from a local slot.
3. A separate symbolic check replays the chosen physical actions against
   virtual identities before use. It detects stale reloads, clobbered
   operands and an incorrect final store. The dependency report includes
   true, anti and output dependencies on physical registers and spill
   locations, plus chain lengths. These are structural counts.
4. Automatic selection minimizes the number of transfers, then input
   loads, spill slots, peak liveness and registers used. The default budget
   is eight caller-saved registers per thread. The available range is
   2–20. Search is finite and deterministic and can reject an infeasible
   local-memory cap. A sweep redoes selection at multiple ceilings and
   reports nondominated measured choices. Costs are static and provide
   no cycle or occupancy guarantees.
5. The code generator assigns each virtual action a physical register
   and RV64F word. Scratch lives in CTA-local memory. Interleaving places
   pairs of slots in adjacent halves of a lane's eight-byte word. A
   tighter ceiling can force a compact four-byte stripe. Threads have
   disjoint frames and need no barrier. A scratch offset is invertible
   via `Scratch.owner`, excluding any padding.

The script below builds a graph under an existing out-of-tree
`APP_BUILD`. Set `SRC` to the source checkout. The host commands require
Python and NumPy but no simulator. They choose a two-register budget and
source order deliberately to make all seven spills visible. The result
uses 31 instructions per active element, three scratch slots and one
repeated input load. The first eight global addresses expose the column
layout of the first operand.

```sh
set -eu
export PYTHONPATH="$SRC/compiler:$SRC/python" OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
example=$(mktemp -d "$APP_BUILD/scalar-map.XXXXXXXX")
cd "$example"
python3 - <<'PY'
from pathlib import Path
import numpy as np
from aigpu_cc import Builder, Tensor, scalar
from aigpu_cc.ir import dumps

b = Builder()
x = b.input("x", (43, 5), layout="column")
y = b.input("y", (5,))
u = b.input("u", (43, 1))
v = b.input("v", ())
formula = scalar.Formula.build(4, [
    ("mul", 0, 1), ("div", 0, 2), ("add", 0, 3), ("sub", 0, 1),
    ("abs", 4), ("sqrt", 8), ("square", 5), ("neg", 6),
    ("mul", 9, 10), ("add", 11, 7), ("sub", 12, 13),
])
graph = b.finish(formula.expand(b, x, y, u, v, name="result"))
Path("graph.json").write_bytes(dumps(graph))
folder = Path("inputs")
folder.mkdir()
rng = np.random.default_rng(42)
for arg in graph.inputs:
    value = rng.uniform(.2, 1.4, size=arg.type.shape)
    (folder/(arg.name+".bin")).write_bytes(Tensor.from_array(value, arg.type).data)
PY
map_cli() {
    cmd="$1"
    shift
    python3 -m aigpu_cc.rv64 maps "$cmd" graph.json \
        --map-registers 2 --map-order source --map-allocator linear "$@"
}
map_cli allocation > allocation.json
map_cli ir
map_cli requests --count 1 > requests.jsonl
map_cli locality --sets 4 --ways 2 > locality.json
map_cli sweep --counts 2 3 4 5 8 > sweep.json
map_cli capture --inputs inputs --item 97 > capture.json
map_cli simulate --inputs inputs > replay.json
python3 - <<'PY'
import json
def read(file):
    with open(file+".json") as stream:
        return json.load(stream)
assert read("capture")["trace"]["coordinate"] == [19, 2]
assert read("sweep")["lowest_traffic"] == 5
assert read("capture")["output_sha256"] == read("replay")["output_sha256"]["result"]
print(read("allocation")["allocation"]["cost"])
PY
```

## Reading the evidence

The `maps` commands enable pointwise selection implicitly. Use `--node`
to distinguish several scheduled maps. `capture` replays the preceding
stages and records one logical item, including physical register and
scratch values. `simulate` replays the whole graph. Both are host
diagnostics. `requests` and `locality` group active lanes into logical
warps of eight items and use arena-relative offsets. This ordering is
useful for analyzing coalescing, local banks and cache-model sensitivity.
It cannot predict interleavings chosen by the simulator.

Normal `plan`, `emit` and `compile` commands require `--scalar-map` before
accepting map selection options. Use `--explicit-maps` to configure
registers on explicit operations only. `--map-min-ops` sets the automatic
fusion threshold, while `--map-max-ops` and `--map-max-inputs` bound all
maps. `--map-local-bytes` caps scratch per CTA. `--no-map-peepholes` keeps
local operations through instruction selection. Earlier graph-level
optimizations have separate switches.

With a matching read-only `SIM_BUILD` and RV64 application build, continue
in the same shell to compile a real module, launch it with SimX and check
the recorded outputs.

```sh
cd "$example"
python3 -m aigpu_cc.rv64 compile graph.json --build "$APP_BUILD" \
    --runtime "$SIM_BUILD" --block 16 --max-blocks 2 --scalar-map \
    --map-registers 2 --map-allocator linear --map-order source \
    --timeout 420 -o module
python3 -m aigpu_cc.rv64 inspect module --format map-ir
python3 -m aigpu_cc.rv64 run module --inputs inputs --build "$APP_BUILD" \
    --runtime "$SIM_BUILD" --timeout 420 -o recorded
python3 -m aigpu_cc.rv64 verify-scheduled module --run recorded --inputs inputs
```

Compilation and module reopening verify the linked entry's FP instruction
sequences, operand fields, rounding bits and signed displacements. Integer
base register assignments can differ between inlined copies but must be
consistent within each sequence. This static check does not prove
reachability or dynamically computed addresses. The simulator and
scheduled whole-graph replay provide a separate check. Only load trusted
modules and builds. Pin expected module and run digests for independent
revalidation.

`tests/compiler/test_regalloc.py`, `test_scalar.py` and
`test_scalar_cli.py` cover liveness, spill validation, selection, packet
replay, differentiation and command errors. From the configured application
build, run `python3 "$SRC/tests/compiler/test_scalar_simx.py" --runtime
"$SIM_BUILD"` to exercise compact and interleaved frames, coloring,
a 17-register program, the identity peephole and four reverse-mode
gradients. The test reopens each linked module and checks the recorded
device outputs against the scheduled and unfused evaluations.
