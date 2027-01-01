# Stream Einstein contractions through TensorIR

Use `aigpu_cc.streaming` to split a [contraction](b2_compiler_einsum.md)
whose operands or intermediates exceed a single launch budget. The
checkpoint holds row-major logical tensors. A rank-independent
[window reader](../../python/aigpu_sdk/windows.py) packs contiguous runs,
checks file identity on each access and preserves the storage bits.
The compiler can then supply a column-major physical operand to a tile.

## Example

Run in a fresh build directory with the repository's `compiler` and
`python` directories on `PYTHONPATH`. This example computes a product and
the two pullbacks against an explicit output cotangent.

```python
from aigpu_cc import TensorType as T, Tensor, frontend, streaming as st
from aigpu_cc.passes import einsum as es

equation = es.Equation("ij,jk->ik", [T((2, 4), "fp16"), T((4, 4), "fp16", "column")])
plan = st.Plan(equation, {"j": 2, "k": 2}, gradients=True)
assert plan.grid.count == 4 and len(plan.variants) == 1
st.write_request("tiles.json", plan)
frontend.write_checkpoint("inputs", {p.name: Tensor.splat(p.type, 1.) for p in plan.inputs})
receipt = st.interpret(plan, "inputs", "reference")
receipt.verify(plan)
st.check(plan, "inputs", "reference").require()
```

With a configured RV64 build and matching SimX runtime, run the same
request on the device. Use a new output directory. The native runner
uses only compiled RV64 kernels. A build or launch failure aborts the run.

```sh
python3 -m aigpu_cc.streaming run tiles.json --inputs inputs --output device \
    --build "$APP_BUILD" --runtime "$SIM_BUILD" --cache "$APP_BUILD/tile-cache" \
    --check --timeout 420
python3 -m aigpu_cc.streaming compare tiles.json --reference reference --output device
python3 -m aigpu_cc.streaming probe tiles.json --inputs inputs --output device --at value:1,2 --at dx0:0,1
```

## Partition and accumulation

Widths are keyed by logical label. Unspecified axes use their full extent.
An ellipsis uses names `@0`, `@1` and so on, aligned from the right.
The default loop order visits output axes then reduction axes. Supply
`order` with a permutation of all labels to change the traversal. The
first tile chooses the contraction tree under the local policy. Each
combination of smaller tails gets its own graph using the same tree.
No tail executes on padded input.

Every split dimension missing or broadcast in a result generates
multiple updates to that result's window. This applies independently
to each gradient. A repeated input label cuts the corresponding axes at
the same coordinates. Untouched off-diagonal gradient entries stay
zero. Validation rejects nonfinite words in loaded windows and returned
sums. It does not scan skipped input regions.

The host gathers the required prior FP32 windows into graph inputs.
Each graph merges the local contributions and returns the updated
planes. The default Neumaier summation keeps a residual for every
revisited output. A scalar terminal flag per result folds in that
residual on its last visit. Set `compensated=False` for ordinary FP32
addition. Neither policy guarantees correctly rounded global results.
The local trees, traversal and optional reduced-precision gradient
products can change rounding.

## Limits and verification

Run `plan` to see variant counts, bytes and arithmetic estimates, `tile`
with `--index` to inspect intervals, and `estimate` to admit all RV64
modules. Each command takes the request file. `compile --variant` emits
one reusable TensorIR graph. `Limits` bounds logical tensor payloads,
argument and result bytes, independent window runs, scratch, publication
and aggregate work. Estimates exclude allocator overhead, kernel and
filesystem buffers, tooling, cache artifacts and metadata reads. Use
`Export` to set the largest shard payload and export read size. Each
result must fit one shard. The scratch planes remain private until the
SDK publishes a new checkpoint after all tiles complete.

The trace digest binds the typed plan and the ordered input, prior and
output payloads. It excludes backend counters. Use `compare` for a bounded
chunkwise comparison across runs. With `--against`, the reference can
use a different partition of the same equation. `check` independently
evaluates a complete small problem with exact arithmetic. `probe` does
the same for selected result coordinates using bounded pages. A
derivative replaces the differentiated factor with the cotangent and
sums over the remaining free labels. Probe success covers those
positions only. `--check` on a native run additionally compares each
tile and residual against the local interpreter before publication.
The [opt-in SimX test](../../tests/compiler/test_streaming_simx.py)
exercises cooperative WMMA, exact tails, diagonal gradients and replay
from a populated module cache.
