# Offline B2 kernel debugger

Use `python3 -m tools.aigpu_dbg` from a configured build with `PYTHONPATH`
set to the source root. Python 3.10 or later is required. All commands work
on local files. They never attach to a running kernel or resume a device.
When a question concerns aggregate performance, use the
[PMU and DXA profiler](b2_profiler.md) first.

The [source entry point](../../tools.py) locates the
[debugger package](../../python/aigpu_sdk/devtools/aigpu_dbg/) outside
the hosted toolchain cache. Its imports work before and after cache relocation.

## A trace session

For a new capture, configure a separate RV64 `aigpu-b2-tile` build with
the [project tools](../project/developer-guide.md). Keep the ELF that was
built with the workload. A later rebuild may move the same function.

```sh
export PYTHONPATH="$SRC"
make -j1 -C hw
make -j1 -C sw/kernel
make -j1 -C sw/runtime stub
./ci/blackbox.sh --driver=simx --app=dxa_copy --args=-d1 --debug=3 --log=copy.log
ELF=$PWD/tests/regression/dxa_copy/kernel.elf
python3 -m tools.aigpu_dbg image "$ELF" --functions
python3 -m tools.aigpu_dbg summary copy.log --image "$ELF" --strict
python3 -m tools.aigpu_dbg hot copy.log --image "$ELF" --group function
python3 -m tools.aigpu_dbg debug copy.log --image "$ELF" \
  -c 'until operation=DXA.ISSUE' -c 'warp-registers x31' -c 'slice 0 4'
```

The `--image` check compares each distinct fetched word and PC against
executable bytes. Use `--bias` to add a nonnegative load offset. A short
capture may have orphan packets. `--strict` rejects inconsistent records.
By default a summary reports them and retains the correlated instructions.
Input files may be plain text or gzip. `--compact` and `-o NEW.json` go
before the subcommand. Output files are created exclusively.

`debug` without commands starts a terminal session. Use `help` to see
commands, `quit` to leave. A key such as `0/1/12` is the thirteenth
scheduled instruction in warp 1 of core 0. It identifies a single occurrence
even when launches reuse a native UUID. The selected stage determines
the cutoff for register inspection. At `commit` the cursor includes the
associated destination records. A source read is an operand sample,
and a missing writeback remains unknown. Partial-width packed operations
can report only the incoming data. The raw trace can omit the byte mask.

| Command | Question |
|---|---|
| `select 0/1/12 commit` | What did this warp observe just after commit? |
| `warp 0 1 3` | What was lane 3 in warp 1 doing closest to this time? |
| `step 2 issue`, `back`, `global` | What comes next in warp or scheduler order? |
| `bookmark start`, `restore start` | How can I revisit a particular point? |
| `break writes=t0 if=t0[2]:i32<0`, `continue`, `reverse` | Which instruction wrote a negative value to lane 2? |
| `until operation=LW`, `lines 64` | Which 64-byte blocks contain the requested bytes? |
| `find core=0 unit=LSU minimum_latency=30` | Which slow memory operations ran on this core? |
| `history sp 2`, `slice 2 8` | Which observed same-lane writes explain an input? |

A condition on a destination tests the recorded result of the instruction.
The backward slice follows a matching observed register value to its last
writer. It handles the four-lane WGATHER source selection. Cross-lane
shuffles, memory dependencies and unavailable data need separate analysis.
A line step stops at a mapped source line, and `next` restricts that search
to the same symbol. There is no inference of a complete call stack.

The decoder follows [the native packet format](../../sim/simx/instr_trace.h).
The leftmost mask bit is lane zero. Commit packets can split by lane or
writeback phase, so one native schedule is one dynamic instruction.
`WGATHER` suppresses its source lane in every group of four. The inspector
checks that special mask against the fetched word. A commit observation
cannot prove global memory drain or successful host retirement. The summary
therefore reports the process result independently. Summed latency ranks
overlapping work and is not wall time.

## Symbolic inspection and comparison

The reader accepts linked little-endian ELF32 and ELF64 RISC-V images,
including a dynamic image with an explicit bias. It handles zero-filled
load tails, symbol tables, extended section indices, DWARF 2–5 line
programs and zlib compression. Relocatable objects, split debug stores,
inline call chains and nonzero address segment selectors are unsupported.
Firmware built without debug sections still supplies available symbols.

```sh
python3 -m tools.aigpu_dbg code "$ELF" __vx_cta_entry --limit 8
python3 -m tools.aigpu_dbg symbolize "$ELF" __vx_cta_entry+4
python3 -m tools.aigpu_dbg diff old.log new.log --context 3
python3 -m tools.aigpu_dbg diff old.log new.log --timing --slack 2 --packets
```

For images compiled with `-g`, `symbolize` also accepts `filename:line`.
Source excerpts require an explicit `--map BUILD_PREFIX=LOCAL_ROOT`.
Use `--map .=DIR` for relative paths. Parent references and symlinks
escaping the mapped directory are rejected. Source contents are a local
view and may differ from the compilation input.

Comparison operates independently within each core and warp in schedule
order. Its bounded lookahead realigns on PC, mnemonic and CTA after gaps.
Repeated loop bodies can have multiple plausible alignments. Use
`--resync 0` for positional comparison. Matching is exact for visible
register bits and addresses. Event order between warps is immaterial by
default. `--timing` adds stage and trailer cycle checks, `--packets`
checks packet shapes, and `--uuid` adds UUID equality.

## Bounds, non-finite values and race analysis

`sanitize --format simx LOG` derives widths from known instructions and
inspects scalar floating-point writebacks. Native traces do not supply
exhaustive allocation lifetimes, synchronization events or tensor formats.
An optional `--map FILE` supplies an object with an `allocations` array.
Each element follows the allocation record below with the `event` key
omitted. For local memory specify `--local LOW HIGH` and a matching
`owner` of the form `core/cta`. SimX race checking is opt-in through
`--races`. It flags possible conflicts to investigate. Check the coverage
and limitations even when the report has zero findings.

For ordered instrumentation use `sanitize events.jsonl --leaks`. One JSON
object occupies one line. The following complete example publishes eight
bytes to a second thread, checks the value and releases storage.

```jsonl
{"event":"alloc","name":"panel","base":"0x4000","size":8}
{"event":"write","actor":"0/0/0","address":"0x4000","size":8,"allocation":"panel"}
{"event":"signal","actor":"0/0/0","token":"ready.1"}
{"event":"wait","actor":"0/1/3","token":"ready.1"}
{"event":"read","actor":"0/1/3","address":"0x4004","size":4,"alignment":4}
{"event":"value","actor":"0/1/3","dtype":"f32","bits":"0x3f800000"}
{"event":"free","name":"panel"}
```

Actors use `core/warp/lane` and optionally `@generation` for reuse.
A `barrier` record supplies an `actors` array of all participants after
rendezvous. `retire` releases a `token` for reuse. `read`, `write` and
`update` records support `pc`, `space`, `owner` and `atomic`. An atomic
access suppresses a race only against another atomic access. Acquire and
release ordering requires explicit edges. `alloc` accepts `permissions`,
`space`, `owner` and `initialized`. Initialization is tracked per byte.
The tool checks trace order for uninitialized data, and separately uses
per-actor vector clocks for conflicting overlapping bytes. It cannot infer
missing synchronization or accesses absent from the log.

## Tensor memory dumps

`tmem FILE --layout ecc --swizzle 128 --at 3 8 --shape 4 4 --dtype f16[]`
prints a tile. The [RTL package](../../hw/rtl/tmem/VX_tmem_pkg.sv)
defines 128 rows, 512 columns and 32 banks. `logical` is a row-major image
of 32-bit cells. `banks` is a bank-major image with 1,024 little-endian
64-bit words per bank. `ecc` appends one check byte after each word.
Use swizzle 0, 32, 64 or 128 bytes. These are offline dump conventions.
The command does not obtain a hardware dump. An uncorrectable syndrome
yields an unknown value while retaining the raw data. As in SECDED hardware,
higher multiplicities can alias a correctable syndrome. Python clients can
use `Snapshot.record` with byte enables for partial captures.

`diff`, `sanitize` and `tmem` return 1 for detected differences, findings
or uncorrectable words. Invalid input returns 2. Reading a failed capture
with `summary` is a successful inspection and reports the captured status.

## Validation

From an RV64 build, run the following three targets independently.

```sh
make -j1 -C tests/tools/aigpu_dbg run
make -j1 -C tests/tools/aigpu_dbg elf
make -j1 -C tests/tools/aigpu_dbg native TRACE="$PWD/copy.log" IMAGE="$ELF"
```

The ELF target needs both RV32 and RV64 code generation in the configured
GNU compiler and the LLVM tools. The native target expects the eight-group
RV64 B2 tile capture shown above. Test fixtures, real instruction traces and
bank dump checks are distinct evidence.
