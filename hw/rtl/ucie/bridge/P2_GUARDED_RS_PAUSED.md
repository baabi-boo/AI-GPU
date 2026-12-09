# Optional coherent P2 pause and resume

This optional modeled route adds an exact epoch-scoped pause between
rounds. It does not let a pause consume an earlier held report, nor does
it release the original window. Resume is a distinct paid action, and
only that matching action reloads the entire original period. The default
route is unchanged.

The fixture authorized three rounds in one epoch and one upper aperture.
After the first report was paid, the first pause took at the last
countdown edge. No RUN appeared while paused; independent coherent
traffic completed. Resume restored the full interval and the next real
RUN transferred 71 modeled cycles after that resume. An actually offered
second pause stayed unaccepted while the second report was held, and took
only after its payment. The real disable retired that paused epoch and
no third RUN was accepted during the remaining modeled observation window.

| Configured checks | Modeled cycles | Patrol rounds | Native reads | Modeled PHY reads | Coherent replies |
|---:|---:|---:|---:|---:|---:|
| 9,732 | 1,084 | 2 | 4 | 4 | 3 |

The two read columns count the same four transfers at two boundaries.
The isolated owner passed 85 unit checks and generic structural
elaboration. These results do not qualify physical HBM, device timing,
or fault recovery. A source-level hard park is not the same as a
clean disable; this mounted case verifies only the clean sequence.

From an out-of-tree RV64 `aigpu-b2-tile` configuration, run
`make wave16-p2-guarded-rs-paused` with pinned Verilator 5.050.
Configured source: [`6179f0f`](https://github.com/baabi-boo/AI-GPU/commit/6179f0ff01404cbe08833a604303cda778b2e7ea). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-p2-guarded-rs-paused.json).
