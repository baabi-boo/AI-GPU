# Guarded metadata page rollover

Use a clean checkout, the pinned Verilator 5.050 toolchain and a separately
configured RV64 B2 build directory. Run the normal hardware configuration
generation, then run the opt-in `wave16-dxa-metadata-warm` Make target with
`W16_VERILATOR=/path/to/pinned/bin/verilator`. The target does not change
default profile behavior. Its [measured evidence](evidence/b2-wave-16/w16-dxa-metadata-warm.json) binds the
healthy and matched media-error processes to [`05d0bb2`](https://github.com/baabi-boo/AI-GPU/commit/05d0bb2db9f242425bee2d22aee14bb787a4973e).

The old drain binder observes real accepted ingress, AXI AR/R, staged
receipts and retired host completions; it cannot drive their readiness.
The new rollover owner closes fresh intake while old jobs are allowed to
run and complete. The profile's exact stock-derived metadata queue routes
one separately owned revoke to the original guarded read window, preserves
the original write grant, and admits replacement writes only after the
closed window and paid revoke agree. The replacement's new page generation
is distinct from each job epoch. The held activation result does not publish
the new epoch until accepted, and a late independent fault vetoes activation
even if a held successful receipt cannot change status. A stale generation cannot book a new
job even after activation.

| Modeled operation | Healthy | Failed third replacement write |
| --- | ---: | ---: |
| Original paid host completions | 2 | 2 |
| Paid read-window revoke | 1 | 1 |
| Replacement physical-model write commands | 4 | 3 |
| Successful replacement physical-model writes | 4 | 2 |
| Paid replacement read install | 1 | 0 |
| Replacement physical-model reads | 4 | 0 |
| Replacement descriptors actually staged | 2 | 0 |

The healthy fixture observes different protected data returned and checks
real queue tickets 192 and 256 after the original retirement tail reaches
128. Both runs hold the original completion receipts and the new terminal
under backpressure. The negative run checks the failed line and untouched
line against their retained old codewords; it does not undo the two
successful replacement writes. This proof begins rotation after the two
original acquisitions have staged; it does not cover actively offered old
ARs at rotation, a second host doorbell, execution or retirement of a new
job, recovery after a failed rotation, arbitrary repeated rotation, or
physical HBM timing, performance, or qualification.
