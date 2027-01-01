# RV64 device executables and kernel catalogs

The [B2 compiler](b2_compiler.md) exports a verified `rv64.Module`
as a single ELF64 executable for the Vortex tile dispatcher. One
file contains the linked image, launch descriptor, compiler recipe
and validator inputs. The loader reconstructs the Vortex payload
from ELF sections and symbols. A portable `ar` catalog can hold
several executables, including alternative schedules for the same
graph or specializations of different shapes.

Use trusted local builds and compiler artifacts. Stage code is
native executable input. Revalidation detects corruption, checks
the current compiler sources and checks agreement between records.
It cannot authenticate the producer or prove an arbitrary binary
implements a claimed graph. ELF emission starts from a Vortex
toolchain-linked module. Its entry is the device startup routine,
so invoke it with the SimX dispatcher. The host still needs a
matching configured build, compiler source tree and runtime.

## Compare two physical allocations

Set `SRC` to the checkout, `APP_BUILD` to the configured RV64
application build and `SIM_BUILD` to a compatible built RV64
SimX tree as described in the [RV64 guide](b2_compiler.md).
This example builds two [FP32 maps](b2_compiler_maps.md) with the
same operation order. It recovers the compiler's packed bytes,
inspects register pressure, filters out variants with spills and
compares both schedules on a generated input. GNU binutils provide
an independent view of the executable and catalog.

```sh
set -eu
export PYTHONPATH="$SRC/compiler:$SRC/python" PYTHONDONTWRITEBYTECODE=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
work=$(mktemp -d "$APP_BUILD/elf-demo.XXXXXXXX")
cd "$work"
python3 - <<'PY'
from pathlib import Path
import numpy as np
from aigpu_cc import Builder, Tensor
from aigpu_cc.ir import dumps

b = Builder("pairwise")
x, y, z = [b.input(name, (7, 5)) for name in ("x", "y", "z")]
a = b.op("mul", x, y)
u = b.op("mul", x, z)
v = b.op("mul", y, z)
graph = b.finish(b.op("sub", b.op("add", a, u), v, name="answer"))
Path("source.json").write_bytes(dumps(graph))
Path("inputs").mkdir()
for i, value in enumerate(graph.inputs):
    data = np.arange(35, dtype=np.float32).reshape(7, 5)*0.25 + i
    tensor = Tensor.from_array(data, value.type)
    (Path("inputs")/(value.name+".bin")).write_bytes(tensor.data)
PY
for k in 2 8
do
    python3 -m aigpu_cc.rv64 compile source.json --build "$APP_BUILD" \
        --runtime "$SIM_BUILD" --scalar-map --map-order source \
        --map-allocator linear --map-registers "$k" --timeout 420 -o "module-$k"
    python3 -m aigpu_cc.elf emit "module-$k" --timeout 420 -o "example-$k.elf"
done
readelf --lint -WhlsS example-2.elf
python3 -m aigpu_cc.elf inspect example-2.elf --stage 1 --format control
python3 -m aigpu_cc.elf inspect example-2.elf --stage 1 --format registers --brief
python3 -m aigpu_cc.elf image example-2.elf --format vxbin -o restored.vxbin
cmp restored.vxbin module-2/kernel.vxbin
python3 -m aigpu_cc.elf pack --program pair example-2.elf --program wide example-8.elf \
    --timeout 420 -o variants.a
ar t variants.a
python3 -m aigpu_cc.elf select variants.a --like pair --limit spill_bytes 0 -o selected.elf
python3 -m aigpu_cc.elf run selected.elf --build "$APP_BUILD" --runtime "$SIM_BUILD" \
    --inputs inputs --timeout 420 -o native
python3 -m aigpu_cc.elf verify selected.elf native --inputs inputs
python3 -m aigpu_cc.elf assess variants.a --like pair --inputs inputs \
    --build "$APP_BUILD" --runtime "$SIM_BUILD" --timeout 420 -o comparison > measured.json
python3 -m aigpu_cc.elf replay variants.a comparison --like pair --inputs inputs > replayed.json
cmp measured.json replayed.json
python3 - <<'PY'
import json
from pathlib import Path
report = json.loads(Path("measured.json").read_bytes())
assert len(report["evaluations"]) == 2
for member in report["evaluations"]:
    sample, = member["run_order"]
    assert sample["exact_outputs"] == sample["output_count"] == 1
    print(member["alias"], sample["instructions"], sample["cycles"])
print("winner", report["selected"])
PY
```

Use `--sha256` on `emit` to pin the original module, on `inspect`,
`image`, `run` or `verify` to pin the ELF and on library reading commands
to pin the whole catalog. `--run-sha256` and `--assessment-sha256` pin
the independently captured launch or assessment. All destinations
must be new. A failed suite can leave individual result directories.
A completed assessment requires a final `assessment.json`.

## Executable contract

* All initialized virtual addresses, values, entry PCs and stage
  aliases survive emission. Segment offsets in the file are free to
  change. The writer uses little-endian ELF64, `ET_EXEC`, `EM_RISCV`,
  double-float ABI, fixed startup address 0x180000000 and congruent
  64-byte LOAD offsets. Uninitialized storage occupies no file bytes.
  Gaps in initialized memory become zeros in the loader payload.
* The static symbol table includes the two startup aliases,
  `_edata`, `_end`, and each stage function and its launch alias in
  compiler export order. Export order determines the Vortex footer.
  Stage ordinals select launch order. The independent reader checks
  both representations, rejects overlapping exports and rebuilds
  the VXSYMTAB records. `image --format loader` aligns those records
  for the dispatcher. `--format vxbin` returns the original packed
  bytes and `--format launch` returns the binary launch descriptor.
* The `.note.aigpu` owner is `AIGPU`, type 0xa1000001. The note
  describes the graph, launch policy, image, build inputs and
  identities. The non-loaded `.aigpu.*` sections carry graph JSON,
  options, launch data, tool identities, three configuration stamps,
  the original compiler disassembly and build transcript. The reader
  regenerates scheduling and source inputs and checks the machine
  words and launch data. It re-emits the file and requires exact
  equality. Debug sections from the original linker are omitted.
* `elf.Program.from_module(module)` and `elf.Program.read(path)`
  return equivalent deployment objects. The module digest can differ
  from the original directory digest because the ELF file changed.
  The VXBIN and the audited instruction inventories must agree.
  Use `program.run(session, inputs, destination)` for execution and
  `program.verify(inputs, destination)` for independent comparison.
  Replaying the source graph is an explicit verification step.

## Examining linked control flow

`elf.Flow.stage(program, ordinal)` takes a one-based launch ordinal.
It decodes the scalar branches and direct jumps, cuts the instruction
stream into basic blocks and computes reverse postorder, immediate
dominators and natural loops. Multiple latches to one header share a
loop. Its exits name member blocks with successors outside the loop.
Removing all dominance backedges reveals whether an irreducible cycle
remains. Unknown jump destinations and out-of-function branches
remain explicit exits. Calls have a return continuation. Analysis
does not follow callees, reconstruct data-dependent indirect jump
destinations or reason about active masks. `AnalysisLimits` bounds
entry words, basic blocks, fixed-point steps and loop memberships.

`elf.Pressure(flow)` solves live physical registers by backwards
propagation over reachable blocks. It distinguishes FPRs and GPRs,
drops x0 and accounts for implicit WMMA, sparse, MX and WGMMA
operands. Opaque instructions and calls conservatively read every
register, unresolved exits can require every register, and the
exported entry returns void. Each peak reports the instruction
boundary PC and names of live registers. These are scalar path
estimates. A path may be infeasible. The analysis cannot establish
a hardware occupancy bound or count dynamic spills.

## Selection and measurement

`elf.Library(programs)` accepts a mapping of unique aliases to
distinct verified executables sharing the same compiler and runtime
records. `Library.read(path)` opens every member before returning.
A strict System V archive contains `aigpu.idx` and ordinal members
`k000.elf`, `k001.elf` and so on, sorted by alias. The member index is
compiler metadata. This catalog has no linker symbol index. It can
hold 64 programs and at most 128 MiB including all headers. The
validator uses one shared validation timeout across the catalog.
`extract` copies a named executable, while `subset` repacks a selected
set as another complete library.

`Request.for_graph(graph)` identifies the exact typed source,
including constants. The argument signature alone cannot distinguish
two computations. `Decision(library, request)` checks graph identity,
optional approved aliases and hard resource caps, then minimizes
the requested costs lexicographically with alias tie breaking.
Default costs are launches, scalar-map spill traffic and linked
entry words. The decision lists every rejection and the nondominated
frontier. `--limit` caps one field of `elf.Constraints`. The buffer
estimate includes the scheduled arena and completion records. It
excludes driver, stack and queue storage. Local bytes and block
threads are maxima per stage. Queue entries include a conservative
flush per launch in the largest submission. The static order makes
no execution-time guarantee. An empty order fails dispatch and
cannot produce an executable.

`Workload(decision, cases)` supports multiple weighted input cases.
The CLI uses one case named `sample`. Each admitted program must pass
every case against the original graph under a common tolerance.
The default compares raw bytes. Use nonzero `--atol` or `--rtol` to
permit numerical differences for floating point. Different schedules
can change reduction order. `Budget` limits total launches of whole
programs, aggregate modeled work, corpus bytes and captured result
file bytes. Weights affect ranking only. The score minimizes weighted
SimX maximum final core cycles, then worst case cycles, then weighted
instructions and finally the static order.

`elf.assess(workload, session, directory)` publishes the report
after all measurements pass. `elf.verify(workload, directory)`
recomputes reference outputs, launch evidence and ranking offline.
`assessment.profile(case_name, alias)` reopens pinned counters and
`assessment.rerun(session, case_name)` executes the winner again and
checks the returned bits. Measurements apply to that specific
simulator, toolchain, workload and run.

## Validation

From the configured application build run
`python3 -B -W error -m unittest discover -s "$SRC/tests/compiler" -p 'test_elf*.py'`
for synthetic ELF layouts, malformed records, resource limits,
control and live register tests. Run
`python3 -B -W error "$SRC/tests/compiler/test_elf_simx.py" --runtime "$SIM_BUILD"`
for a fresh four-executable catalog, binutils extraction, weighted
two-case qualification, native reruns and command-line replay.
