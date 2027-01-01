# Current project status

## B2 integration

The [current integration](b2-integration.md) at `87bf370b8` has
448,517 verified production lines and 479,029 separate verification
lines. The [README](../../README.md#b2-progress) lists each production
area. The local decoder supports PEFT adapters, JSON constraints and
paged beam search. Separate workers can [share prompt state](../designs/b2_serving_prefill.md).
The [host converter](../designs/b2_serving_quantize.md) prepares and
verifies GPTQ and AWQ weight layouts from dense checkpoints. It can
[choose a subset under a byte limit](../designs/b2_quantize_budget.md)
and [compare predictions](../designs/b2_decoder_comparison.md).
The compiler handles device helpers, segmented scans, variable-length
reductions and [tensor contractions](../designs/b2_compiler_einsum.md).
Distributed scorers can [retain compact operands](../designs/b2_distributed_compact.md).
Local workers can restore training state while changing
the owner count and [scoring backend](../designs/b2_distributed_nativebench.md).
Opt-in SimX comparisons exercise HBM timing, tensor memory and network interfaces.
Four interconnect problems remain open. They involve [reply overlap and escape
packet assembly](../designs/b2_simx_niu.md), [multicast reservations](../designs/b2_simx_router.md#multicast-admission-hazard)
and [repeated contributions](../designs/b2_simx_collective.md#held-valid-replay-and-mitigation)
in the standalone collective extension. A fifth issue affects [partial
tensor memory writes](../designs/b2_simx_tmem.md#uncorrectable-partial-write).
With a double-bit fault, a bank can preserve bad bytes and replace the
check bits. The checked simulator path rejects that update.

The developer tools now live outside the hosted compiler cache
after [PR #28](https://github.com/baabi-boo/AI-GPU/pull/28) exposed a
source relocation conflict. Check the linked runs for hosted results.
Wave 16 remains in progress. P01-A03 remains blocked on vendor XRT
hardware emulation. P00 and P02–P06 are complete within their accepted
scope. P07–P11 have yet to start.

## Earlier integration checkpoints

The [PR #28 software checkpoint](b2-software-handoff.md) at `9f4623037`
has 392,043 verified production lines and 446,932 separate verification
lines. PyTorch autograd comparisons passed for dense, routed and
attention kernels on the host and RV64 SimX. Three low-rank adapter
steps matched the CPU reference using host SGD. Separate optimizer
tests covered native updates and overflow handling. Three FP8
projection updates with scaled gradients matched a PyTorch reference
on the host and RV64 SimX. The Linux driver compiled offline against
Debian 6.12 headers. Control operations, virtual address translation
and managed page handling ran on a mock PCI endpoint. Two local
PyTorch processes reproduced five full-batch momentum updates with
host communication. Native MX and dense WGMMA programs passed on
the RV64 tile simulator. So did sparse vocabulary updates, all eight
QKV derivatives and a chunked language-model loss. The 684-test
PyTorch host run covered document isolation, replicated attention
heads, decoder training, fused feed-forward layers, static graph
compilation, calibrated low-bit projections, gated recurrent mixers
and spatial training. Follow-up tests cover nearest-neighbor index
rounding and early memory rejection. A standard PyTorch model used
eight native calls including four pullbacks. A local Transformers
ResNet ran through standard ATen calls and through adapted layers
using the host library. Separate RV64 tests cover a small classifier,
deformable convolution and rotated region pooling. Cached compiler
replay on SimX matched the first run for a classifier and causal
attention, including their backward graphs.
Two compiled residual training steps with batch statistics and
post-training inference passed on RV64 SimX. The compiler can also
differentiate TensorIR graphs directly. All six classifier outputs
matched bitwise, including five generated gradients. A fused
cross-attention comparison checked all sixteen native derivatives.
Further kernel checks cover bidirectional recurrent networks and
connectionist temporal classification. Strided NumPy transfers and
file-backed checkpoint history ran on the software board.
Three local processes saved a sharded checkpoint that two processes
restored with new tensor axes. Compiled AdamW and Adafactor runs
matched their reference updates across 1,038 RV64 simulator stages.
Native comparisons now include CTC prefix search, forced alignment,
joint transducer gradients and short-time Fourier transforms.
A recurrent acoustic encoder, projection and CTC objective completed
three forward and three backward calls on each backend. The loss
and all seven derivatives agreed with PyTorch within 4.77e-7.
The compiler routed four clients through two batches, then replayed
each client result with its assigned adapter. A separate host test
restarted sparse optimizer state on two processes after saving with
three. These are local software measurements.
Streaming attention now supports cache eviction and beam forks with
explicit host transfers. The compiler reproduced all four dependent
turns in each of two RV64 SimX configurations. Other simulator checks
compared contrastive training, triplet selection and differentiable
alignment with reference results. Transducer beam search ran on the
host. The latest host runs passed 803 PyTorch tests, 758 compiler,
SDK and frontend tests, 326 runtime and distributed tests and 223 B2
project tests.
The earlier strict governance run at `9d6cf546b` recorded six failures
and 57 errors. The [handoff](b2-software-handoff.md#review-and-open-work)
lists focused reruns. Full qualification remains open.
The RV64 tests include an update to a tiny decoder and separate
selective scan, grouped convolution and gated delta comparisons.
The mock driver now exercises queue dispatch, thermal and ECC reporting,
slice quarantine, guarded recovery and compressed page eviction.
The runtime can use those
queues with host staging, page-limited graph execution and sparse
checkpoint migration. Six launches exercised the updated bridge on
RV64 SimX. The compiler ran routed expert layers with a compacted
constant bank and direct and staged structured sparse kernels.
Implicit matrix schedules also ran grouped convolution and both
adjoints on SimX. C17 and Python clients exercised the software
device and managed checkpoint path.
The optional mock evidence provider uses
temporary software keys only.
Paged and compressed attention and grouped experts ran inside small
decoders with RV64 SimX. Rank-local collective workers completed 160
verified simulated launches using host transport. Kernel tuning and
replay, HTTP streams and standalone decompression RTL checks passed. The RV32 DXA
parity and performance checks passed after the simulator shutdown fix.
Indirect allocations remain with default Ramulator. The P248 public
demo exceeded its translation time limit on this host. Wave and phase
gates are unchanged.

**ADR-007 (`aigpu-b2` Commercial Pre-Silicon Program, Waves 13–32) merged to `master` via [PR #7](https://github.com/baabi-boo/AI-GPU/pull/7) (`456d6d4`):**
`W13` and `W14` remain **complete**. `W15` is **complete in pre-silicon scope** at [`ce1cf80`](https://github.com/baabi-boo/AI-GPU/commit/ce1cf80364fee7dd68791e830054ed94967c81d9): 8,102 checks across 11 simulator targets with zero assertion failures, 7 clean lint targets, 10 bounded proof targets with 70 covers, 8 leaf synthesis checks, and 4 independent reviews. That verified baseline is **`72,931 / 500,000`** production lines (`14.59%`) and **`27,920`** separate verification lines. See the [Wave 15 evidence](evidence/b2-wave-15/summary.json) and the [wave ledger](b2_program_ledger.json).

**[Wave 16](b2-wave-16.md) is in progress.** The standalone HBM scheduler and SECDED
checkpoint passed [92,826 checks](evidence/b2-wave-16/w16-a.json) and independent leaf review.
The historical P246 release tree counted **143,988 / 500,000 production lines** (28.80%) and **331,687 separate verification lines**.
The configured paired second modeled source-window proof ran at [`e915253`](https://github.com/baabi-boo/AI-GPU/commit/e915253a19d17d2c3ae45cb45a05502bb7ffe9b1).
The [paired second source windows](evidence/b2-wave-16/w16-dxa-cold-second-source-windows.json) paid two READ-only stock installs on the original reader slots before the second import took. Actual source reads delivered the exact input bytes. Both separate stock disables paid after the healthy modeled P245 retirement and empty witness. The existing later result media error still withheld retirement and source closure. The 64-byte first-only output and the explicit 200-byte pair stayed byte-identical. No third generation, additional host result, or physical memory qualification was established. See [the exact replay and scope](dxa-cold-second-source-windows.md).

For a new multiply, [build one P248 model and run the smoke test](dxa-cold-pair-replay.md#run-one-model-with-real-smoke-tests).
The [signed INT8 client](../designs/dxa_int8_gemm.md) requires an actual
two-result model. A failed second read blocks output publication. After
the [P247 error report](dxa-cold-second-read-failure.md) is accepted, the
[optional P248 path](dxa-cold-second-source-error-revoke.md) can revoke the
two source permissions. The write grant and TMEM lease stay fenced.
For predecessor comparisons run the [full replay](dxa-cold-pair-replay.md).

The [P248 handoff](dxa-cold-handoff.md) records 23 smoke-test model
starts at [`d1676c431`](https://github.com/baabi-boo/AI-GPU/commit/d1676c431a04054cd7af164999d8a74dfa4e0bdd).
Six healthy workloads returned all 200 cells correctly. Two injected
read errors preserved the prior output. The committed ADR-007 tracker
counted 147,948 production lines (29.59% of 500,000) and 342,441
verification lines at that revision. It floors negative per-file deltas
and classifies `sim/common` as SimX. This accounting establishes no
stock processor timing or parity result.

The [hosted checks at `3e7f3fb`](evidence/governance/history-yosys-p06.json)
passed 5,905 governance tests without a skip. The separate P06 probe
observed pending reads in both contexts and rejected the always-zero
control. These results apply to the recorded revision. Wave 16 acceptance
is open. P01-A03 still requires vendor XRT `hw_emu` evidence and P07
depends on that gate.

The [paid second tensor-memory retirement](evidence/b2-wave-16/w16-dxa-cold-second-tmem-lease-retire.json) fenced one exact lease after the separate second host result paid. The modeled stock allocator paid a distinct DEALLOC and then an independent empty QUERY; the lower and public receipts paid separately. The retired-row replay raised an upper fault but the same owned stock cleanup paid, without a clean frame or reuse witness. The existing 64-byte first-only output and explicit 200-byte pair stayed byte-identical. No third setup, new host packet, new native data access, hardware approval, or zeroization was established. See [the exact replay and scope](dxa-cold-second-tmem-lease-retire.md).

The [second paid host result](evidence/b2-wave-16/w16-dxa-cold-second-paid-host-result.json) paid one distinct modeled endpoint after the actual read-only and WRITE-only revokes and the successful typed close. The explicit `--framed-results` mode emitted the first and second 64-byte results in one 200-byte envelope; ordinary binary output still held only the first 64 bytes. An already offered packet under late fault drained without a clean envelope. Failed predecessors and a stale host tag could not pay a new packet. This added no native data operation or second lease retirement. See [the exact file ABI and replay](dxa-cold-second-paid-host-result.md).

The [second guarded WRITE-window retirement](evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-write-close.json) paid the exact modeled stock WRITE-only revoke after the second verified result and its separate read-only revoke. The booked fault paid the same native cleanup as a typed protocol diagnostic, not success. The close added no data-plane work or host packet; the second allocation remained live and successful stdout still held only the first 64 bytes. See [the exact replay guide](dxa-cold-second-guarded-result-write-close.md).

The [second guarded result verification](evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-verify.json) paid one modeled read of beat 13 at 0x340 after the exact P241 write and a distinct read-only native permission install. It verified 64 internal bytes against independent signed I32 and all 576 returned physical bits, then paid a read-only revoke. A separate actual modeled read error paid native status 5, verified no bytes, and paid the same scoped revoke. The successful binary still emitted only the original 64-byte packet. This does not revoke the distinct second write grant or deliver a second host result. See [the exact replay guide](dxa-cold-second-guarded-result-verify.md).

The [second guarded result WRITE](evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-write.json) committed one modeled beat at byte address 0x340 after the exact P240 write-only grant. All 576 physical write bits matched a reference built from the independent signed I32 result. The separate modeled media error paid native status 5 without committing; two accepted scoped protocol probes drained without promoting their outcomes to success. Only the original 64-byte packet remained on stdout. This adds no second HBM readback, host result or revoke. See [the exact replay guide](dxa-cold-second-guarded-result-write.md).

The [second guarded destination authorization](evidence/b2-wave-16/w16-dxa-cold-second-result-auth.json) paid one exact modeled stock configuration after the distinct P239 result-row load and the original destination's verified retirement. It installed only the second write permission for [0x340, 0x380); its data path remained disconnected. The canceled compute, retired-tag and bad-CRC cases installed nothing. The result remained in the model, and stdout still contained only the original 64-byte result. See [the replay and scope guide](dxa-cold-second-result-auth.md).

The [second stock result-row readback](evidence/b2-wave-16/w16-dxa-cold-second-result-readback.json) paid one actual modeled stock load after P238's paid store. Its 64 bytes matched the prior stock-store data and independent arithmetic for all 16 signed I32 values. The explicit pre-native abort, retired tag and CRC rejection did not reach the second result-row load. Only the original 64-byte result was emitted to stdout. This did not add a second result destination, HBM transfer or host packet. See [the exact replay guide](dxa-cold-second-result-readback.md).

The [second stock result writeback](evidence/b2-wave-16/w16-dxa-cold-second-result-writeback.json) paid a stock store acknowledgement and all eight origin-qualified bank bits for the 64-byte second result. All 16 signed I32 values matched independent arithmetic. The exact pre-native abort paid once without a new compute or store; the only successful stdout payload remains the original first result. No second-result HBM transfer or second host output was tested. See [the exact replay guide](dxa-cold-second-result-writeback.md).

The [second native compute](evidence/b2-wave-16/w16-dxa-cold-second-native-compute.json) matched independent arithmetic for all 16 signed I32 values. An exact explicit abort paid one held local cancellation before native execution, with zero new native compute work. Earlier stock readback still paid. The only successful host output is the unchanged first 64-byte result. See [the exact replay guide](dxa-cold-second-native-compute.md).

The [second import's stock readback](evidence/b2-wave-16/w16-dxa-cold-second-import-readback.json) paid two actual stock LD terminals after the separate second import. All 128 observed bytes matched independent gzip decompression. The alias and CRC failures authorized no second-import stock LDs. The named source is [`56f1636`](https://github.com/baabi-boo/AI-GPU/commit/56f1636d1c7e49bd6cd5c402b972b4181729da72); the 64-byte host result still belongs to the first job. This does not execute a second compute or qualify physical hardware. See [the replay guide](dxa-second-import-stock-readback.md).

The [second guarded import](evidence/b2-wave-16/w16-dxa-cold-second-import.json) pays after the second stock lease, for a different decoded image and fresh store identity. Both matching stock store ACKs and all 16 modeled bank commit bits qualify. The second lease remains live; this proof does not admit a second compute or second host result. See [the replay guide](dxa-cold-second-import.md).

The [origin-qualified guarded import](evidence/b2-wave-16/w16-dxa-stock-origin-qualified-import.json) requires the actual stock writer tag in addition to the existing paid ACK, address and data. That earlier opt-in mounted proof preserved the first job and the second lease without admitting a second import. See [the replay guide](dxa-stock-origin-qualified-import.md).

The optional [stock store origin proof](evidence/b2-wave-16/w16-tmem-stock-store-origin.json) matched both real stock store tags to 16 bank commits and checked stock load readback. The stores used the same warp, addresses and data, with different tags. That proof did not authorize a mounted import. See [the replay guide](tmem-stock-store-origin.md).

The [passive full-write origin witness](evidence/b2-wave-16/w16-tmem-full-write-origin.json) follows accepted nonzero-mask lanes through the real stock serializer, crossbar and ECC SRAM without affecting writes. The test fixture supplies the writer identity; it is not an importer credential. See [the replay guide](tmem-full-write-origin.md).

The [second stock tensor-memory lease](evidence/b2-wave-16/w16-dxa-cold-second-stock-lease.json) admits one distinct prepare cookie after the second boot proof is paid. The real stock ALLOC and QUERY completed before the lease was confirmed; that proof did not admit a second import, compute, or result. See [the replay guide](dxa-cold-second-stock-lease.md).

The [paid source boot rearm](evidence/b2-wave-16/w16-dxa-cold-paid-boot-rearm.json) authorized a second readback-verified image only after the first job's source-close receipt paid. That proof did not admit a second job. See [the replay guide](dxa-cold-paid-boot-rearm.md).

The [two-image guarded boot wrapper](evidence/b2-wave-16/w16-hbm3e-guarded-second-boot-image.json) verifies a new image after an exact retirement and lower-idle witness. It never recycles the first tag bank for the second image. See [the replay guide](hbm3e-guarded-second-boot-image.md).

The [paid cold-source retirement](evidence/b2-wave-16/w16-dxa-cold-paid-source-retirement.json) follows the original stock lease close. All three modeled codec cases paid the separate logical retirement. See [the replay guide](dxa-cold-paid-source-retirement.md).

The [paid cold-job lease close](evidence/b2-wave-16/w16-dxa-cold-paid-result-lease-retire.json) ties the original completed result to a separate stock tensor-memory release. All three modeled codec cases retained their original payload and paid a close. See [the replay guide](dxa-cold-paid-result-lease-retire.md).

The [paid tensor-memory close owner](evidence/b2-wave-16/w16-dxa-paid-tmem-lease-close.json) lets a caller release and reopen the fixed stock allocation after deallocation and a separate empty query. This is allocator-level scope, not a second cold tile job. See [the replay guide](dxa-paid-tmem-lease-close.md).

The [reusable guarded record service](evidence/b2-wave-16/w16-dxa-guarded-record-reuse.json) reads gzip, raw LZ4 and raw Snappy records in one coordinated reset. It rejects an old lower read tag instead of spending newer read debt. See [the replay guide](dxa-guarded-record-reuse.md).

The [selectable cold codec profile](evidence/b2-wave-16/w16-dxa-selectable-cold-codec-record.json) uses one optional model build to request gzip, raw LZ4, or raw Snappy. All three returned the expected 16 values in separate runs; malformed inputs returned no payload. See [the replay guide](dxa-selectable-cold-codec-record.md).

The [checked raw input profiles](evidence/b2-wave-16/w16-dxa-checked-raw-cold-records.json) run LZ4 or Snappy through the guarded source, stock tensor memory and result delivery. Both valid inputs returned all 16 expected values. Changed and truncated blocks returned no payload. See [the replay guide](dxa-checked-raw-cold-records.md).

The [optional destination selector](evidence/b2-wave-16/w16-dxa-cold-destination-slots.json) books either of two fixed guarded output slots. Both modeled PHY lanes returned the same independently checked result, with no traffic to the unselected slot. A failed lane-1 destination write returned no bytes. See [the replay guide](dxa-cold-destination-slots.md).

The [optional paid-result port](evidence/b2-wave-16/w16-dxa-cold-paid-result.json) lets a file caller receive the actual guarded tile result after verification and the stock write close. Sixteen signed 32-bit values matched an independent calculation. Neither a bad CRC nor a failed output write emitted payload bytes. See [the replay guide](dxa-cold-paid-result.md).

The [modeled output WRITE fault](evidence/b2-wave-16/w16-dxa-cold-output-write-error.json) pays the held failure from the stock tile, then closes the write grant without starting verification. The failed destination word is not committed. See [the replay guide](dxa-cold-output-write-error.md).

The [file-fed K-pair simulator](evidence/b2-wave-16/w16-dxa-cold-kpair-host-sim.json) runs the optional guarded tile from an ordinary gzip file and empty modeled media. The valid file paid all seven host receipts, verified 64 result bytes and closed the write grant. A CRC trailer fault stopped before compute or output. See [the replay guide](dxa-cold-kpair-host-sim.md).

The [optional guarded cold tile](evidence/b2-wave-16/w16-dxa-guarded-cold-product-tile.json) composes source upload, stock TMEM, export and verified close behind the product interface, without exposing the raw guard or allocation authority. See [the replay guide](dxa-guarded-cold-product-tile.md).

The [guarded cold source upload](evidence/b2-wave-16/w16-dxa-guarded-cold-source-upload.json) uses real accepted source writes and verification reads through a fifth client of the modeled memory controller. The original import waits for the paid boot report and settled mount. See [the replay guide](dxa-guarded-cold-source-upload.md).

The [stock TMEM lease](evidence/b2-wave-16/w16-dxa-stock-tmem-lease.json) gates the guarded export service on an actual ALLOC, a separate exact QUERY and a paid setup report. The mounted service no longer infers allocation from a testbench hierarchy probe. See [the replay guide](dxa-stock-tmem-lease.md).

The [reusable guarded export service](evidence/b2-wave-16/w16-dxa-guarded-export-service.json) now owns the original export, readback and window-close wiring inside production RTL. Its optional mounted replay also checked the early write-media opt-out. See [the replay guide and scope](dxa-guarded-export-service.md).

The [paid write-media close](evidence/b2-wave-16/w16-dxa-paid-write-media-close.json) retires the original write window after acceptance of a matching early media failure, without issuing readback or turning failure into success. See [the replay guide and scope](dxa-paid-write-media-close.md).

The [verified read-error close](evidence/b2-wave-16/w16-dxa-verified-read-error-close.json) can also retire the earlier write window after acceptance of an identity-matched readback error, without changing the failed report. See [the replay guide and scope](dxa-verified-read-error-close.md).

The [verified write-window close](evidence/b2-wave-16/w16-dxa-verified-write-close.json) preserves the earlier write grant through the accepted matching verification report and then pays the separate stock write-window revoke. See [the replay guide and scope](dxa-verified-write-close.md).

The [opt-in readback close-out](evidence/b2-wave-16/w16-dxa-readback-revoke.json) pays the actual HBM read-window revoke response before reporting verification. The earlier install and read evidence stay intact. See [the replay guide and limits](dxa-readback-revoke.md).

The [mapped TMEM retirement repair](evidence/b2-wave-16/w16-dxa-tmem-paid-route.json) preserves acceptance of a valid paid import identity in generic synthesis. The protected result export and verification cases repeat on the repaired RTL. See [the replay guide](dxa-tmem-paid-route.md).

The [connected handoff and POST writer](evidence/b2-wave-16/w16-dxa-handoff-post-transport.json) blocks warm admission until the original cold write handoff is paid. The connected directed and mapped cuts preserve the booked response owner. See [the replay guide and limits](dxa-handoff-post-transport.md).

The [initial scoped writer claim](evidence/b2-wave-16/w16-dxa-scoped-writer-route-claim.json) uses the paid retained activation, exact prior retirement and the idle original writer. The mounted check withheld authority for eight samples, then accepted one route claim. See [the replay guide](dxa-scoped-writer-route-claim.md).

The [mapped handoff and ingress repairs](evidence/b2-wave-16/w16-dxa-mapped-ingress-chain.json) restore two independent paths: the paid cold-to-warm writer switch and the checked descriptor fetch. See [the replay guide and proof limits](dxa-mapped-ingress-chain.md).

The [shared POST writer](evidence/b2-wave-16/w16-dxa-shared-post-writer.json) selects return readiness from the booked lane. Its directed mounted case held the original scoped response despite eager wrong-lane readiness. Separate mapped checks prove that both writer entry points can pay a known AXI-Lite response. See [the replay guide and limits](dxa-shared-post-writer.md).

The [public dispatch observation](evidence/b2-wave-16/w16-dxa-dispatch-observation.json) distinguishes a genuine held dispatch from acceptance. With test-only backpressure, the mounted case held an original offer for eight edges and accepted it once. See [the directed tests and replay guide](dxa-dispatch-observation.md).

The [public retirement observation](evidence/b2-wave-16/w16-dxa-retire-observation.json) distinguishes a real stock retirement from a paid original result that cannot release its slot. See [the directed tests and replay guide](dxa-retire-observation.md).

The [public stage observation](evidence/b2-wave-16/w16-dxa-stage-observation.json) distinguishes a genuine held offer from a stage acceptance. The optional mounted test held an exact stage with READY low, then resumed one genuine transfer. See [the observation and replay guide](dxa-stage-observation.md).

The [checked ledger witnesses](evidence/b2-wave-16/w16-dxa-checked-ledger-witness.json) supply the real scoped POST gate and retained host lookup. The optional model withheld a POST with both stock stages paid but the second ledger receipt absent. See [the witness and replay guide](dxa-checked-ledger-witness.md).

The [writer debt-lane controller](evidence/b2-wave-16/w16-dxa-post-writer-debt-lane.json) routes the held response to the requester that actually booked it. A new prospective warm selection did not steal the old scoped response in the mounted model. See [the acceptance and replay guide](dxa-post-writer-debt-lane.md).

The [tracked scoped AXI-Lite writer](evidence/b2-wave-16/w16-dxa-tracked-axil-writer.json) now uses the same registered split-write implementation for bounded POST and the original fixed transport. Both the mounted proof and the separate real cold simulator passed. See [the writer and compatibility guide](dxa-tracked-axil-writer.md).

The [tracked shared POST controller](evidence/b2-wave-16/w16-dxa-tracked-post-owner.json) now supplies the bounded and reusable owners through one RTL state-machine implementation. The optional configured proof matched all 18 prior mounted outcomes. See [the replay and compatibility guide](dxa-tracked-post-owner.md).

The [rearmed scoped POST](evidence/b2-wave-16/w16-dxa-rearmed-scoped-post.json) reused the existing modeled writer and owner for the fifth pair, then actually retired 576 and 640 in the healthy run. See [the verified scope and failure case](dxa-rearmed-scoped-post.md).

The [settled generation drain fence](evidence/b2-wave-16/w16-dxa-fifth-generation-fence.json) bounded a fifth modeled window against the real previous fourth retirements. Checked staging reached 576 and 640; stock qualification and retirement stayed at 512. See [the exact scope](dxa-fifth-generation-fence.md).

The [reusable scoped C++ POST client](evidence/b2-wave-16/w16-dxa-scoped-post-client.json) drove the fourth modeled POST after actual checked intake and observed the original host results and stock retirement separately. See [the client contract and proof](dxa-scoped-post-client.md).

The [scoped fourth POST](evidence/b2-wave-16/w16-dxa-scoped-fourth-post.json) used the same stock split writer to publish tail 512, then paid the actual original results and retired 448 and 512 in the healthy modeled run. See [the measured scope](dxa-scoped-fourth-post.md).

The [reused protected warm lifecycle](evidence/b2-wave-16/w16-dxa-reusable-warm-lifecycle.json) opened a fourth modeled metadata generation and staged 448 and 512 after real guarded writes and checked reads. The qualified and retired frontiers stayed at 384. See [the measured scope](dxa-reusable-warm-lifecycle.md).

The [prospective generation allocator](evidence/b2-wave-16/w16-dxa-generation-windows.json) mounted in front of the original protected rotate path and verified three contiguous, actually activated windows. It refused stale, gapped, aliased and over-capacity proposals without starting the lower transaction. See the [configuration and limits](dxa-generation-windows.md).

The [typed third host client](evidence/b2-wave-16/w16-dxa-typed-third-client.json) issued the modeled third POST and observed the genuine original completions and retirements at 320 and 384. It uses separate actual activation, checked stage, POST, host grant and retirement witnesses. See the [typed client guide](../../sw/runtime/include/experimental/DXA_THIRD_POST_CLIENT.md).

The [third-page stock POST proof](evidence/b2-wave-16/w16-dxa-third-post.json) posted, dispatched and retired tickets 320 and 384 without another reset. A first-job completion-write error instead kept both slots owned and prevented ticket 384 from dispatching. See the [third POST guide](third-protected-page-post.md).

The [repeat protected metadata proof](evidence/b2-wave-16/w16-dxa-repeat-metadata.json) reopened a third modeled descriptor page without a reset and staged tickets 320 and 384. Qualification and retirement stayed at 256: the new jobs did not dispatch. A failed replacement write kept the page closed, and a separate failed metadata read denied new staging and retry. See the [repeat lifecycle guide](repeat-protected-metadata.md).

The [generation drain ledger](evidence/b2-wave-16/w16-dxa-generation-ledger.json) independently observed accepted stock work on the cold and warm pages. A genuine matched warm completion error did not earn a new clean seal. A control hid one real retirement only from the ledger: stock still reached ticket 256, but the ledger retained the prior seal at 128. See the [ledger guide](generation-drain-ledger.md).

The [typed warm host client](evidence/b2-wave-16/w16-dxa-warm-client.json) drove the actual optional modeled rollover and both replacement jobs through genuine accepted receipts. The client kept page activation, POST authorization, original completion, and each stock retirement separate. A reload error issued no new jobs; a completion write error preserved the original reported service without reusing the slot. See the [client guide](../../sw/runtime/include/experimental/DXA_WARM_CLIENT.md).

The [warm-page POST proof](evidence/b2-wave-16/w16-dxa-warm-post.json) dispatched and retired both replacement jobs without another reset. The genuine HI write advanced the stock queue while B was held, but the original warm host retirement remained blocked until the typed POST receipt was accepted. A matched original completion B error left the first replacement slot owned and the younger job undispatched. See the [warm POST guide](guarded-warm-post.md).

The [guarded metadata rollover proof](evidence/b2-wave-16/w16-dxa-metadata-warm.json) replaced the 256-byte descriptor page without reset. It kept both old jobs and their held completion receipts live until they retired, paid a real read-window revoke, wrote four replacement codewords, and paid a separate read reinstall. Only acceptance of the held activation receipt admitted the two replacement descriptors. A matched failed third replacement write preserved the two paid writes without reopening the page. The new descriptors were staged, not submitted. See the [rollover guide](guarded-metadata-rollover.md).

The [guarded DXA-to-INT8 proof](evidence/b2-wave-16/w16-dxa-lmem64-tmem-i8.json) moved modeled stock CTA0 local-memory data into native tensor memory and ran the stock signed 4×4×8 array without a host operand copy. Two input cases matched all 16 independently scored I32 cells; the original slot B report was held for four cycles before acceptance. Rank-two input, an original completion-write error and an original source ECC failure performed no optional import or compute. See the [integration guide](guarded-lmem-int8.md).

The [modeled SECDED proof](evidence/b2-wave-16/w16-dxa-modeled-ecc.json) exercised the actual stock ECC result on paid payload reads. One altered bit was corrected and both selected CTAs returned unchanged bytes. Two altered bits in the same codeword lane were detected in two separate slot tests, with no lower PHY error flag and no final LSU readback. See the [modeled ECC guide](guarded-simulator.md#exercise-modeled-secded-correction-and-detection).

The [modeled completion-error option](evidence/b2-wave-16/w16-dxa-modeled-completion-error.json) returns a matched failed host write response while retaining the original inner CTA byte report. All four response positions were verified. Failure in A left both slots live; failure in B retained A's retirement. Neither case exposed final LSU readback. See the [simulator guide](guarded-simulator.md#inject-one-modeled-host-completion-error).

The [one-shot modeled read-error option](evidence/b2-wave-16/w16-dxa-modeled-read-error.json) reaches the stock fault path without changing the input bytes. A late slot A failure retained 80 acknowledged bytes per selected CTA while B completed. A still completed successfully in the separate case that failed B's first payload read. Both batches retained their original completion reports and exposed no final LSU readback. An armed but unused beat did not change the ordinary result. See the [simulator fault guide](guarded-simulator.md#inject-one-modeled-payload-read-error).

The [wide guarded simulator profile](evidence/b2-wave-16/w16-dxa-guarded-sim-wide.json) raises the opt-in result limit to 96 bytes per selected CTA while preserving the 36-byte default. In the actual stock model, CTA 0 and CTA 2 each returned all 96 plain bytes and 95 raw-Snappy decoded bytes across 16 accepted modeled LSU row replies in total. The default binary rejected the same wide inputs before model traffic; the wide binary still rejected a stock source-span violation. See the [wide simulator guide](guarded-simulator.md#use-the-opt-in-wide-profile).

The [payload image builder](evidence/b2-wave-16/w16-dxa-payload-image.json) assembles exact 384-byte simulator inputs from bounded, non-overlapping binary segments. The host tool builds without Verilator. The optional stock-model test read a padded plain image and a raw Snappy stream ending at the window boundary; both selected CTAs returned the expected bytes. See the [simulator guide](guarded-simulator.md#assemble-payload-images).

The [image-to-column round trip](evidence/b2-wave-16/w16-dxa-le128-im2col-tool.json) authors no-swizzle rank-five records and verifies the stock modeled tensor mapper.
It passed **295** CLI checks for padding, dilation, signed origins, batch selection, and a full-physical-image span rejection. Both selected CTAs returned the expected bytes.
See the [descriptor authoring guide](guarded-le128-tool.md).

The [ordered affine round trip](evidence/b2-wave-16/w16-dxa-le128-affine-tool.json) authors and runs plain records with up to five dimensions.
The suite passed **258** CLI checks, including real stock rank-three, rank-four, and rank-five readbacks and a full-shape source denial.
See the [descriptor authoring guide](guarded-le128-tool.md).

The [two-dimensional affine round trip](evidence/b2-wave-16/w16-dxa-le128-affine2-tool.json) creates plain rank-two records and checks the stock modeled reads.
The CLI suite passed **230** checks across both-selected-CTA readback, mixed ranks, a full-physical-shape span denial, and the rank-one-only compression limit.
See the [descriptor authoring guide](guarded-le128-tool.md).

The [raw DEFLATE round trip](evidence/b2-wave-16/w16-dxa-le128-deflate-tool.json) creates descriptors with `pack-deflate` and runs caller blocks through the stock modeled decoder.
Its **218** CLI checks covered fixed-Huffman and stored-block readbacks and separate rejection tests for malformed, truncated, zlib-wrapped, and out-of-window inputs.
See the [descriptor authoring guide](guarded-le128-tool.md).

The [raw LZ4 round trip](evidence/b2-wave-16/w16-dxa-le128-lz4-tool.json) creates descriptors with `pack-lz4` and uses the stock modeled decompressor on caller input.
Its **183** CLI checks covered exact readback, a real LZ4 format error with original `[32,0,32]` committed counts and no LSU readback, a wrong-codec result, and stock source-span rejection.
See the [descriptor authoring guide](guarded-le128-tool.md).

The [LE128 command-line tool](evidence/b2-wave-16/w16-dxa-le128-snappy-tool.json) now writes descriptors for raw Snappy blocks with `pack-snappy`.
An end-to-end proof passed **150** checks using descriptors emitted by the tool. The modeled stock path accepted valid inputs, retained the real partial report for a bad copy offset, and rejected an out-of-window source span.
See the [descriptor authoring guide](guarded-le128-tool.md).

The [opt-in raw Snappy simulator proof](evidence/b2-wave-16/w16-dxa-guarded-snappy.json) passed **408** checks in seven CLI processes.
Modeled CTA readback matched the caller blocks, including after a literal changed. The bad copy offset produced the original failed report with `[4,0,4]` committed counts and no LSU readback.
See the [simulator guide](guarded-simulator.md).

The [host LE128 descriptor tool](evidence/b2-wave-16/w16-dxa-le128-tool.json) creates and inspects canonical input files without building the simulator.
The real modeled path accepted records authored by the tool and returned the expected 12- and 36-byte results on both selected CTAs. It separately rejected a canonical record whose source span was one byte too long.
See the [descriptor authoring and inspection guide](guarded-le128-tool.md).

The [variable-size guarded DXA simulator](evidence/b2-wave-16/w16-dxa-guarded-sim-sizes.json) supports **1–36 result bytes per selected CTA** with rank-one, uncompressed 8-, 16-, or 32-bit elements.
It reads only the modeled local-memory rows that contain committed bytes. Eight fresh CLI invocations passed **493** checks, and the original seven-invocation CLI suite still passed **275** checks.
See the [simulator build and input guide](guarded-simulator.md).

The [standalone guarded DXA simulator](evidence/b2-wave-16/w16-dxa-guarded-sim.json) passed **275** checks across seven CLI runs, plus **398** separate helper checks.
Changing only the input payload files changed all four readbacks from the modeled LSU in each successful run. A canonical record with an out-of-window span was rejected before device PHY reads or writes, completion writes, or LSU reads.
See the [simulator build and input guide](guarded-simulator.md).

The [opt-in detailed host client](evidence/b2-wave-16/w16-dxa-transport-client.json) passed **89,378** checks across eight modeled runs and **6,498** separate host-only checks.
It preserves the original partial [8,0,8] service result after a modeled payload-read error. In a separate run it retains the clean inner [20,0,20] result when the original completion writer's second B returns SLVERR.
See the [host client guide](../../sw/runtime/include/experimental/DXA_TRANSPORT_CLIENT.md).

The [opt-in trusted host transport](evidence/b2-wave-16/w16-dxa-guarded-transport.json) passed **65,957** checks across eight modeled runs, plus **847** independent writer checks.
Command capture, actual stock transfer, and accepted typed result are separate. The older stock HOST receipt cannot pay ahead of the original unpaid HI B.
See the [transport guide](../../hw/rtl/dxa/v2/B2_GUARDED_HOST_TRANSPORT.md).

The [opt-in guarded host batch](evidence/b2-wave-16/w16-dxa-guarded-batch.json) passed **45,830** checks across five actual modeled runs, plus **2,055** separate host-only checks.
The C++17 session drives protected provisioning, checked staging, the stock split doorbell, and exact typed completion summaries. No default backend or device transport changed.
See the [host submission guide](../../sw/runtime/include/experimental/DXA_GUARDED_BATCH.md).

The [opt-in DXA LE128 C++17 codec](evidence/b2-wave-16/w16-dxa-le128.json) passed **7,294** host-only checks and **8,311** separate differential checks against the unchanged stock RTL publisher and fetcher.
The optional package builds and installs independently of the default runtime. It validates record structure, not address authorization or dynamic span admission.
See the [codec guide](../../sw/runtime/include/experimental/DXA_LE128.md).

The [opt-in banked descriptor queue](evidence/b2-wave-16/w16-banked-descriptor-queue.json) passed **27,494** checks through independently paid protected writes and real four-lane modeled metadata reads.
New intake requires all four successful seed-write receipts, the paid read-only configuration, and acceptance of the typed activation report. Neither tested media failure staged a descriptor.
See the [design guide](../../hw/rtl/dxa/v2/B2_BANKED_DESCRIPTOR_QUEUE.md).

The [opt-in checked host descriptor intake](evidence/b2-wave-16/w16-host-descriptor-ingress.json) passed **23,100** checks across seven modeled runs.
It stages only a record validated after its two matching host reads, not on a raw return or doorbell write. Malformed responses and clean invalid records did not stage work.
See the [design guide](../../hw/rtl/dxa/v2/B2_HOST_DESCRIPTOR_INGRESS.md).

The [opt-in trusted descriptor queue](evidence/b2-wave-16/w16-guarded-descriptor-queue.json) passed **24,024** checks through the stock doorbell, guarded descriptor service, and completion writer.
Slot reuse requires two matched successful B responses and acceptance of the separate typed host report. A wrong ID on the second B or an accepted partial high-half tail write did not release either slot.
See the [design guide](../../hw/rtl/dxa/v2/B2_GUARDED_DESCRIPTOR_QUEUE.md).

The [opt-in modeled K16 memory readback](evidence/b2-wave-16/w16-gzip128-tmem-verify.json) passed **51,933** checks across six runs.
It verifies 64 bytes only after a paid guarded write and a separate matching read from the modeled memory, and distinguishes clean wrong data from a read media error.
See the [design guide](../../hw/rtl/dxa/v2/GZIP128_TMEM_VERIFY.md).

The [opt-in checked K16 result export](evidence/b2-wave-16/w16-gzip128-tmem-export.json) passed **7,265** modeled checks with one full guarded write.
A modeled write error ended with zero verified bytes; the clean TMEM read mismatch and corrupt gzip each issued no destination write.
See the [design guide](../../hw/rtl/dxa/v2/GZIP128_TMEM_EXPORT.md).

The [opt-in signed K16 tile writeback and readback](evidence/b2-wave-16/w16-gzip128-tmem-retired.json) passed **5,244** modeled checks.
The separate clean-but-wrong read scenario passed **5,244** modeled checks, ending in `READ_MISMATCH` and zero public data.
The corrupt-gzip case passed **3,496** checks without destination work. See the [design guide](../../hw/rtl/dxa/v2/GZIP128_TMEM_RETIRED.md).

The [opt-in guarded gzip128 to INT8 K16 path](evidence/b2-wave-16/w16-guarded-gzip128-tmem-kpair.json) passed **3,244** modeled checks.
A checked 128-byte record supplied two real tensor-memory rows and the existing signed array.
A corrupt gzip trailer passed **2,288** rejection checks, with no stores, loads or compute. See the [design guide](../../hw/rtl/dxa/v2/GUARDED_GZIP128_TMEM_KPAIR.md).

The [opt-in two-row signed INT8 K16 tile](evidence/b2-wave-16/w16-tmem-i8-kpair.json) passed **1,045** modeled checks.
Two native tensor-memory reads fed the unchanged array. A separate upper-row ECC case passed **857** checks
with no array work issued and an exact no-tile receipt. See the [design guide](../../hw/rtl/dxa/v2/TMEM_I8_KPAIR.md).

The [opt-in coherent P2 pause and resume check](evidence/b2-wave-16/w16-p2-guarded-rs-paused.json) passed **9,732** modeled checks.
An independent coherent read completed while patrol was paused. Resume restarted the entire interval,
and an accepted disable prevented a third round. See the [design guide](../../hw/rtl/ucie/bridge/P2_GUARDED_RS_PAUSED.md).

The [opt-in coherent P2 repair check](evidence/b2-wave-16/w16-p2-guarded-rs-repair.json) passed **5,054** modeled checks.
An unrelated coherent read completed while the original corrective write was held. The same-address
read waited for the matching native write receipt before issuing. See the [design guide](../../hw/rtl/ucie/bridge/P2_GUARDED_RS_REPAIR.md).

The [opt-in coherent P2 partitioned patrol](evidence/b2-wave-16/w16-p2-guarded-rs-partitioned.json) passed **6,525** focused modeled checks.
A separate **3,459**-check simulation refused one window crossing the two permitted ranges, despite an
unrelated coherent read completing normally. See the [design guide](../../hw/rtl/ucie/bridge/P2_GUARDED_RS_PARTITIONED.md).

The [opt-in coherent P2 programmable patrol](evidence/b2-wave-16/w16-p2-guarded-rs-programmable.json) passed **5,155** modeled checks.
A new epoch waited for the first report to be accepted. An unrelated coherent read completed while
the second patrol read was held; a refill and warm hit followed. See the [design guide](../../hw/rtl/ucie/bridge/P2_GUARDED_RS_PROGRAMMABLE.md).

The [opt-in programmable patrol windows](evidence/b2-wave-16/w16-hbm3e-rs-programmable-patrol.json) passed **6,811** mounted modeled checks.
Two authorized epochs selected one and two patrol beats respectively. An independent AXI read completed
while each older report was held. See the [design and reproduction guide](../../hw/rtl/hbm3e/RS_PROGRAMMABLE_PATROL.md).

The [opt-in coherent P2 patrol](evidence/b2-wave-16/w16-p2-guarded-rs-autonomous.json) passed **4,492** modeled checks.
Two periodic patrol rounds shared the original guarded memory path with three coherent replies.
A peer read completed while the first patrol read was held. The target then refilled and hit warm
while the first patrol report was held. See the [design and reproduction guide](../../hw/rtl/ucie/bridge/P2_GUARDED_RS_AUTONOMOUS.md).

The [opt-in audited rank-five affine profile](evidence/b2-wave-16/w16-dxa-audited-affine5.json) passed **381,577** modeled checks.
Each of two uploads fed two stock consumers: 32 source bytes and 16 fill bytes per consumer.
A modeled backing-read error preserved exactly 28 acknowledged bytes per consumer; an out-of-range
offer did not start stock work. See the [design and reproduction guide](../../hw/rtl/dxa/v2/AUDITED_AFFINE5_STOCK.md).

The [opt-in autonomous logical-RS patrol](evidence/b2-wave-16/w16-hbm3e-rs-autonomous-patrol.json) passed **11,002**
modeled two-round checks and **4,815** in a matching READ-error and explicit-rearm case.
One ARM produced two rounds; the second read the modeled data cleaned by the first round.
Disable prevented a third round; the already-owned read and its original round report still completed.
See the [guide](../../hw/rtl/hbm3e/RS_AUTONOMOUS_PATROL.md).

The [opt-in guarded cold source](evidence/b2-wave-16/w16-guarded-tensor-job-cold.json) passed **48,176**
modeled end-to-end checks and **14,386** for a matching final boot READ error.
The successful run wrote and verified all three source beats through the stock guard.
In the error run, the third verification READ failed after all three writes, so the descriptor stayed blocked.
See the [guide](../../hw/rtl/dxa/v2/GUARDED_TENSOR_JOB_COLD_SOURCE.md).

The [opt-in guarded tensor job](evidence/b2-wave-16/w16-guarded-tensor-job.json) passed **38,908**
modeled end-to-end checks, **28,000** for a readable bad CRC,
and **38,324** for a matching modeled write failure.
A single job descriptor drove the real import, compute, and export stages.
The stock read remained closed until the outer success was paid. See the [guide](../../hw/rtl/dxa/v2/GUARDED_TENSOR_JOB.md).

The [opt-in protected result export](evidence/b2-wave-16/w16-guarded-gzip-tmem-i32-result-export.json) passed **37,513**
modeled write-and-refetch checks and **37,459** for a matched modeled write failure.
The independent stock AXI read refetched all 64 bytes from memory in the success case.
The offered host read address stayed unaccepted in the failure case, so no backing read or host response occurred. See the [guide](../../hw/rtl/dxa/v2/I32_RESULT_EXPORT.md).

The [opt-in I32 tile writeback](evidence/b2-wave-16/w16-guarded-gzip-tmem-i32-writeback.json) passed **25,535**
modeled store-and-readback checks and **20,236** for CRC rejection.
The separately compiled **25,591** comparison still completed all eight
real modeled result writes, but hiding one write observation from the result
owner blocked result publication and readback over the measured interval. See the [guide](../../hw/rtl/dxa/v2/I32_TILE_WRITEBACK.md).

The [opt-in INT8 tile from TMEM](evidence/b2-wave-16/w16-guarded-gzip-tmem-i8-tile.json) passed **16,668**
modeled read-and-compute checks and **14,196** for CRC rejection.
A separate **16,672** read-bound comparison changed just one returned byte,
leaving SRAM unchanged and changing exactly four predicted outputs in one tile row.
The stock array stayed in its existing broadcast mode. See the [design guide](../../hw/rtl/dxa/v2/I8_TILE_FROM_TMEM.md).

The [opt-in guarded gzip TMEM import](evidence/b2-wave-16/w16-guarded-gzip-tmem-import.json) passed **14,878**
modeled import/readback checks, plus **13,539** for CRC rejection.
A separate **14,488** comparison withheld only one write observation:
all eight modeled SRAM writes and the stock ACK still occurred, but no
result or load was authorized during the bounded comparison. See the [design guide](../../hw/rtl/dxa/v2/GUARDED_GZIP_TMEM.md).

The [optional full clean-set policy](evidence/b2-wave-16/w16-p2-clean-paired-sram-full-set-plru.json) passed **112,036** modeled SoC checks.
Two paid warm reads changed which clean line a fifth fill replaced.
The evicted line refetched through backing without rewriting its existing
directory permission. The control without warm updates diverged at the
bank write offer, before acceptance. The default and dirty behavior
remain unchanged; see the [design guide](../../hw/rtl/coherence/l2_slc/P2_CLEAN_FULL_SET_PLRU.md).

The [optional clean demand repair](evidence/b2-wave-16/w16-p2-clean-paired-sram-demand-repair.json) passed **56,782** modeled SoC checks.
A correctable SRAM read repaired the affected word locally before the
normal response paid. The next read used the repaired row, reported
no correction, and did not trigger more backing traffic. The original
no-repair control offered a corrected endpoint hit without a scrub acknowledgment.
The checker stopped before accepting it; no public result was sampled.
The [design guide](../../hw/rtl/coherence/l2_slc/P2_CLEAN_DEMAND_REPAIR.md) separates this modeled result from physical qualification.

The [optional clean-fill placement](evidence/b2-wave-16/w16-p2-clean-paired-sram-empty-way.json) passed **51,075** checks.
An occupied clean way kept both sectors in SRAM rows 4 and 5 while a
different line in the same data-SRAM set used empty row 0. The three later warm
reads required no further backing reads. A separately compiled fixed-way
control diverged at B's bank-write offer before that write was accepted.
The [design guide](../../hw/rtl/coherence/l2_slc/P2_CLEAN_FILL_EMPTY_WAY.md) describes the unchanged default and dirty handling.

The [buffered P2 structural target](evidence/b2-wave-16/w16-p2-clean-paired-buffer-structural.json) accepted the production SoC with **80 ordered RTL inputs**.
The retained netlist contains **eight 8-by-72 directory memories** and
**four 16-by-576 stock data memories**. Yosys reported zero structural
problems before the topology check. This is not technology mapping,
timing, or hardware qualification.

The [optional buffered P2 hardware target](evidence/b2-wave-16/w16-p2-clean-paired-buffer-hardware-profile.json) elaborated the production SoC root with **71 ordered RTL inputs** and
**88 actual frontend reads**, including support headers and tools.
It builds through the ordinary hardware Make entry point without
a testbench, C++ driver, or fault variant; default hardware and
simulation targets are unchanged. This is elaboration, not a native or hardware result.

The [buffered readback fault check](evidence/b2-wave-16/w16-p2-clean-paired-buffer-verify-fault.json) passed **58,393** checks in each independently linked mounted run.
The younger distinct-line request was genuinely accepted before the
older directory write. When the selected readback check failed, the
older clean NACK was held and accepted unchanged. The buffered
request remained pending, unoffered, and unanswered through that
payment and eight later samples. This is not recovery or hardware qualification.

The [optional same-home ingress buffer](evidence/b2-wave-16/w16-p2-clean-paired-buffer-guarded-rs-soc.json) passed **52,885** checks in each independently built mounted set,
across two clean GETS scenarios. A different line was captured while
the older modeled read was still owed. It made no offer to the mesh
until after the predecessor's guarded return was accepted, and paid
while the older public result was held. The same-line control stayed
unaccepted through the older public payment. The downstream
transport kept one owner per home; this is not a throughput measurement.

The [paired release readback fault check](evidence/b2-wave-16/w16-p2-clean-paired-release-verify-fault.json) passed **61,760** checks in each independently linked mounted run.
A real directory write in the model was followed by one test-only
decoder-input error on its same-way reread. The exact verification
failed and kept the public result a NACK while the written row
persisted. The other home completed a warm request; the failed home
remained parked after its NACK was accepted. This does not qualify rollback or recovery.

The [optional atomic paired cache-line release](evidence/b2-wave-16/w16-p2-clean-paired-release-guarded-rs-soc.json) passed **66,874** checks in each independently linked mounted run.
A reader of only one half received a clean rejection without changing
the shared permission row. Two successful paired releases each used
one real same-way write and verified reread: the first preserved the
other reader, and the last cleared the row. The public held ACK kept
the same-line contender fenced until the older ACK was accepted. The release
itself issued no storage request. The 135 standalone policy checks are separate.

The [mounted paired-permission fault checks](evidence/b2-wave-16/w16-p2-clean-paired-permission-mount-faults.json) passed **70,056** checks in each direct or freshly configured two-model set.
A matched modeled READ error paid a held clean NACK without failed-home
directory access or data installation. A separately simulated correctable
directory lookup denied the one selected request without mutation, then
a fresh unaffected request paid DATA_S after a warm hit and verified
permission reread. These tests do not add production code or qualify hardware recovery.

The [optional P2 paired permission mesh](evidence/b2-wave-16/w16-p2-clean-paired-permission-guarded-rs-soc.json) passed **55,958** checks in each independently linked mounted run.
Two cores acquired clean read permissions for opposite halves of one
physical line, with independently observed valid data rows and a
common directory way. The last lower release left the upper permission
and data intact; the last upper release cleared metadata only. The
other home paid a genuine response while the older lower modeled read
was still owed. The protocol waits for actual data and permission
receipts before granting. Separate pin-level guard and coordinator
tests do not imply hardware or mounted fault recovery.

The [optional L2 clean paired permission directory](evidence/b2-wave-16/w16-l2-clean-paired-permission-dir.json) passed **6,729** checks per direct or configured verification set.
The standalone controller stores independent lower and upper reader
masks in one ECC-protected physical RAM row; the final lower release
preserved the upper reader. An `APPLIED` mutation receipt required a
write and separate verified same-way reread. Four separately compiled
diagnostics exercised corrected, uncorrectable and malformed read
returns, including verification failure after a real write without
granting permission or claiming rollback. A separate generic structural
check retained four 8-by-72 memories in the default geometry. This is
not a live SoC mount, default routing, or hardware qualification.

The [optional disjoint clean P2 windows](evidence/b2-wave-16/w16-p2-disjoint-clean-guarded-rs-soc.json) passed **31,323** checks per direct or configured verification set.
The two homes separately served lower and upper sectors over the same
mesh, including warm SRAM hits and real directory-only reader releases.
The upper request completed while the modeled lower READ error was still
withheld, then served a warm SRAM read after that error paid. In a
separately compiled overlapping-window
case, the wrapper withheld public READY and downstream VALID while all
four modeled lanes still refreshed. The separate leaf exercised **1,425,408**
policy input combinations. This is not same-line mixed-sector authority,
default routing, dirty ownership, or physical qualification.

The [optional upper clean reader release](evidence/b2-wave-16/w16-p2-upper-clean-release-guarded-rs-soc.json) passed **23,970** checks in each of two independently linked mounted runs, including
`make wave16-p2-upper-clean-release-guarded-rs-soc` with a fresh configured build.
The first real same-way PUTS update kept the peer reader; the final PUTS
waited through acceptance of the previous acknowledgment and invalidated
only that directory permission. A new GETS then used retained upper SRAM
without another modeled backing read. Another **21,723** isolated checks
and a compiled early-admission control tested the guard's response types
and acceptance fence. This option adds no dirty writeback, mixed-half
ownership, snoops, default routing, or physical HBM qualification.

The [optional upper clean P2 mesh](evidence/b2-wave-16/w16-p2-upper-clean-guarded-rs-soc.json) passed **17,237** checks
in each of two fresh mounted builds, including
`make wave16-p2-upper-clean-guarded-rs-soc`. Two real RTL mesh paths
carried equal-ID upper reads from separate modeled core ports. The
younger port's public response paid while the older modeled READ was
still owed.
Two later warm upper requests used actual SRAM rows without a new
backing READ. A separate matched modeled upper READ error returned a
clean NACK without installing a row. This is an opt-in upper GETS
profile, not default routing, release, writes, snoop service, or
physical HBM qualification.

The [optional failed-pair receipt detachment](evidence/b2-wave-16/w16-dxa-stock-failed-pair-receipt-detachment.json) passed
**1,432,858** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-pair-receipt-detachment`. The actual original
public host and later private pair responses paid separately. After a
genuine paid P127 success and distinct command, the original collector
cleared all three real receipt-valid bits on a single checked edge, keeping the
receipt data, both endpoint tombstones, active route and old leases.
A genuine P127 BAD_COMMAND, with no route-state transition, left the
collector intact. A separate **103,559**-check native simulation
blocked otherwise payable ACK payment on a late sealed DCR without undoing
the collector's state. No resource release or reuse is claimed.

The [optional failed-source route custody transition](evidence/b2-wave-16/w16-dxa-stock-failed-source-route-custody.json) passed
**1,225,217** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-route-custody`. A true paid P126
success and a separate command moved the actual selector into
FAILED_ROUTE_CUSTODY while retaining its original active route,
source and metadata windows, binder, both lender leases, and peer.
A genuinely paid P126 BAD_COMMAND, with no binder-state transition,
did not authorize the selector change. In a separate **103,069**-check
native test, current sealed DCR blocked an otherwise payable selector
acknowledgment payment without undoing the observed state. No release, reset,
or reuse is claimed.

The [optional failed-source binder custody transition](evidence/b2-wave-16/w16-dxa-stock-failed-source-binder-custody.json) passed
**1,018,637** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-binder-custody`. After the true paid
P125 success and a separately accepted command, the actual binder for
the selected 128-byte source entered FAILED_CUSTODY, still active under
its original group epoch and both member sequences. The prior lender
state, peer, old lender leases, and held route were unchanged. A genuine
paid P125 BAD_COMMAND, with no lender-state transition, did not establish
binder authority. A separate **102,540**-check
native test blocked an otherwise payable binder acknowledgment on a
current sealed DCR offer while retaining the observed binder state.
There is no release, rearm or reuse.

The [optional failed-source lender custody transition](evidence/b2-wave-16/w16-dxa-stock-failed-source-lender-custody.json) passed
**812,835** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-lender-custody`. After the true paid
P124 OK and a separate exact administrative command, the actual selected
128-byte lender moved to FAILED_HELD and withdrew its stored prepared
bit. Both original leases, epochs, paid write/B history and peer state
were retained. A held newer arm stayed denied without blocking the separate
transition. A genuine matched upper WRITE error granted no custody authority.
A separate **102,168**-check native test blocked the otherwise eligible
lower acknowledgment on a current sealed DCR offer while retaining the
actual FAILED_HELD state. No source was released or made reusable.

The [optional failed-source logical maintenance](evidence/b2-wave-16/w16-dxa-stock-failed-source-window-maintenance.json) passed
**610,487** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-window-maintenance`. After the real
P123 receipt was accepted, a distinct explicit command verified two
full-strobe zero writes and two protected readbacks in the selected modeled
128-byte window. The matched upper WRITE error confirmed only the lower
write and made no readback requests. Both cases preserved the peer, failed
group and original source loan, without release, restart or reuse. A
separate **101,791**-check native test blocked success on a current sealed
DCR offer after all four clean payments, while retaining the actual write
and readback progress. This does not claim erase, reader isolation or
physical memory qualification.

The [optional failed-source audit revocation](evidence/b2-wave-16/w16-dxa-stock-failed-source-audit-revoke.json) passed
**408,995** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-audit-revoke`. The modeled upper-B
READ fault left both earlier resident audits in place. Only after the
host actually accepted the matching P122 snapshot receipt did the real
auditor update the selected qualification mask from `11` to `01`. The
separate typed receipt remained held for eight cycles. Both original audit
record epochs, the peer's qualification, the modeled source bytes and the
failed source lease were retained. No source was released or made reusable.
A separate **94,906**-check test verified that a real current DCR offer
blocked an otherwise eligible write and retained `11`.

The [optional failed-source snapshot invalidation](evidence/b2-wave-16/w16-dxa-stock-snapshot-disposal.json) passed
**401,368** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-snapshot-disposal`. In the modeled upper-B READ
failure, the original P121 execution-abort receipt was accepted before one
actual selected snapshot validity update from `01` to `00`. The matching
disposal receipt was held separately before acceptance. It removed cached
read authority only. The modeled backing bytes, selected source loan,
failed group fence and sticky original media error were retained. It did
not erase data, release the source, or start another job. A separate
**92,436**-check live control-offer test blocked the otherwise eligible
invalidation on the same edge and kept the old valid mask.

The [optional stock DXA execution-abort checkpoint](evidence/b2-wave-16/w16-dxa-stock-abort-tombstone.json)
passed **393,798** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-abort-tombstone`. Only the directed modeled media
failure took the new path. The two independently accepted P120 discard
receipts were both required before the paired endpoint states recorded
one execution abort. The host accepted its separate abort receipt after
both recorded states were observed. The original failed group and selected
source ownership remained fenced: no ordinary retirement, source release,
barrier phase write, wake, or new job followed from the abort. A separate
**90,018**-check native test verified that a real modeled lane's unowned
completion blocked an otherwise eligible abort edge. This does not qualify
physical HBM or recovery of the failed job.

The [optional paid stock DXA barrier discard](evidence/b2-wave-16/w16-dxa-stock-failure-discard.json)
passed **373,087** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failure-discard`. The decoder emitted 37 transient
bytes, while each selected destination committed exactly 32 bytes before
the matching modeled upper backing READ error paid. The original
unsuccessful host result and the matching role
drains paid before each real reserved barrier state RAM was cleared. Both
receipts were held independently. Neither discard wrote the phase port,
woke a warp, retired the group, or released the source. A separate real stock
barrier fixture passed **1,552** checks including ordinary local reuse of its
slot after discard; it is not a second full-stock job or recovery proof.
Generated copies do not count toward the production LOC target.

The [optional ownerless dirty-resident read drain](evidence/b2-wave-16/w16-p2-typed-coherent-rs-resident-drain.json)
passed **25,128** checks in each of two fresh mounted builds, including
`make wave16-p2-typed-coherent-rs-resident-drain`. A genuine resident PUTM
left dirty data in the real cache. A later ordered lower-sector GETS with
no directory owner returned that data only after a matching modeled
backing WRITE paid. In a separate run the matching WRITE error preserved
the dirty SRAM row and invalidated only the new directory transient before
returning NACK. The directed mounted workload was on slice 0, not the
default route or physical HBM. Generated copies are not counted as new
production lines.

The [optional local typed coherent slices](evidence/b2-wave-16/w16-p2-typed-coherent-rs-slice.json)
passed **34,760** checks in each of two fresh mounted builds, including
`make wave16-p2-typed-coherent-rs-slice`. Directed slice 0 traffic exercised
the real directory and order table, stock cache rows and modeled banked RS
memory. In the clean run, a rightful owner completed a direct WRITE after
a cache miss. In a separate run, a matching modeled WRITE error restored
the original Modified authority. A modeled READ failure invalidated the actual newly allocated
directory way without installing data. None of these checks qualifies
default routing, snoops, dirty reacquisition, the mesh, or physical HBM.

The [optional paired-sector storage profile](evidence/b2-wave-16/w16-p2-paired-sector-guarded-rs-storage.json) passed **21,766**
checks in each of two fresh builds, including the configured
`make wave16-p2-paired-sector-guarded-rs-storage` target. It couples distinct
stock cache rows to the banked modeled RS backing. An actual upper-sector
victim paid one full-strobe modeled write before replacement. Later separate
modeled reads returned the changed upper word and unchanged lower word. A matching
modeled upper read error did not install a row, and an independent upper
request on the other slice completed while the first read was held. A
separate second-write failure kept both old dirty cache rows, without
undoing the first modeled write. This is not default or upper-sector
coherent SoC support, cache recovery, or a physical memory result.

The [paired-sector residency leaf](evidence/b2-wave-16/w16-l2-sector-residency.json) passed **5,256** checks in
each of two fresh builds, including `make wave16-l2-sector-residency`. Two
distinct 64-byte sectors can share a line tag but occupy separate rows in
the existing RTL SRAM bank. An upper-only dirty victim writes back only
the upper sector. A both-dirty replacement waits for both typed write
completions. The simulated second-write failure retains both old cache rows
and dirty bits without undoing the first modeled completion. This is
isolated verification with a modeled backing responder, not mounted
upper-sector SoC support.

The [opt-in lower-sector core guard](evidence/b2-wave-16/w16-p2-single-sector-guarded-rs.json) passed **7,520**
checks in each fresh mounted build, including
`make wave16-p2-single-sector-guarded-rs`. It refused an upper-half request
before the stock cache. A request on another line, slice and stripe returned
while the local error was held, and a later lower-half cache hit returned the
original 64 bytes without another memory read. The test observed an original stock PUTM
acknowledgment but no modeled PHY WRITE. Another **3,605** checks
exercised the isolated guard, including same-line arbitration and early reply
refusal. This does not add upper-half storage or modify the default route.

The [opt-in coherent SoC and modeled HBM](evidence/b2-wave-16/w16-p2-guarded-rs-single-die.json)
passed **30,037** checks in each of two fresh builds, including the configured
`make wave16-p2-guarded-rs-single-die` target. A real cache victim caused one
full modeled WRITE; its held write receipt was separate from the original
coherence acknowledgment. The later cache refill read the changed data back.
A peer on another slice and stripe retired while the older read was held.
The tests also checked a matched modeled READ error without a successful fill
and refusal of backing work after an unsupported format declaration. This is
a single-die simulation: it leaves the default route unchanged and does not
qualify physical memory.

The [two-slice P2 response owner](evidence/b2-wave-16/w16-hbm3e-p2-response-owner.json) passed **3,702** asserted
checks in four standalone modes. A true accepted request records which slice
owns it and whether it is a read or write. Matching read results feed only the
fill output; modeled write results use a separate held receipt. The tests
covered equal numeric IDs across independent slices, later reuse at different
addresses, held results, typed no-op and error outcomes, and early or malformed
replies that cannot spend the original debt while the healthy peer continues.

A fresh generic Yosys map found 25 ports and 9,008 generic cells including
2,316 flip-flops. Its mapped register cones were disjoint across slices:
1,158 flip-flops each with no opposite-slice input dependence. These results
qualify the optional isolated owner only, not a connection to the actual
coherent SoC or physical memory, a mapped equivalence proof, or hardware
performance.

The [audited stock upload](evidence/b2-wave-16/w16-dxa-audited-stock-upload.json) passed **338,517** checks across
four mounted model runs. In the normal and later-stock-error cases, the
same B stock offer stayed unaccepted while the original bulk B was held,
through both dedicated c7 READ payments, and during eight observations
when the typed report remained unaccepted with READY low. The first stock reservation came
after that report accepted, not merely after the original write response.

In the clean run, B and A each borrowed and released its own source,
decoded 72 bytes, and completed normal stock execution and retirement.
A separately encoded clean but wrong upper B readback gave a 64-byte
audit match prefix and no B loan. A executed and released independently;
the later exact B request was held refused. In the distinct later c6
error run, B had already passed both c7 reads. The later modeled stock
read failed, after 37 transient decoded bytes and 32 committed bytes at
each selected destination. Both failure roles drained, but neither a
normal group retirement nor a source release took place. A was not
consumed. In the cold run, the unsupported declaration handshook without
opening the path, no tested demand was accepted, and each lane refreshed
once. This is an optional modeled stock integration, not a default-path
or physical HBM result.

The [protected upload readback](evidence/b2-wave-16/w16-hbm3e-audited-fill-pair.json) passed
**113,311** native checks over five mounted model runs.
For each admitted audit, both original WRITE payments and acceptance
of the original public bulk B came first. The separate guarded client
then paid two dedicated c4 READs. With the original bind offered and the consumer ready,
a held audit result could not make a source available. In the clean run,
accepting the results allowed the original loans and checked releases;
A completed its readback while B still owed a lower physical-model WRITE.

A clean but different stored upper B word, encoded independently by the
memory fixture, and an actual modeled upper B audit READ error both left a
64-byte audit match prefix and no B loan or release. A separately injected
original upper WRITE error prevented B audit admission altogether. A still
completed its own audit and release in those failure cases. The first
unsupported format declaration handshook as a declaration, but did not
open memory. The held tested requests were refused and each modeled lane
refreshed once. Separately, **567**
isolated boundary checks passed. These are optional modeled upload and loan
results, not stock execution, default-route qualification, or physical memory evidence.

The [bounded frame reader](evidence/b2-wave-16/w16-dxa-v2-guarded-frame-pair-reader-mounted-rs.json) passed
**3,401** checks across six mounted model cases.
The normal 70-byte command accepted two distinct READs on the same
foreground client. Both modeled physical requests were outstanding
before either paid. The upper return arrived first, but the reader
waited for the earlier beat and delivered 40 lower bytes, then 30
upper bytes, with correct lane positions and zero unrequested bytes.

A matching modeled upper media error still allowed the 40-byte lower
prefix, without a success LAST. A matching modeled lower media error
delivered zero bytes and the truly outstanding upper request still
drained. The media test drove each matched model error flag, not a
claim about uncorrectable RS corruption. In the corrected case,
one perturbed bit in the returned upper codeword yielded the correct
data with a usable LAST and explicit correction status. An accepted
bad span produced no memory work. When the trusted scope fault input
was asserted late, an already-offered LAST remained stable
and was accepted unchanged, while the complete request's terminal receipt
reported TRANSPORT and the 70 bytes already delivered. The receipt,
not the previously offered LAST alone, reports overall success.
Separately, all **340** isolated unit checks passed.

The [mixed protected-stock ingress](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-mixed-buffered-snappy-tile.json) passed
**346,447** checks across four modeled cases. In each
mounted run, a true scalar masked write to the protected B upload
window returned its original local error with the same numeric ID as
the fill. It issued no downstream media write and earned no bulk
upload credit.

After both genuine original bulk WRITEs for B returned, a separate
scalar read used the other profile while the original bulk B stayed
held. The one matching modeled READ returned the expected eight bytes,
in their original lane, and the scalar R paid before the old bulk B.
B was still not prepared at that edge. It became eligible only after
its own original bulk B was accepted. In the **140,573**-check
clean case, real stock groups B and A then completed sequentially,
with four architectural load probes, checked drains and source
releases.

The **60,831**-check error case injected a matching error
into the later original c6 upper-B READ, distinct from the earlier
successful scalar audit of the same upper beat. The decoder reached
37 bytes; exactly 32 per selected consumer committed. B did not
retire normally or release, and A remained prepared but unlaunched.
The **142,348**-check corrected-first case preserved the
typed first c6 correction. A distinct second original READ returned
clean during B; B then A completed normally. The
**2,695**-check cold case accepted the wrong first declaration,
refused the tested data and stock offers, and observed one refresh
on each modeled lane.

The [bounded two-write host path](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-mixed-write-pair-top.json) passed
**25,240** checks across two modeled cases. In the
**23,508**-check mounted case, one real bulk AW and one real
scalar AW with distinct full IDs were live together. The second bulk W
stayed with the older AW for eight forced wait samples, despite genuine
scalar W readiness, and through the observed first bulk WRITE return
sample. The older bulk W paid before the scalar W.

The younger scalar masked write reached its matching modeled memory
completion and offered its original B while the earlier bulk WRITE on
another modeled lane was still owed. A scalar readback paid under that
held B and older WRITE debt. Returning the bulk WRITE made both original
Bs eligible; the held scalar B stayed selected for eight samples and was
accepted first. A new scalar AW with the same full ID as the live bulk B
was refused through that B's acceptance edge, then took on a later edge.
The modeled backing saw 11 READs and three WRITEs. Actual readbacks
verified both bulk beats and all untouched bytes of the masked scalar
beat. The **1,732**-check wrong-first declaration admitted no
demand while all four modeled lanes refreshed. Separately, the writer
unit had three invocations; its malformed private-head checks did not
contribute mounted evidence.

The [mixed-profile host ingress](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-mixed-top.json) passed **25,582**
checks across two modeled cases. In the **23,850**-check mounted
case, a younger scalar read returned while two original bulk reads held
three already accepted physical-model CAS operations. A held scalar
result stayed unchanged through eight samples with a real bulk result
eligible. A scalar request with the same full ID as the earlier bulk
request could not take until after the bulk final response was accepted.

The original scalar B remained held while a subsequent bulk AW/W was
blocked over 65 observations. The scalar readback still returned, and
the following bulk AW took only after actual B retirement. The modeled
backing observed 11 READs and three WRITEs, including physical-model
readbacks confirming untouched bytes following the masked scalar write.
Three locally rejected read beats and one locally rejected write result
did not reach the backing. The **1,732**-check cold case
accepted only the wrong first format declaration, not host work, and
observed one refresh on each modeled lane. Dispatcher unit tests,
including the two directed invalid-head boundaries, are separate.

The [protected source reuse path](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-buffered-snappy-tile.json) passed **319,648**
checks across four modeled cases. In the **126,848**-check clean
case, both original source uploads preceded the two sequential stock
jobs. The twenty original payload reads still returned. Sixteen were
served from earlier clean snapshots, so the modeled payload path issued
four physical READs instead of twenty in the previous unbuffered fixture.
The four metadata reads remained physical and unchanged. Each selected
consumer received all 72 useful bytes per job. Actual architectural loads,
member drains, group retirement and checked source releases remained in
the trace. This is a transaction count for this tested scope, not measured
throughput or a new media observation for each hit.

In the **136,660**-check corrected case, the first B lower
physical READ returned a modeled RS1 codeword with one bit flipped
in one symbol; resident backing stayed clean. The original typed corrected result
passed through without filling the buffer. The
next original lower demand incurred a distinct real READ, held for
eight modeled cycles. Only its clean return filled that line. The two
groups consumed the same useful bytes and released as in the clean case.

In the **53,619**-check upper-B error case, four of the six
logical B returns were earlier lower-line hits. One genuine clean lower
READ and one genuine matching upper READ media error paid. The decoder
reached 37 bytes, but exactly 32 bytes per selected consumer committed.
B stayed parked without successful retirement or release, and A remained
prepared without a new stock submission. The cold case passed
**2,521** checks: the wrong first declaration was accepted as
a declaration, no data or stock demand was accepted, and all four modeled
lanes refreshed. Separately, the buffer unit passed 327 interface checks;
it is not part of the mounted result.
The [selected resident-source path](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-snappy-tile.json) passed **217,659**
checks across three modeled runs. In the **155,641**-check mounted
run, one serial AXI writer prepared A and B before the existing stock pair
selected B, then A. Two increasing stock group epochs remained distinct
from the decreasing source lease epochs. Each job read ten guarded slices
from two source beats, decoded 72 bytes, and committed all 72 bytes to
each of its two selected consumers. Four real architectural loads checked
distinct words across the two jobs, not full memory readback. Each job
drained and retired before the matching checked source release. A was
submitted after B's scope cleared; its actual loan then waited behind
an older I/D/DCR exchange.

In the **59,729**-check upper-B media-error run, five lower
reads paid cleanly before the accepted typed error from the matching first
upper physical READ. The decoder reached 37 bytes, but only 32 bytes per
selected consumer actually committed. Both members reported failure and
drained. B's already acknowledged 128-byte upload remained paid. Its
stock route parked without retirement or source release. A stayed prepared
and no alternate A stock job was attempted in this failure case. The cold
run passed **2,289** checks: it accepted the wrong first declaration
as a declaration, not an open mount, accepted no data or stock demand, and
refreshed all four modeled lanes. Separately, the selector unit passed 232
checks over ten boundary cases; those are not mounted stock checks.
The [two-resident protected host upload](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-pair-top.json) passed
**16,285 checks across 557 modeled cycles**. One real serial AXI writer
kept its first accepted AW through its original B acceptance while a peer
offered a later AW with the same numeric ID. Each slot paid its own two
final guard WRITE credits, not intermediate filter events. One source
remained loaned while its peer completed and took a separate checked
release. Four genuine modeled readbacks also checked the backing data.
In this mounted case, accepted local scalar errors did not reach the media
guard, and repeated samples of a single offered overlapping span showed
it was not accepted.

The matched upper-B physical WRITE media error passed **14,172 checks
across 487 modeled cycles**. Three of four physical WRITE attempts paid
cleanly. B returned its original AXI error, kept exactly the acknowledged
lower 64-byte prefix without granting a loan, and stayed parked while
the independent accepted A loan completed its checked release. Four
modeled readbacks checked prior data, including the unchanged B upper
beat. This does not establish general rollback. The cold case passed
**1,823 checks across 64 modeled cycles**: the first wrong-format
declaration itself was accepted, no host data or lease edge was accepted,
and all four modeled lanes refreshed. This opt-in path does not claim
concurrent AW acceptance, stock execution, default integration, or
physical HBM qualification.
The [protected cross-beat raw Snappy path](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-burst-snappy-tile.json) passed
**71,136** mounted checks. Two distinct protected host writes and
the original accepted B preceded the actual stock handoff. The existing
decoder read 70 compressed bytes from two real modeled memory beats in
ten smaller slices, decoded 72 bytes, and committed 72 bytes to each
selected stock consumer. Two actual stock loads checked distinct words,
including the final word derived from the upper source beat. Both stock
owners drained; true group retirement preceded a separate checked release.

The matched upper-read media-error case passed **44,770** checks.
The first upper physical READ remained owed after five clean lower slices.
When that error paid, 37 bytes had decoded but only 32 bytes per selected
consumer had actually committed; track these as different counts. Both
original members reported the same typed memory error and drained, without
success-path stock loads, retirement, or source release. Earlier writes
remained part of the actual history; no rollback is claimed. The
rejected-first case passed **1,708** checks with no demand
acceptance and actual refresh on all four modeled lanes. This is an
opt-in modeled raw Snappy frame crossing two physical source beats,
not one native read crossing a beat or full stock-memory readback.
The [protected two-beat host upload](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-burst-top.json) passed
**6,254** mounted checks. An older same-ID AXI B did not pay a
newly armed upload. The two selected full writes earned separate real
modeled returns. An independent read and a local scalar write rejection
settled while the first selected write still owed its return. Both new
beats were read back while the selected true AXI B was held. Only after
accepting that B could the consumer take the loan. A separate checked
release allowed a strictly newer arm.

The upper zero-strobe case passed **2,366** checks: its original
OKAY B did not award a second write credit. The upper media-error case
passed **3,286** checks: the genuine failed upper write yielded
the original SLVERR B. Each retained the genuinely paid 64-byte lower
prefix without lending the allocation or rolling back the lower write.
The rejected-first format passed **915** checks with no
accepted host demand, and actual refresh on all four modeled lanes.
This checkpoint covers the opt-in protected upload and external loan,
not stock decoding, arbitrary bursts or physical memory.
The [protected raw Snappy path](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-snappy-tile.json) passed
**49,379** mounted checks. An accepted host write and its original
B preceded a genuine joint stock bind. The original two metadata writes
and two reads led to five actual clean payload reads. The same stock
decoder produced 48 bytes from 30 raw Snappy bytes; each stock role
performed its own WAIT, TXBAR, wake, checked load, and owner drain.
The accepted original result and both drains allowed real group retirement,
followed by a separate checked source release. The clean-media malformed case passed **34,431**
checks. After 28 input bytes, the final matching physical read was held
while no useful bytes, DMA commit or wake were offered; consuming all
30 produced the original DISTANCE diagnostic and two stock drains,
without permitting release. The past host write was not undone.
The rejected-first format passed **1,530** checks with no
accepted job, loan or physical data and refresh on all four modeled
lanes. This is an opt-in one-beat source and raw Snappy, not a default
route, a new decoder, framed Snappy, or physical memory qualification.
The [joint clean-read and posted-write path](evidence/b2-wave-16/w16-l2-p2-clean-read-posted-write-top.json)
passed **5,412** mounted checks. A low-window write remained
owed while a lower-sector read in the disjoint high window used the same
local ID and completed an actual frozen cache fill. A later read with a new
ID hit that cache without a second backing READ. After the real write
return, its held audit did not block a second high-window lower-sector
cache miss. The separate write-error case passed **5,684**
checks: the actual matching modeled error parked only the writer. Cold
and warm cache reads finished during the held failed audit, and another
cache miss paid after the audit while a new posted write was denied.
The rejected-first format passed **1,129** checks with no new
owner, no physical data operation, and refresh on all four modeled lanes.
The result covers the selected disjoint stripes and independent
endpoints, not writable cache aliases, legacy mixed routing, or hardware.
The [posted-write owner on guarded memory](evidence/b2-wave-16/w16-l2-p2-guarded-posted-write-owner-top.json) passed
**4,823** mounted checks. The original depth-two FIFO accepted
four writes and dequeued three into the new owner; dequeue did not mean
memory committed them. A separate read completed while the first write
owed a real return. The first write's held audit blocked the second
dequeue; only its actual acceptance allowed the real full-FIFO pop and
push. Two matching writes committed in the model. The third got its own
true write error and held failed audit, leaving the fourth record in the
old FIFO. The separate typed-producer case passed **2,392**
checks for real partial read-modify-write, a matched zero-mask no-op
without physical data work, and a local address rejection. The
rejected-first format passed **1,252** checks: the old FIFO
could fill, but the new owner accepted nothing, no data went to memory,
and all four modeled lanes refreshed. This does not qualify dirty-cache
coherence, legacy mixed routing or physical HBM.
The [clean L2 read through guarded memory](evidence/b2-wave-16/w16-l2-p2-guarded-clean-fill-top.json) passed
**5,123** mounted checks. A real frozen cache miss waited for its
original physical read return while the separate typed peer completed.
The matching result fed one genuine cache-bank fill and its acknowledgment.
The original DATA_E reply stayed held. The same address under a different
transaction ID then read the actual cached bank and returned DATA_S
without another backing read. A second genuine modeled memory read failed
and produced the original poisoned cache result without a fill.
Three unsupported addresses returned tagged local errors without touching
the cache or memory. The rejected-first format passed **1,131**
checks with no application traffic and refresh on all four lanes. The
scope is the aligned lower 64-byte sector and one read-only requester.
It does not change legacy writeback, default routing, or physical gates.
The [packed slice-facing RS adapter](evidence/b2-wave-16/w16-hbm3e-banked-guarded-rs-p2-backing-top.json) passed
**11,426** mounted checks. Two slices accepted the same local ID
independently. A peer completed while an older actual repair held the
last legal 64-byte beat below 4 GiB; the corresponding masked write
waited, then read and updated the repaired word. Exact upper and lower
readbacks confirmed the merged and unchanged bytes. Five locally invalid
records returned their original address and ID, with zero data and
error/poison and no lower operation. A zero-mask write was a genuine
logical no-op. A separate uncorrectable word and a matched modeled
transport error both returned error/poison without a rewrite.
The rejected-first format passed **1,254** checks with no
accepted records or data operations and real refresh on all four lanes.
This opt-in path shares packed record types with P2, not the legacy
fill-only response path or a physical-memory qualification.
The [protected upload to two stock tensor cores](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-tile.json) passed
**46,875** mounted checks. The original accepted host B and a real lower
WRITE were prerequisites for the loan; an older DCR flush blocked joint
acceptance until the real matching transport returned. Two genuine metadata
writes and two reads preceded the stock payload. A scalar audit and bulk peer
read completed while the first actual payload return was held. The exact
48-byte decode was checked across six bank writes for each stock consumer.
Each role executed WAIT and TXBAR, woke, and issued one checked architectural
load. The unchanged original result and both tagged drains led to retirement,
followed by a separate checked loan release. A first payload
read failure passed **24,602** checks without producing a useful
prefix or authorizing release; no rollback is implied. The rejected-first
format passed **1,530** checks without accepting a job or data while
all four modeled lanes refreshed.
The [protected host upload](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-top.json) passed **15,631**
checks while mounted and three separate cases for zero-strobe,
matched physical write error, and a rejected first format. An older
same-ID B could not pay a later arm. The actual full lower WRITE and
original accepted AXI B were separate prerequisites for the later
loan. An independent bulk read completed while the WRITE was owed,
and a real scalar audit read the filled word while B stayed held.
Five protected client writes were denied without lower work. A
real loan, matching release and later newer arm accepted in order;
an overlapping maintenance offer remained blocked. This covers
the host upload and explicit loan boundary, not stock execution.
The [scalar and bulk AXI path](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-top.json) passed **14,317**
checks while mounted and **2,095** when the first format
declaration was rejected. On the final beat below 4 GiB, a real RS
repair had to finish before the scalar four-byte masked write and the
waiting bulk read. A high-alias scalar read returned local DECERR
while the true masked write was still owed. After write payment, a
full-beat bulk read and a separate lane-7 scalar read both completed
while the old scalar B stayed held. The high-alias write and wrong-lane
strobe were rejected, and a fresh bulk media read confirmed all 64
merged bytes. Before a rejected format, early scalar W did not fill
its private slot; all four modeled lanes still refreshed.
The [two-read AXI/RS span path](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-read-pair-top.json) passed **17,993**
checks while mounted and **1,509** when the first format
declaration was rejected. A younger distinct ID returned a real R beat
while two older PHY reads remained owed. With its final response held,
a real preferred contender could not replace it. A third distinct AR
waited for capacity, and a matching ID waited through the old accepted
RLAST even with a spare reader. An independent masked write completed while the older final PHY read
still owed. All four AR, six R and the B handshake paid while the already
completed span's result stayed held. The rejected
format accepted neither AXI nor maintenance work; all four lanes refreshed.
The [combined AXI and RS patrol path](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-top.json) passed **12,971**
checks while mounted and **1,314** when the first format
declaration was rejected. An older read waited for its beat's repair.
A younger guard read and a separate masked write completed while that
repair was owed, without letting the younger AXI response pass the older
one. Later, one new read address and four ordered read responses were
accepted while the completed span result stayed held. The rejected format
accepted neither AXI nor maintenance work; all four lanes still refreshed.
The [four-lane RS span service](evidence/b2-wave-16/w16-hbm3e-banked-guarded-rs-span-service.json) passed **5,691**
checks after mounting and **1,022** with a rejected first
format. The mounted test covered the last five beats below 4 GiB
without wrapping and a capped span that dispatched only two lanes.
A lane reported an uncorrectable error, but the group waited for a
peer's genuine repair write to finish. The rejected format accepted
no span or demand operation while all four lanes refreshed.
The [optional AXI path to four guarded RS lanes](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-patrol-top.json)
passed **9,084** checks after mounting and **1,091**
with a rejected first format declaration. When mounted, an older
read waited for its beat's repair. A younger guard read completed
first, and an independent masked write completed, but the younger
read could not pass the older AXI response. A separate uncorrectable
read returned zero data and SLVERR without a rewrite. The rejected
format accepted no AXI transaction while all four lanes still refreshed.
The [owned AF4S scratch reclaim path](evidence/b2-wave-16/w16-dxa-af4s-stock-pair-b-reclaim.json) passed **82,771**
checks on recovery and a newer stock job. After one matched modeled MX
write error, the trusted owner authorized four guarded cleanup writes.
For each of the four cleaned beats, the newer job's normal read-modify-write
traffic verified the reclaimed bytes and untouched neighboring bytes before
writing to that beat. It then executed both
checked stock loads. Separate runs denied an old command, denied reclaim
after an MX read error, and kept scratch locked after the second cleanup
write failed. The previous healthy stock load also passed.
The [AF4S MX transport error comparison](evidence/b2-wave-16/w16-dxa-af4s-mx-transport-errors.json) passed
**19,229** checks when the final modeled MX write failed and
**18,978** when the read before that write failed. The second
case never issued an MX write. Both returned the same preparation error,
retained the scratch lease, and started no stock work. The existing
positive case still passed **50,936** checks. No production RTL changed.
The [open AF4S-to-stock B-load service](evidence/b2-wave-16/w16-dxa-af4s-stock-pair-b-load.json) passed **50,936**
checks in **2,008** cycles. A fixed 89-byte N8/K32 frame
produced the exact 128-byte B plane and 32-byte scale plane in modeled
HBM. The masked scale write preserved the untouched upper 32 bytes of
its physical beat. Each selected stock CTA (slots 0 and 2) received 160
checked bytes in local memory and executed one checked load after its
own wake. The original group result and native retirement preceded
scratch release. The test did not read back every local-memory byte
or execute tensor arithmetic.
The [gzip128-to-stock im2col service](evidence/b2-wave-16/w16-dxa-gzip128-stock-pair-im2col-service.json) passed **40,120**
checks on its success path and **15,158** on an independent
matched upper-write-error run. The stock pair did not start until
the exact 128-byte scratch store was acknowledged and checked.
It used real im2col source reads and committed 48 bytes to stock LMEM
in each selected CTA (slots 0 and 2). Each role executed one checked
stock LMEM load after its own wake.
Scratch was released after the original group result and native
retirement. On upper-write failure the modeled lower 64-byte
prefix remained, and no stock launch or scratch release occurred.
The [stock-role DEFLATE verification](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-deflate.json) passed **187,903 checks**.
One fixed-Huffman and one dynamic-Huffman raw block each produced
the independently checked 32 bytes. Each job committed 32 bytes to
each selected bank. In each job, both roles woke on their real
barriers and each executed one independently checked stock load. Both groups
retired under distinct identities without a second boot. This was
verification only; no production logic changed.
The [stock-role Snappy verification](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-snappy.json) passed **132,744 checks**.
The rank-five raw stream produced 48 bytes and committed exact
swizzled writes to each selected stock bank. Both roles woke on
their real barriers and each executed an independently checked
load. The second job used clean modeled memory but contained an
invalid zero-distance copy. It paid the declared input tail,
reported a real typed error, and produced no tensor writes, wakes,
or successful group retirement. No production logic changed.
The [banked AXI SECDED path](evidence/b2-wave-16/w16-hbm3e-axi-banked-secded-patrol-top.json) passed **3,049 checks**.
An older read of a scrubbing beat waited behind the true repair
return. A younger read paid its guard receipt but could not pass
the older host beat or free a third credit. An independent masked
write returned B, and peers accepted refresh, while the repair
was still owed. The last aligned beat below 4 GiB wrote and read
back on lane three. Out-of-range and in-range page crossings
returned their respective AXI errors without demand traffic.
The [banked RS patrol service](evidence/b2-wave-16/w16-hbm3e-banked-rs-patrol-service.json) passed **6,016 checks**.
All four lanes refreshed while the format was unbound, with no
patrol or foreground admission. Three lanes later ran patrols.
A paused lane accepted its own tagged RESUME while a peer's
repair write was still owed. A genuinely blocked foreground offer
deferred its target patrol, with the pressure signal confined to
that lane. The two held patrol
results kept independent credit, and a separate known
uncorrectable read returned a typed media failure without rewrite.
The [four-lane guarded RS codeword path](evidence/b2-wave-16/w16-hbm3e-banked-rs-codeword-top.json) passed **5,356 checks**.
It verified two full modeled repair writes, one corrected ordinary
read with no rewrite, and one known uncorrectable read. Four peer
requests retired, and the three peer lanes accepted refresh, while
a distinct lane-zero native request was held behind an unpaid
repair. A separate same-beat read stayed behind the real rewrite
terminal. A rejected format declaration kept data closed while
all four lane schedulers still refreshed.
The [banked SECDED span service](evidence/b2-wave-16/w16-hbm3e-banked-secded-span-service.json) passed **2,515 checks**.
Five genuine reads covered the last five beats below the aligned
4 GiB exclusive boundary without wrapping. A separate three-stripe requested span paid
only the two capped reads. A genuine uncorrectable lane did not
retire the group while another lane's correction write was owed.
A malformed span generated no demand traffic; refresh stayed
independent.
The [banked SECDED patrol service](evidence/b2-wave-16/w16-hbm3e-banked-secded-patrol-service.json) passed **2,251 checks**.
Two opted-in patrols corrected and rewrote real modeled codewords
through separate guards. One genuine uncorrectable read produced a
typed failure and no rewrite. A younger same-beat foreground read
was admitted by its lane guard but did not issue natively until the
matching repair write completed. The peer repair and clean readback
completed while that write return was still owed.
The [native queue-capacity comparison](evidence/b2-wave-16/w16-hbm3e-banked-guard-capacity.json) used the same
four-lane geometry with one native controller slot per lane and a
real held lane-zero return in both topologies. Three peers completed reads during the actual native
VALID-without-READY block in the banked topology. In the unchanged
shared topology, the peers were admitted but none issued or completed
a data read until lane zero could advance. Healthy lane refresh
continued in both, and both drained all five genuine requests.
This is a verification-only checkpoint, not a throughput benchmark.
The [banked guarded HBM wrapper](evidence/b2-wave-16/w16-hbm3e-banked-guarded.json) passed **1,909 checks**.
Three peer lanes completed actual work while lane zero's physical
read command was held, and again while its accepted read still
owed a physical return. Peer lanes accepted three refresh commands
in each modeled stall. A same-client duplicate tag remained blocked through a
nine-cycle host response hold; a separate real masked write
preserved the unselected bytes on readback.
The [128-byte gzip tensor import](evidence/b2-wave-16/w16-dxa-gzip-readahead-tensor-import-128.json) passed **51,270 checks**.
Two full guarded write acknowledgments made exactly 128 bytes
available to the existing rank-five descriptor fetcher. A descriptor
whose fifth-axis stride exceeded the paid span was rejected even
though the write window was larger. A real upper write error gave
64 bytes of qualified credit and started no fetch or CTA.
The valid transposed case read both payload halves and committed
64 real stock local-memory writes across the two selected lanes.
The default 64-byte tensor run reproduced its original output exactly.
The [128-byte guarded gzip store](evidence/b2-wave-16/w16-de-gzip-readahead-store-128.json) passed **26,343 checks**.
It held the true footer after all output bytes were staged, waited
for real full-beat write acknowledgments, and read back both beats
through a separate guard client. A bad CRC caused no writes. An
upper write error returned only 64 acknowledged bytes, not full
success. All four existing 64-byte gzip workloads reproduced their
prior output exactly.
The [guarded AXI read-ahead endpoint](evidence/b2-wave-16/w16-hbm3e-axi-guarded-read-ahead.json) passed **1,670 checks**.
It gathered two real reads through one guard and a modeled PHY. The younger
completion arrived first, but the host received the original order;
24 cycles with RVALID held and RREADY low did not free a third credit. The same
run checked real masked-write completion and readback, a matching
read error reported as zero/SLVERR, and three aligned geometry rejections (4 KiB crossing, high start,
and high end) with six zero response beats and no physical read.
The [paired RV64 instruction media-failure test](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-media.json) passed
**72,268 checks**. A matching physical failure on the
role-1 instruction read produced one held, typed fault and no stock
instruction. While runtime admission stayed closed, the independent,
already-issued role-0 EXIT read completed normally. The fixture left
a separate genuine D write and the failed instruction's stock debt
outstanding; it did not certify group retirement or reset recovery.
The [paired RV64 execution tile](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-tile.json) passed **74,990 checks**.
One HBM guard with a modeled PHY loaded two distinct stock programs
and their data at cold boot. Two stock processors then fetched **98 real
instruction reads** through their private guarded ports without a board
instruction responder. The run verified real local I/D flush receipts,
two ordinary stores, 12 stock SRAM commits and host-accepted group
retirement. The five- and six-client targets reproduced their previous
94,803- and 78,047-check results byte-for-byte.
The [guarded stock RV64 instruction endpoint](evidence/b2-wave-16/w16-dxa-rv64-guarded-instruction-mem.json) passed
3,112 checks. It returned the requested 32-bit word
and complete stock tag through the real guard/controller with a
modeled PHY. The actual stock I-side flush waited for both the
lower read and the held upper response. A genuinely corrected
read returned the right word, while a separate genuine media
failure produced no instruction or local fence completion.
This is an isolated stock-shaped I endpoint with no CPU execution.
The [shared boot and paired RV64 tile](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-boot-tile.json) passed
78,047 checks through one real HBM guard/controller with a
modeled PHY. The host provisioned the cold memory and both stock
processors then used it without resetting or reseeding the controller.
A bad physical write, clean-but-wrong readback, or a fault at acceptance
of a held success receipt could not authorize runtime. Metadata could
not overlap any of the prepared payload, even outside the current
job's subset. The existing five-client command also reproduced its
full 94,803-check result on the shared
fabric without enabling the boot client.
The [guarded HBM boot provisioner](evidence/b2-wave-16/w16-hbm3e-guarded-boot-provisioner.json) passed 12,003
checks. Through the real guard/controller and a modeled PHY, the host
wrote every word in three selected windows and the provisioner read
each one back for a clean full-beat comparison. Real media errors,
a correctable read, and a clean ECC codeword with wrong data did not
qualify boot. A held success receipt did not mount until host
acceptance, and accepting one during a current transport fault did
not mount. This is a standalone boot block, not a CPU boot test.
The [five-client guarded RV64/HBM tile](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-hbm-tile.json) passed
94,803 checks with two real stock processors and one real
guard/controller using a modeled PHY. Both processors' ordinary data
now uses the same guard as the three DXA services. A held final write
blocked exact tagged owner drains even after the cores exited and other
proofs were ready. The stock I-side flush returned while the D-side and
full DCR receipt waited for that same write. Two separate ordinary media
failures parked the group. An unrelated true DXA source failure kept
32 bytes in each stock destination and did not wake either kernel.
Instruction backing and cold media were modeled.
The [native ordinary RV64 D-memory adapter](evidence/b2-wave-16/w16-dxa-rv64-guarded-ordinary-dmem.json) passed
5,146 checks through the real HBM guard/controller and a modeled PHY.
A masked store preserved every other byte in its physical beat. An
independent read completed while the final PHY write was held; the real
stock DCR's local D-side fence stayed pending until that matching write
acknowledgment. Three modeled media failures and separate bad echoes
did not produce a new successful stock result. This fixture exercises
the stock D interface and DCR block; it does not run CPU firmware.
The [opt-in RV64 role-pair tile](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-tile.json) passed 54,293 checks
with two actual stock processors. The first processor to finish changed
across two successful groups while an actual peer instruction return
was withheld. Four stock WAIT/TXBAR sequences woke and read back local
SRAM. One modeled source failure preserved 32 bytes in each selected
stock SRAM and neither failed kernel waited, woke or read destination
SRAM. Both successful groups retired only after both lane drains
and the genuine host receipt. Ordinary backing and the guarded PHY
were modeled.
The [opt-in production stock RV64 island](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-island.json) passed 28,891 checks.
Real RV64 firmware read ordinary data before its private mailbox claim.
Successful firmware waited, woke on the actual stock TXBAR and loaded
its destination SRAM; a modeled guarded read failure did not wake it.
Two real posted firmware outputs had to retire in modeled ordinary
backing before their independently attested owner drains. Separate
stock probes observed unsupported global and legacy requests without
granting their hardware handshakes.
The [private RV64 mailbox aperture](evidence/b2-wave-16/w16-dxa-rv64-mailbox-aperture.json) passed 4,406 checks
against the real P53 mailbox and stock DCR flush producer. Equal
native tags stayed associated with their original ports. A held
private read kept the flush from advancing, and an ordinary posted
write did not release the owner until its separate completion
certificate arrived. The ordinary backing was modeled; the fixture
did not execute firmware or qualify a production core route.
The [paired private RV64 role service](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-service.json) passed 53,478 checks.
Two real private stock cores each completed first in a different group
while the other's mailbox read was held. Across two successful groups,
the cores independently waited, woke and loaded their own SRAM. One
modeled source read failure left 32 and 24 bytes in the two selected
SRAMs. Neither failed core waited, woke or loaded destination data.
Successful groups retired both members together after host acceptance;
the failed group did not admit a new lease.
The [private RV64 grouped role endpoint](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-txbar-endpoint.json) passed 23,127 checks.
One real stock RV64 core took its typed result, issued WAIT, woke on
one stock TXBAR and loaded destination SRAM while its peer result and
the original group receipt remained held. A modeled read failure left
32 committed bytes on the core's role and 24 on the peer. The failed
firmware issued no WAIT or destination-SRAM load, the scheduler did
not wake, and the owned slot stayed quarantined. The peer is a live sink, not a second stock core.
The [grouped CTA role projector](evidence/b2-wave-16/w16-dxa-guarded-cta-role-projector.json) passed 9,672 checks.
One true raw terminal is preserved while each recipient can take
its own typed result. A matched modeled source read error left
32 committed bytes in slot 0 and 24 in slot 2; actual SRAM
readbacks verified each prefix and the untouched middle slot.
The [reusable guarded RV64 TXBAR service](evidence/b2-wave-16/w16-dxa-rv64-guarded-txbar-service.json) passed
24,084 checks. It held the accepted descriptor stable while the host
changed inactive inputs, required a matching drain certificate, and
kept the successful barrier leased through the held host receipt.
A modeled read failure retained four committed bytes and stayed
quarantined after the error receipt retired.
The [private RV64 firmware and TXBAR test](evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-txbar.json) passed
23,144 checks. In the isolated core build, successful firmware waited
at the actual stock barrier, resumed on one TXBAR, and loaded the
completed local data. The failed kernel read a typed error reporting
four committed bytes, skipped WAIT and the local load, and drained
without clearing the quarantined barrier.
The [guarded stock-local transaction barrier bridge](evidence/b2-wave-16/w16-dxa-guarded-cta-txbar-bridge.json)
passed 5,111 checks. Genuine stock barrier operations accepted
EXPECT and ARRIVE before the bridge issued one stock barrier
notification. A matched modeled read failure retained its four-byte
local-memory prefix but did not release the barrier.
The [paired raw LZ4 conformance gate](evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-pair-lz4.json) passed 34,927
checks. The unchanged guarded path decoded 48 bytes into each
selected SRAM. A separate decoder failure retained 32 bytes per
recipient while the underlying memory operations all completed
cleanly. Both stock programs reported the error and skipped LMEM.
The [RS slice synthesis checkpoint](evidence/b2-wave-16/w16-hbm3e-rs-slice-synthesis.json) reproduced three
generic netlists and passed 17 bounded SAT checks. At the leaf
interface, falsely corrected full- and zero-strobe write replies
could not retire an outstanding request. A later canonical reply
returned poison, while a genuinely partial write allowed correction.
The [paired guarded RV64 CTA service](evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-pair-service.json) passed 36,324 checks.
Two independent stock programs consumed one rank-five transfer. A real
modeled shared-source read failure left 24 bytes in each selected
local memory, and both programs reported the error without loading
it. Both owners had to drain before the next group could start.
The [RS slice backing port](evidence/b2-wave-16/w16-hbm3e-rs-slice-backing-port.json) passed 6,528 checks.
Two independent slice ports share guarded RS backing and bounded patrol.
A masked write waited for an older same-beat repair while a disjoint
read progressed; a genuine media error returned a poisoned completion.
The [guarded RV64 CTA service](evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-service.json) passed 17,369 checks.
The stock program gets a typed result from the real guarded
transfer rather than a test result provider. A matched modeled
media error left one four-byte bank write and the kernel did
not read LMEM. The clean job delivered both words.
The [private RV64 CTA mailbox](evidence/b2-wave-16/w16-dxa-rv64-cta-mailbox.json) passed 11,548 checks.
Two stock launches of the same RV64 program used ordinary loads
and stores to consume typed test results. The successful program read
stock local memory; the failure case did not. An accepted
program ACK did not release the lease until the old core drained.
The [shared RS patrol service](evidence/b2-wave-16/w16-hbm3e-guarded-rs-patrol-service.json) passed 3,022 checks.
A younger same-beat read waited for the actual modeled repair
acknowledgment, while a disjoint AXI write and read both completed.
A separate failed repair took precedence over STOP and earned no credit.
The [committed-beat tensor import](evidence/b2-wave-16/w16-dxa-gzip-readahead-tensor-import.json) passed 16,657 checks.
Real metadata selects rank-five im2col and SW32 for the
acknowledged 64-byte HBM beat. The two selected CTAs each
received 48 bytes, including out-of-bounds fill. A wider
descriptor span was rejected despite a larger write grant.
The [gzip-to-CTA import path](evidence/b2-wave-16/w16-dxa-gzip-readahead-cta-import.json) passed
30,989 checks. A real guarded writeback receipt starts the fixed
CTA transfer. A true downstream read error preserves the 64-byte
HBM commit and reports actual CTA credits of 8, 0 and 8 bytes.
A later successful job delivers 64, 0 and 64 bytes.
The [guarded gzip writeback path](evidence/b2-wave-16/w16-de-gzip-readahead-store.json) passed 13,897 checks.
It credits 64 bytes only after the matching clean write acknowledgment.
A separate guarded port read back the stored codeword after host success;
the rejected CRC frame launched no write, and the actual write error
earned zero credit.
The [checked read-ahead gzip path](evidence/b2-wave-16/w16-de-gzip-readahead-record.json) passed 30,852
checks. It exposes a 64-byte record only after both real success
receipts. The fixture separates CRC, size and source failures
and exercises both receipt orders. No destination write occurs.
The [DXA read-ahead frame feed](evidence/b2-wave-16/w16-dxa-hbm-two-slot-frame-feed.json) passed 5,033 checks.
In one case, an error blocked a new request despite a free read
slot. Other cases drained already accepted younger reads. Older
clean bytes remained available and only the accepted prefix was
reported. No bytes from a
failed or discarded fragment were emitted.
The [two-slot DXA reader](evidence/b2-wave-16/w16-dxa-hbm-two-slot-read.json) passed 2,090 checks.
A younger read became ready while an older physical return was
held, but the host still received the older result first. The
same run verified cross-beat assembly, correction, media faults
and an aperture reject with no lower traffic.
The [AXI window synthesis check](evidence/b2-wave-16/w16-hbm3e-axi-window-synthesis.json) reproduced four
generic maps: default and narrow profiles of the real AXI drain
hierarchy and of the standalone two-window controller. Both runs
matched all four path-normalized design and flow fingerprints.
This adds verification, not production lines or physical results.
The [production two-port AXI aperture](evidence/b2-wave-16/w16-hbm3e-axi-window-pair-aperture.json) reproduced
the existing 3,521-check workload through one actual RTL instance.
It joins the two window drains and the grant coordinator to the
shared guard and existing modeled PHY. It is opt-in and does not
switch the stock SoC memory path.
The [two-client AXI window coordinator](evidence/b2-wave-16/w16-hbm3e-axi-window-pair-cfg.json) passed
3,521 checks. It preserves existing grants on writable overlap,
allows concurrent reads under overlapping read-only grants, and
waits for the real revocation receipt before authorizing the
queued writer. The accepted write was read back from modeled memory.
The [AXI window drain](evidence/b2-wave-16/w16-hbm3e-axi-guarded-window-drain.json) passed 2,090 checks.
It waits for the host to accept the old write response and the
last read beat before changing the native memory grant. The
fixture checked an old masked write against later modeled
readback, independent peer progress, and a write denied by the new
read-only grant.
The [guarded DXA service](evidence/b2-wave-16/w16-dxa-guarded-descriptor-service.json) passed 15,364 checks in 889 cycles.
One trusted submission stays owned across metadata publication,
the true CTA aggregate if a child accepted, and the final held
host result. The modeled HBM fixture checked both receipt orders, 14 real stock
bank writes and a genuine media failure that preserved the committed
prefix. Publication alone cannot release that lease.
The [guarded gzip record](evidence/b2-wave-16/w16-de-gzip-guarded-record-commit.json) passed 21,359 checks. It stages
one 64-byte record privately, rejects separate late CRC32 and ISIZE
failures without a destination write, and credits bytes only after
the matching clean write acknowledgment. A separate guard client
read back the committed record from modeled memory.
The [fixed-header gzip envelope](evidence/b2-wave-16/w16-de-gzip.json) passed 27,864 checks
against the unchanged raw DEFLATE decoder and pinned libz. Separate
CRC32 and decoded-size failures rejected members that had already
emitted all 64 provisional bytes. The fixture also checked empty,
stored, fixed and dynamic bodies, declared truncation, surplus data
and held results. This adds an opt-in subset, not a default route,
full gzip compatibility or verified memory publication.
The [bounded patrol proof](evidence/b2-wave-16/w16-hbm3e-guarded-scrub-patrol-formal.json) checked 23 assertions
through step 32 under two source-hold assumptions, with no fairness
or response deadline. Six separate reachable witnesses guard
against an empty proof. Removing the armed deadline veto produced
a real counterexample. This is a two-beat abstract guard proof,
not a proof that hardware always responds or physically repairs.
The [guarded scrub synthesis check](evidence/b2-wave-16/w16-hbm3e-guarded-scrub-synthesis.json) mapped the exact
foreground permit port and bounded patrol, at default and narrow
settings. All four generic maps passed the structural checks with
no latches or unresolved cells. The patrol map includes its real
permit-port child; the guard and PHY remain outside the maps.
This added verification, not production lines or device evidence.
The [bounded HBM scrub patrol](evidence/b2-wave-16/w16-hbm3e-guarded-scrub-patrol.json) passed 2,239 checks.
An accepted pause or stop did not cancel actual repair debt; an
independent AXI read completed while one repair acknowledgment
waited. A deadline revoked an unused real permit without issuing
to memory. An actual uncorrectable read stopped at its first
unconfirmed address without a rewrite. The cycle limit constrains
new work, not how long an already-issued repair may take.
The [one-use foreground HBM scrub permit](evidence/b2-wave-16/w16-hbm3e-guarded-scrub-port.json) passed 2,265
checks. Bad tickets, wrong or unaligned addresses and a spent permit
never reached the guard. An ordinary read of the repaired beat
completed after the real write acknowledgment while the scrub receipt
was still held. A second scrub remained blocked during that hold.
A separate real repair write error returned a typed media failure;
the failed beat was not probed. No background patrol was enabled.
The [guarded descriptor publisher](evidence/b2-wave-16/w16-dxa-guarded-descriptor-publish.json) passed 68,398
checks through actual guarded writes and readback. Both real write
acknowledgments were needed before fetch; an upper write error left
64 acknowledged bytes and no fetch. The unchanged fetcher rejected
an out-of-range canonical descriptor after both writes, and a held
fetch result fenced publication while older CTA work progressed.
Neither publication acceptance nor the acknowledged prefix establishes
a completed transfer, rollback, or hardware visibility.
The [guarded device-memory descriptor fetch](evidence/b2-wave-16/w16-dxa-guarded-descriptor.json) passed
64,808 checks against the unchanged CTA service and actual stock banked
LMEM, with modeled HBM. A held or failed upper metadata read could not
launch the child. An overlong stride, a reserved record byte, and a
short trusted metadata window were rejected before child acceptance.
Two real transfers committed 74 bank writes and were checked through
the stock read path. Fetch acceptance is not transfer completion.
The [per-port HBM address windows](evidence/b2-wave-16/w16-hbm3e-guarded-window.json) passed 5,160 checks.
Closed, out-of-range and read-only write requests emitted no guard
VALID. A narrowed grant did not become active until its held
configuration receipt was accepted; a configuration offer waited
through the old native request and its held result, independently
of the outer AXI B. This is not a global fence or an upstream AXI
queue drain.
The [explicit HBM guard handoff](evidence/b2-wave-16/w16-hbm3e-guard-owner-handoff.json) passed 3,672
checks. The new requester could not enter until the original owner
accepted its real result and the switch receipt was accepted, even
with a repeated local tag and address. Independent guarded traffic
continued during the wait. The reverse handoff drained a real
matched write error without a rollback claim.
The [guarded FP32 feedback path](evidence/b2-wave-16/w16-mxfp4-guarded-c-feedback.json) passed 29,611
checks. One real MXFP4 reduction stored its selected values. A
matching guarded read returned those bytes as the second pass's
C input, whose checked result differs from the zero-input case.
A failed first write or failed feedback read did not launch the
second pass. The PHY is modeled.
The [four-row MXFP4 A publisher](evidence/b2-wave-16/w16-de-mxfp4-zlib-a4-commit.json) passed 82,097
checks. Both guarded writes had to acknowledge before the actual
K128 compute path launched. A real error on the second write
retained exactly 64 acknowledged bytes and authorized no compute,
while a valid-checksum frame with bad native padding issued no
write. All 16 tested groups and the selected output matched the host
oracle. The PHY is modeled.
The [validated zlib-to-MXFP4 import](evidence/b2-wave-16/w16-de-mxfp4-zlib-a-import.json) passed 42,393
checks. The existing compute path read the two native A rows from
the actual acknowledged write, then matched all 24 arithmetic groups
and three independently checked output columns. Bad checksum,
overlapping ranges, and a matched A write error never launched the
consumer. This is an opt-in, modeled pre-silicon checkpoint.
The [aligned 64-bit AXI bridge](evidence/b2-wave-16/w16-hbm3e-axi-scalar.json) passed 1,634
checks with the real HBM guard and a modeled PHY. Its masked write
preserves neighboring bytes, and reads return data to its original
bus lane. The tests cover the last legal word, rejection of an
address above the aperture, exact malformed three-beat drain, and
real matched read/write failures. The full-width adapter is unchanged.
The [guarded zlib record writer](evidence/b2-wave-16/w16-de-zlib-guarded-record-commit.json) stages 64 bytes
before offering any destination write. Its directed suite passed 8,281
checks: a bad checksum never writes, a clean guarded write is read
back independently, and a matched media write error earns no success
credit. The PHY is modeled and the stock/default path is unchanged.
The prior [banked DXA snapshot](https://github.com/baabi-boo/AI-GPU/commit/5b3f5401630089df45ca76acbbd6dcbd63445e7a) counted 78,991 production and 43,202 verification lines.
The [scoped governance repair](evidence/governance/rtl-export-p06-fixtures.json)
keeps historical P06 inputs authenticated, retains fail-closed admission for
stale proof inputs, and audits valid C++ inline-source files without bypassing
content or license checks. It is not a current-source qualification or a hosted
governance result.
The [standalone DE checkpoint](evidence/b2-wave-16/w16-de.json) passed 221 jobs (186 successful,
35 expected rejections) for raw LZ4, Snappy and DEFLATE. Its Yosys result is a structural
check, not mapped synthesis. The [native HBM controller checkpoint](evidence/b2-wave-16/w16-native.json)
passed 16,502 checks with a modeled PHY on two channels and generic mapped Yosys synthesis.
The [AXI4 subset checkpoint](evidence/b2-wave-16/w16-axi.json) passed 17,700 checks across
standalone protocol, two address geometries and native controller composition.
The [opt-in DXA/TMA checkpoint](evidence/b2-wave-16/w16-dxa.json) passed 21,568 standalone and
105,809 native HBM/CTA integration checks with modeled PHY and CTA endpoints. It does not change
the legacy ISA path or guarantee rollback on transfer failure. The separate
[banked LMEM endpoint checkpoint](evidence/b2-wave-16/w16-dxa-cta-lmem.json) passed 75,142
checks using a modeled source and three unchanged stock LMEM instances. It verifies selected
bank write strobes and actual LSU readback. The separate
[combined HBM-to-LMEM test](evidence/b2-wave-16/w16-dxa-hbm-cta-lmem.json)
passed 64,093 checks through the actual guard/controller, bridge and stock LMEMs,
with nine modeled PHY returns, 18 true bank writes and 770 LSU readbacks.
The transfer does not establish consumer barrier release. The separate
[opt-in completion receiver](evidence/b2-wave-16/w16-dxa-completion-receiver.json)
checks committed-byte totals and emits a held, typed success or failure without
changing the default hardware or binding the stock barrier. The separate
[per-CTA dispatcher](evidence/b2-wave-16/w16-dxa-cta-completion-dispatch.json)
verifies typed sparse delivery through independent modeled mailboxes, including
backpressure and no success on transfer failure. The
[shared native beat guard](evidence/b2-wave-16/w16-guard.json) passed 8,793 standalone and
2,578 composed simulation checks, plus a bounded proof (31 steps, four reached covers,
three deliberate RTL mutations rejected). The separate
[opt-in masked AXI wrapper](evidence/b2-wave-16/w16-axi-guarded.json) passed 158 directed
checks against the actual guarded native RTL with simulated PHY. Its published default
AXI sibling is unchanged. The coherent SoC adapter, physical HBM, actual CTA/barrier
integration and Bitcomp remain outside these checkpoints. The
[standalone symbol ECC checkpoint](evidence/b2-wave-16/w16-symbol-ecc.json) passed 2,772,378
checks. The [standalone tagged codeword port](evidence/b2-wave-16/w16-codeword-port.json)
passed 25,341 checks and three generic mapped synthesis jobs across its verified static
configurations. It selects SECDED by default and symbol ECC only at explicit 512-bit
elaboration. The [opt-in single-channel model](evidence/b2-wave-16/w16-codeword-channel.json)
passed 5,528 checks and two generic synthesis jobs with the actual scheduler and codeword
port against modeled encoded storage. The separate
[two-channel array](evidence/b2-wave-16/w16-codeword-array.json) passed 1,336 checks and
two generic mapped synthesis runs for its address routing, live tag ownership and response
selection against two modeled stores. The separate
[shared-guard composition](evidence/b2-wave-16/w16-codeword-guarded.json) passed 2,531
checks for ordinary full and masked writes and reads across the two modeled lanes.
It preserves same-beat order through terminal write acknowledgment while allowing the
tested independent peer progress. The native controller and default paths remain
unchanged. These checks do not qualify a physical PHY, device mapping, or Chipkill. The
[AF4S checkpoint](evidence/b2-wave-16/w16-af4s.json) adds a project-specific weight-block
container, C++ producer and standalone RTL decoder. The separate
[AF4S plane-store checkpoint](evidence/b2-wave-16/w16-af4s-plane.json) passed 234,250
baseline checks and 337,199 checks with the producer's three frames added to the corpus.
It preserves weight and scale bytes into modeled private staging with independent commit
handshakes. The [native-source checkpoint](evidence/b2-wave-16/w16-af4s-native.json) passed
2,727 checks across 11 commands through actual guarded native RTL with a simulated PHY.
There is no real TCU/SoC attachment, physical PHY qualification, change to legacy DE, or Bitcomp.
The [host MXFP4 B layout](evidence/b2-wave-16/w16-mxfp4-b-layout.json) matches the stock host
packer word-for-word over 646 cases and a separate 128-byte fixture. The actual stock TFR
kernel, SimX, and RTL simulation are outside that CPU-only evidence. The
[AF4S B publication boundary](evidence/b2-wave-16/w16-af4s-b-publish.json) passed
12,348 checks with the actual loader and repack RTL at a five-port memory model.
Two descriptors were published after terminal plane and metadata acknowledgments
and 14 commands returned no descriptor. The published five-client guard had a
separate lint-only check in that checkpoint. The later
[test-only guarded composition](evidence/b2-wave-16/w16-af4s-b-publish-guarded.json)
passed 16,167 checks with the actual five-client guard and native controller RTL on
two modeled PHY lanes. One exact descriptor followed the matching terminal responses;
a final modeled write error produced no descriptor. This adds verification only and
does not qualify mapped synthesis, physical memory, or stock-kernel execution.

The [opt-in multi-shape AF4S checkpoint](evidence/b2-wave-16/w16-af4s-b-publish-multishape.json)
passed 65,045 checks at the modeled guard-client interface. The two fixed-shape
default regressions reproduced their previous transcripts exactly. The separate
[guarded multi-shape test](evidence/b2-wave-16/w16-af4s-b-publish-multishape-guarded.json)
now covers one positive opt-in N24/K160 job through real guard/controller RTL and
modeled PHY: 46,447 checks, 703 matched PHY returns and 2,520 exact plane bytes.

The [AF4S B tile reader](evidence/b2-wave-16/w16-af4s-b-tile-reader.json) passed
51,378 checks across the actual publisher, native guard with modeled PHY, and
real compact TCU prefetch. Only two valid tiles reached prefetch. Invalid
leases or coordinates generated no tile-read traffic; a matched read error
and valid-ECC bad padding each withheld the tile. No arithmetic or default
stock path was exercised.

The [MXFP4 operand grouper](evidence/b2-wave-16/w16-mxfp4-operand-groups.json)
verifies exact raw nibble order and twelve independent eight-term FP32 results
through the unchanged real prefetch/FEDP modules. The composition records the
exact inherited arithmetic lint baseline; no stock arithmetic source changed.

The [MXFP4 serial accumulator](evidence/b2-wave-16/w16-mxfp4-serial-accum.json) passed
1,006 simulation checks over four tiles. The actual FEDP returns feed the
next C in order; only return four releases a tagged result with sticky flags.
Causal builds separately rejected lost feedback and lost sticky invalid.
This is four rounded FP32 updates, not a fused or stock K32 path.

The [AF4S-to-MXFP4 tile path](evidence/b2-wave-16/w16-af4s-mxfp4-tile-execute.json) passed 75,188 checks
through the publisher, guard with modeled PHY, B reader, compact prefetch
and real FEDP. It checked eight actual group returns, including a corrected
finite tile; three reader errors and one poisoned reply bypassed arithmetic.
No default or physical qualification follows.

The [AF4S multi-K32 reducer](evidence/b2-wave-16/w16-af4s-mxfp4-k-tile-reduce.json) passed 100,482 checks.
It returns the running rounded FP32 value after the final K tile only. The
six directed cases cover true memory failure, range and A-source failures,
two separate A-echo errors, and clean completion under the same lease.

The [AF4S masked column reuse](evidence/b2-wave-16/w16-af4s-mxfp4-masked-tile-execute.json) passed 107,286 checks.
One accepted B tile feeds all selected columns, with actual modeled reader
counts of 9 for the full mask and 72 for eight one-hot submissions. The
results match bit for bit. No physical timing or stock execution was tested.

The [guarded A source](evidence/b2-wave-16/w16-af4s-mxfp4-k-tile-reduce-guarded-a.json) passed 117,490 checks using
real read-only guard client 6 and a modeled PHY. The existing reducer
receives the real corrected A block, and its B-correction flag stays
clear. Neither failing A block enters B or arithmetic.

The [guarded masked vector reducer](evidence/b2-wave-16/w16-af4s-mxfp4-guarded-mask-k-reduce.json) passed 150,297 checks.
It combines real modeled A reads with one shared B tile per K and
carries each selected FP32 result forward only after a complete tile.
Two distinct K2 transport faults terminate with one credited tile.

The [guarded result store](evidence/b2-wave-16/w16-af4s-mxfp4-guarded-result-store.json) passed 181,808 checks.
It verified two actual merged write attempts and a separately failed
read-before-write, under an explicit leased destination window.

The [independent AXI result readback](evidence/b2-wave-16/w16-af4s-mxfp4-guarded-result-axi-readback.json) passed 152,305 checks.
A separate client read the selected results and preserved bytes through
the modeled memory path, and returned an error for a matching read fault.

The opt-in [guarded DXA-to-CTA service](evidence/b2-wave-16/w16-dxa-guarded-cta-service.json) passed 64,732 checks
for four real RTL transfer cases with a modeled PHY. It binds one
command through banked local memory and through each CTA's independent
completion. A separate wrong-echo test proves the genuine READ remains owed.

The opt-in [AXI codeword path](evidence/b2-wave-16/w16-axi-codeword.json) verifies a one-time format declaration
and the real masked write and read path in two separately provisioned formats.
The modeled fault patterns distinguish SECDED and logical-symbol behavior;
this is not physical Chipkill or validation of stored format by inspection.

The opt-in [zlib envelope](evidence/b2-wave-16/w16-de-zlib.json) passed 123,390 checks on exact frame
validation and Adler-32. It accepts one dictionary-free member with a
32 KiB declaration and keeps decoded bytes provisional until the final result.

The opt-in [guarded zlib source](evidence/b2-wave-16/w16-de-zlib-guarded-source.json) passed 29,231 checks through
the actual RTL memory path with a modeled PHY. A genuine read error stops
new work without withdrawing a byte already offered to the consumer.

The [fixed/dynamic DEFLATE DXA test](evidence/b2-wave-16/w16-dxa-deflate-huffman.json) passed 46,398 checks
through real guards, banked memory, and typed completion RTL with a
modeled PHY. The service reported failure for a late extra byte even
though the destination writes had completed.

**[Wave 17 preparation](b2-wave-17-preparation.md):** the optional two-client event owner
passed [10,029 checks](evidence/b2-wave-17/w17-cp-event-owner.json) against actual stock
`EVENT_SIGNAL` RTL and a modeled AXI partner. The 75 real stock terminal pulses followed
modeled AXI write acknowledgments, not request selection. The separate
[two-queue dry run](evidence/b2-wave-17/w17-cp-signal-queues.json) passed 1,883 checks
from the stock doorbell register interface through both command rings, eight modeled
event acknowledgments and 16 completion acknowledgments for ordinary `EVENT_SIGNAL`.
The [CP-local aperture geometry](evidence/b2-wave-17/w17-cp-queue-aperture.json) passed
284,826 checks with an exhaustive 16-bit address sweep and an unchanged stock-register
read comparison. That geometry decoder is unbound. The optional
[high-pair model](evidence/b2-wave-17/w17-cp-signal-queues-high.json) passed 14,721 checks
over pairs 59/60, 61/62 and 0/63 using two execution paths and one 64-slot stock control
bank. Programmed selected fields and the distinct 5/4 retirement sequences were checked;
this does not activate 64 queues, widen stock MMIO, or change the default pair. The
separate [passive completion observer](evidence/b2-wave-17/w17-cp-completion-observer.json)
passed 2,656 checks using the unchanged stock writer and a modeled AXI responder.
Ten trusted terminal receipts included three errors; a receipt required both
responses. The coarse structural result is not mapped synthesis. The observer
does not change the writer, drain a queue, or prove host visibility. The default
build is unchanged and Wave 17 remains `not_started`. These checkpoints do not
verify a full CP, SoC or the wave's formal gates.

**ADR-006 Pre-Silicon Tapeout Readiness Tracks A–F (Waves 8–12) and P06 are
`complete`; `P01` remains `blocked` on `P01-A03` (vendor XRT `hw_emu`), and
`P07`–`P11` remain `not_started` (unwaived physical FPGA / commercial tapeout
gates).** See the machine-validated [pre-silicon readiness ledger](presilicon_readiness.json),
the [`aigpu-b1` architecture datasheet](../dataroom/aigpu-b1-architecture-datasheet.md),
and the [foundry RFQ handoff package](../dataroom/foundry-rfq-package.md).

- **Wave 8 — ADR-006 & `aigpu-b1` / `aigpu-b1-tile` Target Architecture (`fe022e6`, `3f85bcc`):**
  Added [`ADR-006`](decisions.md), [`presilicon_readiness.json`](presilicon_readiness.json),
  [`check_presilicon.py`](../../ci/project/check_presilicon.py) (`11/11` tests PASS),
  datacenter AI-only profiles [`profiles/aigpu-b1.json`](../../profiles/aigpu-b1.json)
  (64 RV64 cores, 64 MiB L2, 4 TB/s modeled HBM3E @ 2 GHz, graphics stripped) and
  [`profiles/aigpu-b1-tile.json`](../../profiles/aigpu-b1-tile.json) (4 cores, 256 KiB L2),
  [`b1_roofline_compare.py`](../../ci/project/b1_roofline_compare.py) (`8/8` tests PASS),
  8/8 `aigpu-b1-tile` SimX workloads PASS ([`b1_tile_simx_suite.json`](evidence/presilicon-b1-tile/b1_tile_simx_suite.json)),
  and `build64` RV64 full-AFU `xrtsim` `demo` PASS (`2,460` instrs, `6,386` cycles,
  [`rtl_ai_and_xrtsim_evidence.json`](evidence/presilicon-b1-tile/rtl_ai_and_xrtsim_evidence.json)).
- **Wave 9 — Blackwell LLM Kernels, End-to-End Llama `.safetensors` LLM & ONNX/FX Compiler (`296feeb`, `304945f`, `a041e71`):**
  11/11 native Blackwell LLM Ops v3 (`RoPE`, `SwiGLU`, `KV-cache`, `4:2 GQA`, LMEM-tiled
  `FlashAttention`) verified on SimX & `rtlsim` (`409,824` instrs exact, `0.028%` parity,
  `0/3,312` mismatches); 2-layer Llama `.safetensors` decoder LLM (21 binary tensors, 170
  native GPU launches, prefill + 4-step KV-cache decode, `0` intermediate host copies)
  verified token-for-token on SimX & `rtlsim` (`820,178` instrs exact, `0.32%` parity,
  `max_abs_err=4.66e-7`); additive [`python/aigpu_sdk/`](../../python/aigpu_sdk/) ONNX/PyTorch
  FX compiler (`18/18` SDK tests PASS, preserving frozen P05 `python/vortex_ai/` `29/29` PASS).
- **Wave 10 — Fab-Handoff ASIC RTL Collateral (`0775c9a`):** Latch-free swappable SRAM
  wrappers (`VX_sram_1rw/1r1w/2rw`) + [`sram_macro_manifest.json`](../../hw/asic/sram/sram_macro_manifest.json)
  (`100.34 MiB` / `8,256` arrays for `aigpu-b1`; `0.516 MiB` / `131` arrays for `aigpu-b1-tile`),
  multi-clock [`aigpu_b1.sdc`](../../hw/asic/constraints/aigpu_b1.sdc), IEEE-1801 UPF 2.1
  [`aigpu_b1.upf`](../../hw/asic/power/aigpu_b1.upf), IEEE-1149.1 JTAG/MBIST
  [`VX_asic_dft_top.sv`](../../hw/asic/dft/VX_asic_dft_top.sv), and CDC-clean dual-clock
  AXI4 SoC shell [`VX_asic_soc_top.sv`](../../hw/asic/soc/VX_asic_soc_top.sv) (independent
  Neon RTL review findings resolved and re-verified).
- **Wave 11 — OpenROAD PDN-Routed 0-DRC GDSII Physical Proof & Silicon-Grade DV/Formal (`db78dc8`, `1e844b6`):**
  Yosys 0.69 + OpenSTA 3.1.0 synthesis matrix (`VX_tcu_fedp_tfr` `1,071.83 MHz` ASAP7) and
  4 real OpenROAD ORFS PDN-routed 0-DRC KLayout-verified GDSII layouts
  ([`phys_results.json`](../../hw/asic/phys/phys_results.json), `foundry_signoff: false`:
  `VX_asic_soc_top` + `fakeram7_256x32` `16,866` PDN segs / `1,966.66 MHz` `clk_core` /
  `1,061.01 MHz` `clk_axi` / `12.66 MB` GDS; `VX_tcu_tfr_mul_f16` `2,958` PDN segs /
  `1,079.53 MHz`; `VX_asic_dft_top` ASAP7 & Nangate45); plus 70 active SVA monitors,
  4/4 Yosys+Z3 formal proofs (`dft_tap_k_induction` bound directly to `dut.tap_state_q` via
  `read_slang` with 4/4 DUT mutation negative controls), and Verilator dual-clock stress
  coverage (`96.9%` line / `89.8%` branch / `83.5%` toggle, `0` SVA failures;
  [`dv_results.json`](../../hw/dv/dv_results.json)).
- **Wave 12 — Investor & Foundry RFQ Data Room (`6d18295`):** Consolidated
  [`aigpu-b1-architecture-datasheet.md`](../dataroom/aigpu-b1-architecture-datasheet.md),
  [`foundry-rfq-package.md`](../dataroom/foundry-rfq-package.md), parametric PPA model
  [`aigpu_ppa_model.py`](../../ci/project/aigpu_ppa_model.py) (`7/7` tests PASS; N4P est.
  `244.40 mm²` / `296.2 W`, `28.49%` of reticle), and automated clean-IP RTL exporter
  [`export_clean_rtl_handoff.py`](../../ci/project/export_clean_rtl_handoff.py) (`6/6` tests
  PASS; `443` clean Apache-2.0/BSD files, `101,282` RTL lines, `0` proprietary violations).

**Prior P06 closure (`d46934a`) and Waves 2–7A summary (preserved below):**
The [fused optimization packet](evidence/p06-fused-optimization/README.md) records
[`P06-A02`](evidence/p06-fused-optimization/acceptance-optimization.json) and
[`P06-A03`](evidence/p06-fused-optimization/acceptance-resources.json) at
`rtl_verified` scope alongside the untouched
[`P06-A01`](evidence/p06-serial-workspace/p06-a01-retained-baseline.json)
cold-context SimX baseline (`84b6ca0`).

- **Wave 2 — SimX `TraceOwner` RAII (`8a38d88`):** Core-scoped `TraceOwner` RAII
  ownership for `instr_trace_t` verified on `simx` timed, `simx_completion_test`,
  `SIMX_MT=2` (`instrs=2460`, `cycles=6448` vs `rtlsim` `2460`/`6404`),
  `SIMX_FUNCTIONAL`, `demo`, `sgemm_tcu`, and independent Neon R2 review.
- **Wave 4A — TCU MX scale-shift DSP fix (`1cf68ff`):** Precomputed `localparam`
  shifts in `mx_scale_at` in [`VX_tcu_core.sv`](../../hw/rtl/tcu/VX_tcu_core.sv)
  eliminated the `+16` DSP regression (`283 -> 267` DSP `+0%`, `258,820` LUT
  `-1%`, `max_lv 25 +0%`, `p_fmax 253.4 MHz +0%` PASS on `logic_gate -b tensor`;
  `logic_gate -b core -b tcu` PASS; Verilator 5.050 `--lint-only` `0`
  errors/warnings; independent Neon R2 RTL review).
- **Wave 3 — Fused native Tiny-MLP (`786f0ee`, `P06-A02`):** Single-launch
  4-warp parallel CTA `ai_mlp_fused` with on-core LMEM activation bridge and
  zero host round-trip on `build64_p02tfr` (`--xlen=64 --profile=p02-tfr`) vs.
  `P06-A01` baseline (`3` launches, `18,189` cycles, `2,688 B` logical H2D+D2H):
  `1` launch (`3.0x` fewer), `1,344 B` (`1,088 B` H2D + `256 B` D2H, `2.0x` less
  traffic); **BF16 `seeded_dense`** `10,078` `rtlsim` cycles (`3,256` instrs) /
  `9,913`–`10,130` `simx` cycles (`~1.80x` speedup, `0` mismatches; 5-case
  `rtlsim` total `16,040` instrs, `49,278` cycles, `320/320` exact FP32 logits);
  **FP16 `seeded_dense`** `12,573` `rtlsim` cycles (`3,946` instrs) / `12,628`
  `simx` cycles (`3,946` instrs, `0`-instr delta, `0.44%` cycle parity, `1.44x`
  speedup; 5-case total `320/320` exact logits, `640/640` exact FP32 hidden,
  `320/320` exact bridge words); independent Neon R2 review completed (4 F2 + 2 F1
  findings resolved and re-verified).
- **Wave 4B — Resource & timing budgets (`1cf68ff`, `P06-A03`):** Open-source
  Beacon + Yosys synthesis estimates (explicitly NOT physical Vivado FPGA
  timing): local RV64 Beacon (`virtexuplusHBM` U55C) `p02-tfr` 1-core
  `VX_core_top` (`132,962` LUT `10.2%`, `89,432` FF `3.4%`, `3,904` LUTRAM,
  `20.0` BRAM `1.0%`, `0` URAM, `33` DSP `0.37%`, `24` max levels) and scaled
  2-core `VX_tensor_top` + 256 KiB L2 + WGMMA + DXA (`367,926` LUT `28.2%`,
  `197,220` FF `7.6%`, `15,818` LUTRAM, `132.5` BRAM `6.6%`, `0` URAM, `11` DSP
  `0.12%`, `25` max levels); gated XLEN=32 Beacon `logic_gate` PASS (`tensor`
  `267` DSP / `258,820` LUT / `253.4 MHz`, `core` `97` DSP / `143,793` LUT /
  `285.6 MHz`, `tcu` `769` DSP / `119,629` LUT / `277.7 MHz`); ASAP7 Yosys
  baselines referenced separately as academic pre-layout estimates.
- **Wave 5A — Additive v2 native AI operators (`cc459f8`):** 10/10 native v2
  opcodes (`relu_fp32`, `gelu_fp32`, `cast_*`, `softmax_fp32`, `rmsnorm_fp32`,
  `layernorm_fp32`, `attention_fp32`) passed on SimX (`40,030` instrs, `159,046`
  cycles) and `rtlsim` (`40,030` instrs exact, `158,597` cycles, `0.28%` parity,
  `0` mismatches).
- **Waves 6–7A — P07–P11 preparatory tooling (`3b8ca48`):** Machine-checked
  harnesses, [U55C readiness dossier](p07-u55c-readiness.md),
  [threat model/SBOM](p08-threat-model-and-release.md),
  [simulated P09 prototypes](p09-research-prototypes.md),
  [ASIC feasibility dossier](p10-asic-feasibility-dossier.md), and
  [bring-up template](p11-silicon-bringup-plan.md) (`71/71` unit tests passing,
  independent Neon R1 review).
- **Preserved external blockers (no waivers):**
  - Wave 1 `p06_qualified_warm` local execution remains externally blocked on
    owner-retained private control archive `d3a16e1e...` (preserved without waiver).
  - `P01-A03` vendor XRT `hw_emu` remains `blocked`.
  - `P07`–`P11` remain `not_started`, awaiting physical Alveo U55C/V80 FPGA
    hardware (`P07`/`P08`/`P09`) and human go/no-go approval and funding (`P10`/`P11`).

**Historical P06-A01 acceptance and prior continuations (preserved below):**

**P06-A01 is [accepted at simulated scope](evidence/p06-baseline/acceptance.json);
P06 and P06-T01 remain `in_progress`.** Independent original-artifact review
qualifies the eight-workload baseline at `84b6ca0ca75fba248ba330642bbf8764db3d459c`,
[run 44901052221, attempt 1](https://github.com/baabi-boo/AI-GPU/actions/runs/44901052221):
48 processes and 72 launches, including 40 measured processes and 60 measured
launches. The [qualification audit](p06-qualification-audit.md),
[packet](evidence/p06-baseline/README.md) and
[analysis contract](../designs/native_baseline_analysis_v1.md) record the accepted
scope and new validation. P06-A02/A03 remain open.

**Archive stream ownership is repaired and resident fault coverage is extended.**
The [current audit](p06-archive-ownership-audit.md) and
[evidence packet](evidence/p06-archive-ownership/README.md) record the private
packer's input/output descriptor leaks, governance-reader cleanup failures,
independent original-failure controls and host regressions. Resident-workspace
tests now exercise all three post-create address-query failures for FP16/BF16,
including successful reuse before explicit close of the failed operation.
The native trace-ownership investigation remains a separately scoped follow-up;
no frozen runtime or measurement source changed.

The qualified warm experiment and its private-input, governance and capacity
prerequisites remain unchanged. P06-A02/A03 and P01 vendor integration stay open.

**Earlier host preparation and CI completion continuation (historical).**

**Host preparation and CI completion reliability are repaired.** The
[current audit](p06-host-reliability-audit.md) and
[evidence packet](evidence/p06-host-reliability/README.md) describe recursive
checkout before dependency-cache restoration, a strict aggregate CI completion
gate, and explicit descriptor ownership in both Python bundle readers and the
encrypted-evidence reader, plus protected directory ownership during governance
archive traversal. Local
negative controls reproduce the original failures; focused host checks cover
the repairs. The starting `30b2e8c` revision's 15 workflows and 43 main-CI jobs
all completed successfully. Each changed published revision still requires its
own CI and strict-governance original before native admission.

The native qualified warm experiment remains unstarted. Its 69 measurement
sources, 21 dependency descriptors, proofs, goldens and fixed 24-process,
792-launch, 25,344-word population are unchanged. Private control delivery and
the intended public age recipient were not supplied; the temporary development
checkout does not meet the 15 GiB native disk reserve. Continue with the
[qualified warm handoff](p06-qualified-warm-handoff.md) on an admitted runner,
then retain and independently replay the original before performance evaluation.
P06-A02/A03 and P01 vendor integration remain open.

**Earlier checkpoint-publication continuation (historical).**

**Checkpoint publication recovery is implemented; the qualified warm experiment
remains unstarted.** The [current audit](p06-checkpoint-publication-audit.md),
[publication contract](../designs/checkpoint_publication_v1.md) and
[evidence packet](evidence/p06-checkpoint-publication/README.md) record cleanup
of only the writer's own failed temporary, preservation of committed reports
and first failures, and write/search-only directory compatibility. Existing
failure finalization can now publish after recoverable mid-write errors without
repeating child work. The Python launcher also forwards PID-directed `SIGTERM`
to its direct child and waits for its actual exit, preserving environment checks,
exit-status mapping and the previous signal handler. Historical P02/P05 source
references retain their exact old bytes; no old execution is rebound to new code.

The final combined invocation passed **258 unique tests and 752 subtests**,
including all **32 new methods**, with zero failures, errors or skips. All 122
recorded local source files remained byte-identical during that run; process-state
observations were unchanged. Canonical discovery finds **5,547 unique IDs**:
32 additions, no removals, and preserved relative order of all 5,515 base IDs.
These are source-scoped development checks; discovery does not execute tests.

The exact base `858090410a992756808256ace90d36b9b3b88dd3` has a successful strict
[governance run 45762183368](https://github.com/baabi-boo/AI-GPU/actions/runs/45762183368)
and independent original replay: **5,515 tests, 38,655 successful subtests and
55,200 events**, with zero failures, errors or skips. The original SHA-256 is
`21c1c6bda5e8513d99642dd12d5db8c52d4b2bcae8726119b12236e7708fc74e`.
This qualifies that base only. Each later selected revision needs its own
complete strict invocation and independent original replay before native work.

Preserve the **69 measurement sources, 21 dependency descriptors**, proofs,
goldens, resource thresholds and frozen **24-process, 792-launch, 25,344-word**
population. The private control archive and public age recipient were not
supplied to this continuation, and its temporary checkout does not meet the
unchanged **15 GiB free-disk and 4 GiB available-memory** native admission gates.
The next action remains one admitted complete warm attempt, encrypted complete
or explicitly partial retention, independent native replay and the frozen
performance decision. P06/P06-T01 remain `in_progress`; P06-A02/A03 remain open
and P01 vendor integration remains blocked. Repeated interruption, unavailable
ownership identity and persistent filesystem failure remain closeout limits.

**Earlier closeout-reliability continuation (historical).** The following
paragraphs retain that continuation's original source and evidence scope.

**Closeout reliability fixes are implemented; the qualified warm experiment
remains unstarted.** The [current audit](p06-closeout-reliability-audit.md) and
[evidence packet](evidence/p06-closeout-reliability/README.md) record protected
first checkpoints in the runner, input acquisition, preparation and builder;
scoped CLI `SIGTERM` handling; hosted nonstart and final-observation accounting;
and encryption descriptor cleanup and published-output verification.

The audited base `43c93ce892f1f3f6c0555597da342709ec9f7e49` passed all 15
workflows. Its strict governance original records **5,471 tests, 38,592 successful
subtests and 55,005 events in 2,461.899321 seconds**, with independent replay
completed at that base. Final focused integration passed **228 tests**, including
all 44 new methods, with stable source identities and zero failures, errors or
skips. Discovery collects **5,515 unique IDs**. Discovery is not execution, and
focused checks do not qualify the changed revision. Its own strict governance
and independent original replay remain required before native admission.

First-write recovery requires a successful final write. The existing exclusive
`report.json.tmp` or its stage-specific counterpart can remain after a mid-write
fault and prevent final report publication. No report retry or ownership weakening is introduced; repeated
interruptions and uncatchable kills are outside the durable-closeout claim.

The next actual development experiment remains the unchanged **24-process,
792-launch, 25,344-word** qualified warm attempt. Preserve all **69 measurement
sources, 21 dependency descriptors**, proofs, goldens and performance predicates.
Require the selected revision's own strict qualification and independent replay,
exact private control delivery, the public age recipient and actual runner
admission at **15 GiB free disk and 4 GiB available memory**. Those operational
inputs were not supplied to this session; live provider secrets were not
inspected. Preserve the dependency/four-process prerequisites, encrypted
complete or explicitly partial retention and independent complete native replay
before the frozen performance decision. P06/P06-T01 remain `in_progress`,
P06-A02/A03 remain open and P01 vendor integration remains blocked.

**Earlier launch-readiness continuation (historical).** The following
paragraphs preserve that continuation's source and evidence scope.

**Production launch-readiness fixes are implemented; the frozen qualified warm
experiment remains unstarted.** The [launch-readiness audit](p06-launch-readiness-audit.md)
and [evidence packet](evidence/p06-launch-readiness/README.md) record confirmed
nonstart accounting for failed prelaunch checkpoints, failure classification
for unresolved launches, cooperative failure retention on dependency and
managed-family CLI `SIGTERM` (including qualified warm), and first-interruption
handling during managed finalization. Interrupted final-count aggregation permits one pure recomputation
without repeating native work. Hosted execution repeats the unchanged capacity
gate immediately before its native supervisor, after input acquisition and
provisioning.

These source-scoped checks establish implementation progress, not native or
performance acceptance. The **69 frozen measurement files, 21 dependency
descriptors, proofs and population of 24 processes, 792 launches and 25,344
checked FP32 words** remain unchanged. Local development checks did not execute
the frozen qualified-warm population; focused checks do not qualify the final
changed revision.

The next actual development experiment remains one complete qualified warm
attempt. Require the selected published revision's own full strict governance
and independent original replay, the exact historical control archive through
private delivery, the public age recipient, and a runner admitted by the
unchanged **15 GiB free-disk and 4 GiB available-memory** gates. This session
was not supplied those operational inputs; live provider secrets were not
inspected, and observed local free disk is below the reserve. Preserve the
separate dependency/four-process prerequisites, encrypted complete or explicitly
partial retention, independent complete native replay and frozen performance
decision. P06/P06-T01 remain `in_progress`, P06-A02/A03 remain open and P01
vendor integration remains blocked.

**Earlier governance-original admission continuation (historical).** The
following paragraphs preserve that continuation's source and evidence scope.

**Independent governance-original admission is implemented; the frozen
qualified warm experiment remains unstarted.** The
[current audit](p06-governance-replay-audit.md),
[reader contract](../designs/governance_artifact_replay_v1.md) and
[evidence packet](evidence/p06-governance-replay/README.md) describe the bounded
reader, trusted-source collection, exact provider artifact binding, and mandatory
hosted preflight integration. Source-scoped checks establish tooling behavior;
the native population remains **24 processes, 792 launches and 25,344 checked
FP32 words**.

The unchanged original from source `f3123513bb5bc5fa1c409bf0e7366d2f47c2d85b`,
[run 45625012254, attempt 1](https://github.com/baabi-boo/AI-GPU/actions/runs/45625012254),
passes the new complete reader against a separate exact checkout: **5,167
canonical tests, 37,544 successful subtests and 53,045 events in 3,763.184129
seconds**. The archive SHA-256 is
`a7df58f9462692e9994a8a9f2a15a8c2cd4f59301272c0d446b01353620059a0`.
The [original](evidence/p06-governance-replay/base-original.json) and
[replay receipt](evidence/p06-governance-replay/base-replay.json) preserve that
historical source scope. Each later selected revision requires its own complete
strict invocation and independently reconciled original before native dispatch.

The next operational action remains verification or configuration of exact
private control delivery and the explicit public age recipient, followed by one
admitted hosted attempt. This session did not inspect live provider secrets.
Its local capacity observation reported an incomplete cgroup mapping; it does
not establish native admission. Keep the **15 GiB disk and 4 GiB available-memory**
checks, the separate dependency/four-process prerequisites, encrypted complete
or partial retention, independent native replay and frozen performance decision.
P06-A02/A03 and P01 vendor integration remain open. The new governance reader
does not grant hardware or performance acceptance.

**Earlier execution and retention continuation (historical).** The following
paragraphs retain that continuation's original source and evidence scope.

**The execution and retention correction is implemented; the frozen qualified
warm experiment remains unstarted: 24 processes, 792 launches and 25,344 checked
FP32 words.** The [current audit](p06-execution-retention-audit.md) and
[evidence packet](evidence/p06-execution-retention/README.md) record corrections
to prelaunch failure accounting, finished native dispositions, interruption
handling, directory identity, descriptor ownership and control cleanup. Focused
checks and independent reviews establish source-scoped tooling behavior.

The audited base `622662ad9cece6da4e3375be7e977dbe04cde862` passed strict governance:
[run 45583904526](https://github.com/baabi-boo/AI-GPU/actions/runs/45583904526),
[job 139100502944](https://github.com/baabi-boo/AI-GPU/actions/runs/45583904526/job/139100502944).
Independent reconciliation verifies **5,114 canonical tests, 37,449 successful
subtests and 52,791 ordered events in 3,122.11397 seconds**, with zero failures,
errors or skips. The original SHA-256 is
`928e3d87bf32d2ea2d9b48581457f9bdd3086113b3129e0c562072da8d232156`.
This qualifies that exact base only. The published changed revision requires
its own complete strict result; verify that exact Actions run and retained
original receipts before native dispatch.

Verify or configure private control delivery and the public age recipient.
Live provider secret configuration was not inspected, private control delivery
and the public recipient were not supplied to this session, and no local
native admission is established. Keep the **15 GiB free-disk and 4 GiB
available-memory gates** unchanged. After one admitted attempt, retain complete
or explicitly partial originals and confirm encrypted delivery. Check private
decryption success, validate and restore the plaintext archive, then independently
replay a complete native original from a separate trusted reader checkout before
the frozen performance decision. P06-A02/A03 remain open and P01 remains blocked;
proofs, goldens and resource thresholds are unchanged.

**Earlier retention and replay continuation (historical).** The following
paragraphs preserve that continuation's source and evidence scope.

**The retention and replay continuation is implemented; the fresh 24-process
qualified warm experiment remains unstarted.** The
[continuation audit](p06-retention-review-audit.md),
[retention review contract](../designs/qualified_warm_retention_review_v1.md) and
[tooling evidence packet](evidence/p06-retention-review/README.md) record the
direct-CLI `__main__` source-binding correction, the required command inventory
for started dependency/native children, and the strict inert plaintext reader
and private restore command, including the cleanup correction. Focused checks
and reviews retain their own source identities in that packet; they establish
tooling behavior only.

The audited base `25543e1cf96530264746c0e2d130018dd0dba465` has a complete strict
governance pass:
[run 45475313555](https://github.com/baabi-boo/AI-GPU/actions/runs/45475313555),
[job 138733849431](https://github.com/baabi-boo/AI-GPU/actions/runs/45475313555/job/138733849431),
records **5,036 tests in 2,136.484 seconds**, `OK`, and
`Strict governance PASSED`. This qualifies that exact base only. Qualification
of the published changed revision requires its own complete strict invocation
and retained original receipts. Inspect its exact Actions run before dispatch;
the packet's focused results do not establish that qualification.

Verify or configure delivery of the exact private control original and the
public age recipient; this continuation did not inspect live provider secret
configuration. Before dispatch, require the published changed revision's own
full strict result and the runner's unchanged native admission. After one
complete attempt, preserve its original and confirm encrypted delivery. Validate
and restore the decrypted retention with the checked commands. Independently
replay a usable complete native original from a separate trusted reader checkout
before the frozen performance decision. The [operator guide](p06-hosted-warm-guide.md)
keeps ciphertext checks, decryption, plaintext validation and native-record
replay distinct. Restoration does not establish native completeness, producer
authentication or performance acceptance; failed or partial attempts keep their
scope. The frozen proof, goldens and phase records remain unchanged.

**Earlier strict governance evidence remains preserved.** At exact source `e8e73347ba598c9cd0ceed353148163721b7603d`,
[run 45422819749](https://github.com/baabi-boo/AI-GPU/actions/runs/45422819749),
[job 138546650668](https://github.com/baabi-boo/AI-GPU/actions/runs/45422819749/job/138546650668),
records **4,812 successful canonical tests, 36,821 successful subtests and
51,257 events in 3,211.672274 seconds**, with zero failures, errors or skips.
Ordered accounting is complete; source, interpreter and environment stability
all pass. The separate [general CI run 45422819767](https://github.com/baabi-boo/AI-GPU/actions/runs/45422819767)
also passed **43 of 43 jobs**. These results qualify their exact base revision
at their recorded tooling scope.

The preceding continuation added [manual hosted automation](p06-hosted-warm-guide.md)
for unchanged input acquisition, three-stage supervision, byte-preserving
packaging and encrypted delivery. The
[automation contract](../designs/qualified_warm_automation_v1.md) and
[hosted continuation audit](p06-hosted-warm-audit.md) separate those operations
from native execution, independent replay and performance evaluation. The
helpers and workflow are implemented with source-scoped focused validation;
the [tooling evidence packet](evidence/p06-hosted-warm-automation/README.md)
records reviewed identities and publication. Read the published revision's own
full strict Actions result before dispatch; the base pass does not qualify
changed code. The manual workflow requires a successful governance run for its
exact selected `master` revision before acquisition or native work.

The exact historical control original has been recovered unchanged:
**47,632,218 bytes**, SHA-256
`d3a16e1e6e92a68414f5fdcce564b963dde2e9e801601191d52ceeb974faea6f`.
It contains Micron verification sources with proprietary/confidential notices
under the retained Ramulator tree and is **not cleared for public
redistribution**. Fresh full dependency packets can contain the same sources.
Verify or configure owner-managed private storage for that original,
the signed Azure/S3 URL secret `P06_CONTROL_ARCHIVE_URL`, and the public
`P06_EVIDENCE_AGE_RECIPIENT` value while retaining the matching private key
outside Actions. Only encrypted retention and its minimal public summary may
be uploaded to this public repository's Actions artifacts.

The first strict [hosted run 45405383871](https://github.com/baabi-boo/AI-GPU/actions/runs/45405383871)
remains a historical failure at `457ddaa06b07e439b6f5ef2d15c09ef24131f6fe`:
4,744 tests, 50 failures, 11 errors and zero skips, with incomplete accounting
and rejected finalization. Its unchanged original and the intervening focused
corrections remain in the [governance audit](governance-readiness-audit.md) and
[evidence packet](evidence/governance-readiness/README.md).

The [14:57 UTC readiness screen](evidence/governance-readiness/validation/readiness-restored-smoke.json)
on 2026-11-24 remains a historical blocked observation: 224 observed, 26 blocked,
three not checked and one unknown across 254 rows. It predates recovery of the
control original. Its 2,877,046,784 free bytes did not meet the unchanged
16,106,127,360-byte reserve. Re-observe the selected runner: it must actually
have **15 GiB free disk and 4 GiB available memory** before the existing
production checks. The readiness screen and additional visible-cgroup
observations remain advisory; incomplete hierarchy visibility remains `unknown`
and never authorizes native execution.

The explicit 24-process qualified warm route was implemented and independently
reviewed at `c0b44ce64665fe11895f869eea8c38c9b820d6f7`, tree
`13450812d279d55f36a172fcf38653ff567f6c86`. Its
[route contract](../designs/qualified_warm_workspace_v1.md),
[historical development audit](p06-qualified-warm-audit.md),
[historical evidence index](evidence/p06-qualified-warm/README.md) and
[current handoff](p06-qualified-warm-handoff.md) separate implementation,
execution and acceptance. The retained clean-checkout and resource reviews
apply to that earlier checkout, not to the later automation.

The historical [completed-run reconciliation](evidence/p06-qualified-warm/validation/coverage/final-reconciliation.json)
covers 4,527 canonical IDs at the earlier implementation: 4,491 hosted passing
IDs plus 59 supplemental passing IDs, with 23 overlaps. It remains a union of
two completed environments. It is neither the current test population nor proof
of a single full zero-skip invocation. Earlier failures, skips and unfinished
runs remain preserved at their own scope.

The old four-process proof rejects the changed current caller; preserving its
no-flag grammar does not make that proof admit current execution. Replay of
unchanged historical archives remains supported. The new route uses its own
explicitly selected, independently reviewed projection; no earlier archive is
promoted into a fresh warm result.

**Complete counter qualification already passes for the preceding fresh
four-process preflight.** The
[new contract](../designs/complete_counter_qualification_v1.md),
[audit](p06-counter-qualification-audit.md) and
[evidence packet](evidence/p06-counter-qualification/README.md) bind all
33 selectors, 40 cumulative components and ten lifetime premises to the fresh
original at `17e0284496bab10c7632a48e4f91efb6fb4fec0b`. Its
[execution summary](evidence/p06-counter-qualification/native/attempt-01-execution-summary.json)
records **four processes, 132 launches and 4,224 exact checked FP32 words**, with
zero mismatches. The [complete public replay](evidence/p06-counter-qualification/native/attempt-01-replay-summary.json)
derives `counter_qualification_passed=true` only for
`recorded-four-process-preflight-only`. All seven historical qualification,
readiness, warm and acceptance fields remain false. No 24-process warm result
or P06-A02/A03 acceptance is established. Resume from the
[qualified warm handoff](p06-qualified-warm-handoff.md).

**The preceding complete local attempt 04 establishes its separate fresh
dependency compilation-to-loader provenance prerequisite.** The
[execution summary](evidence/p06-dependency-provenance/local-execution/validation/local-attempt-04-execution-summary.json)
records all five stages passing at
`0f9aaa36d46364c297254164f5dab0d4f0e88349` in 894.591061 seconds. The original
joins **413 dependency tool operations and 819 child observations** to the fresh
products, both managed format builds and their loaded libraries. The managed
FP16/BF16 × allocation-policy matrix passed **four processes, 132 launches and
4,224 checked FP32 words**, with zero mismatches.

The separate positive-pending probe observed both scalar contexts, and its
always-zero control failed for the exact required assertion. The separate
alternate-library process passed **33 launches and 1,056 checked words** while
correctly rejecting the original provenance expectation. Those controls are
outside the four-process managed population. The
[complete public local replay](evidence/p06-dependency-provenance/local-execution/validation/local-attempt-04-replay-summary.json)
passed from clean reader `ba2d649d4150e046c2ba610de02725d9d062b1be` in
18.657440 seconds, with the original ZIP unchanged, no prohibited execution/network
events, `native_execution="not_run"` and `retained_code_executed=false`.
Independent [dependency/source projection](evidence/p06-dependency-provenance/local-execution/agents/w09_a06.md),
[native matrix](evidence/p06-dependency-provenance/local-execution/agents/w10_a01.md)
and [both-control](evidence/p06-dependency-provenance/local-execution/agents/w10_a03.md)
reviews establish their distinct original-evidence scopes.

The [local packet](evidence/p06-dependency-provenance/local-execution/README.md),
[versioned local contract](../designs/local_dependency_execution_v1.md) and
[runbook](evidence/p06-dependency-provenance/local-execution/runbook.md) retain the
exact external pins and limitations. The successful original ZIP has **5,597
members**, **47,632,218 bytes** and SHA-256
`d3a16e1e6e92a68414f5fdcce564b963dde2e9e801601191d52ceeb974faea6f`.
This is explicitly local SimX provenance, not an authenticated hosted run,
complete counter qualification or warm/phase acceptance. All seven historical
qualification, readiness, warm and acceptance fields remain false.

[Local attempt 03](evidence/p06-dependency-provenance/local-execution/attempt-03.md)
at `7251f078972c1d524de06d069e91b014b55896f5` passed the full dependency receipt
and native subpacket: **413 tool operations, 819 child observations, four managed
processes, 132 launches and 4,224 checked FP32 words**. Independent FP16/BF16
reviews and full inert dependency/native semantics passed. Its enclosing
attempt remains **failed** because the generic report parser rejected the
completed native report; neither separate control ran. Attempts
[01](evidence/p06-dependency-provenance/local-execution/attempt-01.md) and
[02](evidence/p06-dependency-provenance/local-execution/attempt-02.md) preserve
the earlier missing shared C++ runtime and retained-inventory ordering failures.
No failed original is relabelled as successful.

Keep execution and review sources separate. Attempt 04 executed frozen
`0f9aaa36`; `8d735eba0016cdc64592d9c40a98e6b52574e64b` later repairs hosted cache
relocation and synthetic replay guards. Reader checkpoint `ba2d649d` accounts
for the two actual `ramulator.stats.log` side outputs that the initial complete
replay rejected. The reviewed correction requires the exact bounded files and
bound destructor behavior, treats their bytes as opaque diagnostics, and retains
strict complete-inventory checks. It changes neither the original nor its native
execution. The initial replay failure and failed local attempts remain preserved;
these corrections do not establish a successful hosted retry.

| Verification scope | Exact source scope | Observed result |
| --- | --- | --- |
| Full governance discovery | `ac2f2ae761c3644103278f7a41cc6ae7db734a86` | **4,256 passed**, no failures, errors or skips |
| Ten affected modules after retained-inventory/control corrections | `7251f078972c1d524de06d069e91b014b55896f5` | **136 passed** |
| Parser and control-producer regressions | Corrected file bytes committed as `0f9aaa36` | **118 passed** |
| Hosted preparation/workflow correction | Corrected file bytes committed as `8d735eba` | **40 passed** |
| Synthetic bridge/path guards in the actual GitHub checkout and temporary-path layout | Corrected test bytes committed as `8d735eba` | **7 passed**; the uncorrected three bridges failed there |
| Complete control inventory/opaque diagnostic correction | Corrected reader/test bytes committed as `ba2d649d` | **22 distinct tests passed**: 14 existing and eight new; independent reruns overlap this population |

The [independent test-evidence audit](evidence/p06-dependency-provenance/local-execution/validation/w07_a05-test-evidence-review.json),
[parser review](evidence/p06-dependency-provenance/local-execution/agents/w08_a04.md),
[hosted preparation review](evidence/p06-dependency-provenance/local-execution/agents/w09_a01.md),
[independent hosted/test review](evidence/p06-dependency-provenance/local-execution/agents/w09_a02.md)
and [control-reader correction review](evidence/p06-dependency-provenance/local-execution/agents/w10_a03.md)
retain the source identities and limits. These overlapping runs are not added
into a unique-test total; the full 4,256-test run does not establish a full-suite
pass at any later correction checkpoint. They are tooling evidence, not GPU
qualification.

The [later provider observation](evidence/p06-dependency-provenance/local-execution/validation/provider-observation-current.json)
supersedes the earlier pending snapshot. Hosted fresh run
[45162083701](https://github.com/baabi-boo/AI-GPU/actions/runs/45162083701) at
`19333193` failed during preparation, before dependency/native/control execution.
The restored cache was still inside the checkout when strict source inventory
ran; the concrete defect is reproduced, while overflow as the exact historical
cause remains a high-confidence inference because raw status output was not
retained. Governance run
[45165109737](https://github.com/baabi-boo/AI-GPU/actions/runs/45165109737) at
`849469e1` executed 4,141 tests and failed two synthetic path-guard tests. The
corrected tests preserve producer-path, extraction and execution denial while
allowing exact trusted reader files and the caller-selected ZIP. No successful
hosted retry is established by these local corrections.

The [native lifetime witness](evidence/p06-native-lifetime/README.md) and its
[separate versioned contract](../designs/managed_counter_lifetime_v1.md) are
implemented at `b4127b19a004b5aebb8d52eab9ceda0da3ff4561`.
[Run 45130300651, attempt 1](https://github.com/baabi-boo/AI-GPU/actions/runs/45130300651)
passed the unchanged FP16/BF16 × allocation-policy matrix: **four processes,
132 launches and 4,224 exact FP32 result words, with zero mismatches**.
The [independent aggregate review](evidence/p06-native-lifetime/reviews/w08_a01.md)
reconciles every run/reset pair, required flush, terminal state and actual
destruction. The [separate accessor probe](evidence/p06-native-lifetime/reviews/w07_a05.md)
observed positive pending balances in both gp contexts and rejected its
always-zero control for the exact missing-observation assertion; its operations
are outside the four-process population. This historical original supplies the
lifetime prerequisite for the [dependency provenance handoff](p06-dependency-provenance-handoff.md).
Full governance [45130300117](https://github.com/baabi-boo/AI-GPU/actions/runs/45130300117)
passes **3,813 tests in 2,498.078 seconds** at `b4127b19`; the
[original log](evidence/p06-native-lifetime/ci/b4127b19-full-governance-original.log)
is retained. Generic CI [45130300144](https://github.com/baabi-boo/AI-GPU/actions/runs/45130300144)
was in progress at that historical documentation checkpoint. All qualification and
phase-acceptance flags remain false.

The preceding continuation implements the [complete inert managed-preflight
reader](../designs/managed_counter_preflight_replay_v1.md). It rechecks the
successful original at `57248e73dfce4ae2d21d2cbdb82c3953eef2e3db`,
[run 45085300171](https://github.com/baabi-boo/AI-GPU/actions/runs/45085300171):
four FP16/BF16 × policy processes, **132 launches and 4,224 exact output words**.
The [evidence packet](evidence/p06-managed-preflight-replay/README.md) separates
that historical native execution from replay. The later lifetime original
supplies the bounded pending-read and per-run/reset observations planned by the
[historical handoff](p06-managed-preflight-handoff.md). At that checkpoint, fresh
dependency provenance and complete qualification remained open; the later local
continuation above records its separately observed scope.

The [clean governance packet](evidence/p06-managed-preflight-replay/local-governance/5d2b2df/files.json)
records **3,725 tests passed in 2,528.577 seconds**, with all four commands
exiting 0 and a clean checkout before and after, at local `5d2b2df` (complete
tree equivalent to published `150f9d551`). The later standalone exporter repair
and eight added tests are covered by the separately retained
[203-test dedicated workflow](evidence/p06-managed-preflight-replay/local-replay/f88cccff/files.json)
at local `f88cccff` (tree equivalent to `9c9a8ec6`), completed in 351.775 seconds.
The [completion summary](evidence/p06-managed-preflight-replay/completion-summary.md)
and independent reviews preserve those distinct execution scopes; no full suite
at the later revision or hosted CI pass is inferred.

The [serial workspace prerequisite](../designs/serial_matmul_workspace_v1.md)
is implemented, and the [reviewed original correctness packet](evidence/p06-warm-workspace/README.md)
binds eight processes, 32 launches, 1,024 exact output words and 60 reconciled
tensor-buffer lifetimes to `13dc0d1fdb6d5322104e381aa342dc139c7bb80c`,
[run 44925627664](https://github.com/baabi-boo/AI-GPU/actions/runs/44925627664).
That historical artifact review establishes its declared correctness scope;
it is not a new execution or performance acceptance.

The [current transport audit](p06-mpm-transport-audit.md) repairs the RV64 host
counter high-half defect in SimX and RTL. The
[reviewed native packet](evidence/p06-mpm-transport/reviews/native-review.md)
verifies all eight candidate cells and both numeric parent failures at `18c8880`;
its immutable governance suite passes 2,910 tests. Eight Beacon and eight generic
Yosys measurements are complete. The
[alternative review](evidence/p06-mpm-transport/reviews/alternative-review.md)
closes the specific comparison finding and retains the direct `18c8880` decoder;
raw RV64 area failures remain failures. The
[handoff](p06-mpm-transport-handoff.md) retains that repair's separate integration
and publication history.

The [completion audit](p06-simulator-completion-audit.md) identified a prerequisite:
execution faults must reach public waits before a future counter guard can be
trusted. The [implementation](../designs/simulator_completion_v1.md) now consumes
asynchronous results, preserves the first busy edge, keeps processor failures
terminal and clears abandoned channel accounting at complete platform disposal.
It also preserves the inherited recoverable CP-copy allocation-error path.
At repaired checkpoint `4781ca9`, **83 focused host tests**, the eight compiled-parent
failure controls and the fresh dedicated native completion controls pass.
Independent original-artifact review binds native execution to the exact repaired
tree. Both repaired-checkpoint Project Governance runs passed **2,993 tests each**,
including the 83 focused completion tests, with independent original-log review.
The earlier `db5ebb3` native and 2,988-test receipts remain historical. The
[evidence packet](evidence/p06-simulator-completion/README.md) records each result's
source and scope, including the later documentation/evidence source projection.

The [checked-counter prerequisite](../designs/simx_checked_counters_v1.md) is now
implemented in published checkpoint `9fd7eac203c77fa54c7af80fa0220ae09553cd55`.
It guards the selected SimX storage and formed aggregates, raising typed errors
through the existing terminal processor-failure path. Ordinary builds retain
the exact `uint64_t` alias. The [development audit](p06-checked-counters-audit.md)
separates the actual **3,062-test hosted governance pass** from the independently
reviewed five-cell native pass, both at `9fd7eac20`. The native run is
`45017731063`, attempt 1; the [governance receipt](evidence/p06-checked-counters/hosted/governance-index.json)
records run `45017731138`, attempt 1.

The subsequent [diagnostic continuation](p06-counter-diagnostics-audit.md) closes
the declared native source and public-runtime gaps. Its latest independently
audited original at `4268d2d5d811063bb886cde7bd0e27e61a79c9b4`, run
`45034575685`, passes **13 native process cases**: seven model cases plus six
public-runner cases. All **33
available selectors and 40 backing components** are exercised; twelve
unavailable L2/L3 rows remain unqueried. The
[evidence packet](evidence/p06-counter-diagnostics/README.md) keeps original
native execution, host governance and inert replay validation distinct, including
the earlier corrected `e5f1524` native pass and its 3,158-test host receipt.
The new [completed hosted original](evidence/p06-counter-diagnostics/host/checkpoint-4268d2d/receipt.json)
executed 3,312 tests and failed two isolation-guard tests. The test-only repair
is independently reviewed and published at `142b2d6`. Its subsequent
[clean local full suite](evidence/p06-counter-diagnostics/host/local-clean-142b2d6/receipt.json)
passes **3,318 tests in 1,918.414 seconds on CPython 3.12.14**, with independent
source/log review. Hosted and native retries were queued at the
[retained receipt's checkpoint](evidence/p06-counter-diagnostics/host/checkpoint-142b2d6/pending-receipt-20261122T165509Z.json),
which contains no executed result for either retry. This is local governance
verification; the latest audited native diagnostic scope stays at `4268d2d5`.

**Earlier automation action (historical):** the following paragraph records the
preceding continuation's next action. Use the current retention/replay action
at the top of this document.

**Next bounded action:** configure private control delivery and the public age
recipient, verify the exact published automation revision's full strict Actions
result under the [checked environment](governance-runbook.md), and dispatch one
complete [manual hosted attempt](p06-hosted-warm-guide.md) on a runner that passes
unchanged capacity and native admission. The verified `e8e73347` pass remains
base-revision evidence. Review and publication records are in the
[tooling evidence packet](evidence/p06-hosted-warm-automation/README.md).
Follow the [hosted audit](p06-hosted-warm-audit.md) and
[qualified warm handoff](p06-qualified-warm-handoff.md).

After those prerequisites and the unchanged production admission checks are
satisfied, execute one complete fresh 24-process qualified warm attempt, preserve
its original, replay it independently and evaluate the frozen predicates. Retain
all **792 launches and 25,344 exact output words**, including excluded primes and
warm-ups; a complete valid result may reject the performance hypothesis. Pending
reads remain a transient balance outside the 40 cumulative components.

Historical diagnostics, controls and preflight originals retain their own
identities and populations. Warm v1 remains unconditionally blocked by
`P06-WARM-RV64-MPM-HIGH-HALF`, with `qualified=false` and
`absolute_no_wrap_bound="not_established"`. All seven qualification, readiness,
warm and acceptance fields in the current provenance/lifetime records remain
false. P06-A02/A03 and P01-A03 vendor `hw_emu` remain open.

**P04 is complete for the fixed tiny-model contract.**
[P04-A01](evidence/p04-fixture/acceptance.json) retains its accepted source scope;
[P04-A02](evidence/p04-executor/acceptance-numerics.json) and
[P04-A03](evidence/p04-executor/acceptance-dispatch.json) accept native execution
and placement at bounded processor RTL scope. The synthetic, bias-free batch-16
`16 → 8 → 4` ReLU MLP uses ten frozen FP16/BF16 cases, independent integer
references and the unchanged [manifest](../../ci/project/p04_model_manifest.json).

Fresh qualification at `c9d139cc9f84839b6a56b6228dd304460cbfe45c` passed all four
SimX/native processor RTL × FP16/BF16 variants: **20 case/backend pairs,
40 model runs, 120 native launches and 600 event/profile pairs**. Independent
numerical, dispatch and provenance reviews reconcile actual intermediate/output
bits, live bridge inputs, source/build identities, cleanup and transfer accounting.
The complete host suite passed **1,816 tests in 366.568 seconds** at the same
revision. The [executor packet](evidence/p04-executor/README.md) retains the
original archives, failed attempts, exact auditors and successful relocated replay.

**P05-T01 and P05 are complete at their declared scope.** The
[retained P05-A01 copying-binding result](evidence/governance-readiness/a01-retained-binding.json)
is preserved. Independently reviewed
[P05-A02 execution](evidence/p05-torch-replay/acceptance-torch.json) and
[P05-A03 compatibility](evidence/p05-torch-replay/acceptance-compatibility.json)
accept the installed PyTorch 2.15.0+cpu / CPython 3.12.14 / Linux x86_64 /
RV64 SimX pair at `c6fb039e706e812b6b3f4d2a5db1828076fe50df`.
Six declared format/signature combinations and the fixed model account for
32 framework calls, 72 framework-route native launches and 216 distinct recorded
launches across the three routes. Both original archives, exact source joins,
failure/ownership evidence and inert replay received independent review.
The [audit](p05-torch-replay-audit.md), [evidence index](evidence/p05-torch-replay/README.md),
[matrix](p05-torch-compatibility.md) and [handoff](p05-torch-replay-handoff.md)
retain the decision and its limits. No training, general framework device
backend, CUDA binary compatibility or physical GPU performance follows.

**P03 is complete with independently reviewed A01–A03 evidence.** The
[historical operator contract](evidence/p03-operators/acceptance.json) remains
accepted at source scope. The [numerical acceptance](evidence/p03-managed-matmul/acceptance-numerics.json)
and [lifecycle acceptance](evidence/p03-managed-matmul/acceptance-lifecycle.json)
complete P03-T02 for six ordinary FP16/BF16-to-FP32 matmul signatures. They bind
actual SimX/native processor RTL dispatch and actual RV32/RV64 SimX lifecycle
results to clean source `319ad63532cee17ae88fa75757a5ac87ed5c6a77`.
The [P03 handoff](p03-operators-handoff.md) supplies the accepted operator inputs
and ownership rules for the selected P04 network.

**P02 remains complete.** Its reviewed [contract](evidence/p02-numerics/acceptance.json),
[ordinary WMMA](evidence/p02-wmma/acceptance.json) and
[WGMMA](evidence/p02-wgmma/processor/acceptance.json) evidence retain their
original numerical, metadata/backpressure and declared parity scopes.

P02 entered development through the user-directed staged-entry decision.
P01-A01 and P01-A02 are accepted, while P01 itself remains blocked on vendor
`hw_emu` (P01-A03). This blocks completion of P01 and acceptance of P07,
**not** the P02–P06 software/RTL development chain.
At the accepted historical revision, all six frozen numerical executions pass
from a clean GPU source checkout. The fresh generated FP16 SimX build and
supplemental full-AFU integer `xrtsim` smoke also pass. Independent reviews accept
the clean-build and native numerical packets. Qualified vendor tools/platform
are still missing for P01-A03. P00, P02, P03, P04 and P05 are complete,
P06 is `in_progress`, and P07–P11 remain `not_started`.
[roadmap.json](roadmap.json) remains authoritative for phase state and evidence;
the linked reports define the exact accepted scope.

## Where the project stands

| Area | Current state | Meaning |
|---|---|---|
| P00 — project foundation | `complete` | Its three source-level acceptance gates and verified default-branch delivery remain preserved |
| P01 — reproducible baseline | `blocked` | A01 clean-build and A02 six-case numerical reports accepted; A03 vendor integration is still required before P07 |
| P02 — tensor numerical contract | `complete` | A01 source contract, A02 ordinary WMMA and A03 bounded WGMMA evidence accepted after required review; T01/T02 complete |
| P03 — native AI operator library | `complete` | T01/T02 complete; A01 manifest/ABI, A02 actual native arithmetic/dispatch and A03 simulated lifetime/error/resource evidence accepted |
| P04 — tiny-model inference | `complete` | A01 fixed fixture preserved; A02/A03 accept the full four-variant composed-model matrix at native processor RTL scope |
| P05 — Python/framework bridge | `complete` | A01 preserves the copying binding; A02/A03 accept the two-format installed PyTorch 2.15.0+cpu fixed-model route on RV64 SimX at c6fb039e after independent original-artifact, source, dispatch, failure and compatibility review |
| P06 — Memory and performance scaling | `in_progress` | A01 and the separate four-process qualification are preserved; the 24-process, 792-launch, 25,344-word experiment remains unstarted. The [execution and retention audit](p06-execution-retention-audit.md) records strict governance at base `622662ad` only; the changed candidate still needs its final published revision's full pass. Verify private inputs, the public age recipient and unchanged native admission; confirm encrypted retention, decrypt, validate and restore, then independently replay a complete original before evaluating performance. A02/A03 remain open. |
| P07–P11 | `not_started` | Later hardware, reliability, research and silicon gates have not been earned |
| Full vendor XRT `hw_emu` | `blocked` | Required vendor tools, identified platform and matching integration artifacts are unavailable |
| Physical FPGA / custom silicon | Not qualified | No physical board or fabricated silicon measurements are established |

Execution and integration owner for this continuation: the primary coding agent
(`/root`). Independent agent reviews supply scoped engineering evidence; they
are not invented human approvals or waivers.

## Latest continuation — execution and retention correction

The [execution and retention audit](p06-execution-retention-audit.md) and
[evidence packet](evidence/p06-execution-retention/README.md) cover prelaunch and
finished-child accounting, scoped interruption handling and private retention
cleanup. The corrections preserve failed and partial attempts at their actual
scope. The reconciled strict pass at `622662ad` qualifies the audited base only;
the published changed revision requires its own complete strict result. Verify
that exact Actions run and its original receipts before dispatch. No fresh native
warm experiment or complete-original replay is established by this continuation.

Verify or configure exact private control delivery and the public age recipient,
then satisfy the unchanged resource and native admission checks. Preserve the
admitted attempt's complete or partial original through encrypted delivery.
After successful private decryption, validate and restore the plaintext archive,
independently replay a complete original from separate trusted reader code, and
apply the frozen performance predicates. Live provider secrets were not
inspected; private control delivery and the public recipient were not supplied,
and no local native admission is established. P06-A02/A03 and the P01 vendor blocker
remain unchanged.

## Previous continuation — checked retention and independent replay

The [retention audit](p06-retention-review-audit.md),
[contract](../designs/qualified_warm_retention_review_v1.md) and
[evidence packet](evidence/p06-retention-review/README.md) describe the repaired
direct replay entry point and started-child command guard, plus complete
plaintext inspection, exclusive private restoration and corrected cleanup.
The audited `25543e1` strict result is base-only evidence. Require the published
changed revision's own complete strict invocation and retained original
receipts. No fresh native experiment or replay of a fresh qualified-warm
original has run in this continuation.

Verify or configure the exact private control delivery and public age recipient,
then require exact-revision strict governance and actual native admission before
the complete frozen attempt. Checked restoration preserves retained bytes;
separate complete inert replay from trusted reader code must establish their
native consistency before the frozen performance decision. Neither operation
executes retained code or changes P06-A02/A03. The configuration statements in
the previous continuation below retain their historical scope; live provider
secret configuration was not inspected for this continuation.

## Previous continuation — private hosted qualified warm automation

The [hosted audit](p06-hosted-warm-audit.md),
[operator guide](p06-hosted-warm-guide.md) and
[automation contract](../designs/qualified_warm_automation_v1.md) describe the
manual `master` route and its private evidence boundary. The exact base
`e8e73347` strict run passes all 4,812 canonical tests with complete accounting
and final stability. The helpers and workflow are implemented with focused
validation and independent reviews recorded in the
[tooling evidence packet](evidence/p06-hosted-warm-automation/README.md).
Verify the published automation revision's own full strict Actions result;
focused fixtures are tooling evidence only.
No new native warm, replay or performance result is established.

The recovered control original retains its frozen raw identity and restricted
vendor content. Owner-supplied private storage, the signed-URL secret and an
age recipient are still missing. The route must stop before acquisition when
that configuration is absent; the workflow then creates no attempt packet.
When closeout is possible, attempt private packaging and encryption. Only
successful upload of the validated ciphertext and minimal sanitized summary
establishes durable hosted delivery. The
[failure matrix](p06-hosted-warm-guide.md#failure-and-delivery-matrix) separates
setup failure, unresolved writers, packaging/encryption failure and cancellation.

## Previous continuation — strict governance repair and advisory readiness

The [governance audit](governance-readiness-audit.md) and
[evidence packet](evidence/governance-readiness/README.md) retain the first strict
hosted failure, focused repairs and recovered readiness source. The failed
original remains 1,261,073 bytes with SHA-256
`06c1184f7d2bd4806108cb1584fe155cfe005fca6c8d8a056f374129646e8c2d`.
The later verified strict pass is source-bound to `e8e73347`; it preserves the
first run's failed accounting and rejected finalization as historical evidence.
An execution-service reset lost unretained pre-reset observations; those were
not reconstructed. The retained 14:57 screen also remains historical.

## Previous continuation — qualified warm route, execution unstarted

The [publication receipt](evidence/p06-qualified-warm/validation/implementation-publication.json)
and [clean-checkout review](evidence/p06-qualified-warm/validation/w06_a01-checkout-review.json)
identify the earlier published implementation and its source/submodule/proof
matches. The [capacity review](evidence/p06-qualified-warm/validation/w06_a06-resource-recovery.json)
records why native execution did not start there. The
[focused receipt](evidence/p06-qualified-warm/validation/qualified-warm-focused.json),
[compatibility review](evidence/p06-qualified-warm/validation/w08_a02-compatibility-review.json),
[interruption record](evidence/p06-qualified-warm/validation/governance/initial-canonical/coordinator-interruption.json)
and [25-case environment validation](evidence/p06-qualified-warm/validation/w08_a04-environment-validation.json)
retain their separate historical scopes. The
[completed-run ID union](evidence/p06-qualified-warm/validation/coverage/final-reconciliation.json)
covers all 4,527 IDs at that implementation across hosted and supplemental
environments. It does not establish one complete invocation without skips or
qualify later source. No 24-process numerical, lifetime or performance result
exists.

## Previous continuation — complete counter qualification preflight

The [implemented contract](../designs/complete_counter_qualification_v1.md)
adds a separately selected source proof, prerequisite replay, prelaunch admission,
fresh runner and inert reader. The exact qualification digest enters both build
and process bindings before launch. The
[original execution](evidence/p06-counter-qualification/native/attempt-01-execution-summary.json)
at `17e02844` completed preparation, fresh dependency compilation and all four
FP16/BF16 × allocation-policy processes. It joins 413 dependency tool operations
and 819 child observations to the actual managed builds and loaded products.
The complete original ZIP has 5,045 members, 41,577,668 bytes and SHA-256
`9a0f1088f7a6d70a2ec17c705a61bdbbb2ea59cb815a3327aec817d0120d05a0`.

Independent [numerical](evidence/p06-counter-qualification/agents/w07_a01.md),
[lifetime](evidence/p06-counter-qualification/agents/w07_a02.md),
[build/load](evidence/p06-counter-qualification/agents/w07_a03.md) and
[guarded complete-replay](evidence/p06-counter-qualification/agents/w07_a05.md)
reviews preserve their distinct scopes. Replay checks retained evidence; it
reports `native_execution="not_run"`, `retained_code_executed=false` and
`origin_authenticated=false`. The new outer qualification applies only to the
four recorded processes. The seven inner historical claims remain false.

Reader checkpoint `220399748ecab84d48ba5a5f123457c44a0c8699` has the same tree as
reviewed local `0093cf60`, as recorded in the
[publication receipt](evidence/p06-counter-qualification/validation/corrected-checkpoint-publication.json).
It explicitly inventories all 94 trusted inputs before and after replay. The
[corrected-reader validation](evidence/p06-counter-qualification/agents/w08_a03.md)
passes 23 focused tests and complete replay of the unchanged original; only
`trusted_reader_sources` differs from the original reader result. A separately
reviewed [CMake test-fixture correction](evidence/p06-counter-qualification/agents/w08_a04.md)
preserves the original environment-selection failure and records all 24 affected
tests passing without skips. These focused checks do not imply a complete-suite
result; the [audit](p06-counter-qualification-audit.md) records full governance
separately. None of these reader or fixture corrections reexecutes native work.

The [historical handoff](p06-counter-qualification-handoff.md) records the route
design obligations now implemented; the [current handoff](p06-qualified-warm-handoff.md)
records the remaining execution. Keep the existing 24-process workload, statistical
predicates, cold baseline, resource bounds and phase gates unchanged.

## Previous continuation — explicit local dependency/native execution

The [local contract](../designs/local_dependency_execution_v1.md) and
[runbook](evidence/p06-dependency-provenance/local-execution/runbook.md) supply
truthful local preparation/execution/replay identities and five separate
interpreters. Preparation verifies the immutable selected toolchain archives,
five dependency trees and selected native/host tools. Live admission rechecks
those identities and exact staged products at the existing boundaries.
The parser correction uses an explicit 500,000-token budget for the pinned
dependency-managed report while retaining the generic 250,000-token default,
16 MiB report cap, depth/number/duplicate checks and semantic admission.

The actual failed local originals remain complete, externally pinned archives.
Attempt 01 correctly rejected static C++ fallback from an incomplete host
installation. A new complete host root repaired the missing matching shared
runtime without changing the old root. Attempt 02 exposed the producer's
componentwise path sort; the correction emits the strict reader's lexical POSIX
inventory order. Attempt 03 supplies independently reviewed passing dependency
and native subpackets but preserves the wrapper's parser failure and unrun
controls. Attempt 04 subsequently completed all five stages; its complete public
local replay and independent dependency/native/control reviews now pass as
recorded above. The original and its evidence population remain unchanged.

This continuation does not change RTL, the SimX datapath, numerical fixtures,
goldens, source/toolchain pins, resource budgets or acceptance predicates. The
later hosted preparation fix relocates only the validated untracked cache before
the unchanged strict source inventory. The path-guard repair is test-only.
The final reader correction accounts for the exact opaque runtime diagnostics
emitted by the already bound destructor; it interprets no numerical/performance
value and preserves full inventory equality. Keep every execution, replay and
regression result attached to its actual source.

## Previous continuation — fresh dependency provenance implementation

The [development audit](evidence/p06-dependency-provenance/development-audit.md)
selected the missing connection between immutable dependency inputs, actual
build operations and the products linked or loaded by the lifetime population.
The [published foundation](evidence/p06-dependency-provenance/validation/foundation-publication.json)
at `5527cb062e10dfff3266022d138dd7cdf63f5e5c` implements the separately versioned
[provenance contract](../designs/dependency_provenance_v1.md), full source locks,
build recorder/receipt validation, exact product staging, complete application
admission and the separate substitution control. The source-derived plan has
406 compilations and 413 selected tool operations, which the formal original
must reconcile with actual products, both managed builds and loaded libraries.

Complete inert native and combined-control readers were published at
`8b71ee07392c1ed86f654b2d683d9a8d2d1f50ea`. They reconstruct dependency/build/native
joins and verify the separate
pending-read, always-zero and alternate-library controls with caller-supplied
identities. Review corrections cover complete project input populations,
trusted current-helper inventories and preservation of original execution
failures. The [replay guide](evidence/p06-dependency-provenance/replay-guide.md)
defines exact intake pins and distinguishes retained-data review from execution.

The [preceding production checkpoint](evidence/p06-dependency-provenance/validation/member-selection-publication.json)
is `19333193192ba5a2d3667c0111235ec9e21a5898`, tree
`baeeb7bc7078e9301c68e94b1207032329be343d`. Actual host builds exposed repeated
GCC prerequisite names, an 18,084,083-byte linker map incorrectly checked against a
16 MiB JSON/log category, and an unused spdlog archive incorrectly required to
contribute a member. The reviewed corrections preserve bounded raw depfiles,
use the existing 64 MiB file cap for maps and require both archive inputs while
validating only actually selected members. The original failed attempts remain
retained. Source pins, recipes, warning policy, resource constants and acceptance
gates were not relaxed.

The [full governance receipt and independent verification](evidence/p06-dependency-provenance/validation/candidate-full-governance-verification.json)
record 4,118 passing tests in 2,683.750 seconds, without skips, at actual local
`ba4deccd25b8f2cd08581af6785348e5ee0781bd`, tree
`80146459e865581508315a18ffd1e11dd1a0773c`, identical to published `8b71ee07`.
That run predates the three later corrections. Their
[125-test focused run](evidence/p06-dependency-provenance/validation/w10_a06-spdlog-tests-01.json)
passes in 6.283 seconds. The
[final-code review](evidence/p06-dependency-provenance/agents/w09_a01-final-code.md)
matches all 380 Python files to `19333193`: 372 unchanged, five modified and
three added relative to the full-suite profile, with every changed module
covered by focused validation. These overlapping populations are not added
into a unique-test total.

At the [retained provider observation](evidence/p06-dependency-provenance/validation/provider-observation-19333193.json)
for `19333193`, fresh workflow
[45162083701](https://github.com/baabi-boo/AI-GPU/actions/runs/45162083701)
was pending with no jobs. Governance run `45162084006` had queued job
`137649753222`, no steps and runner ID zero. No cause or native result is
established by that historical snapshot. A complete formal original, its
externally pinned archive replay and independent review remained required at
that checkpoint; later local observations are recorded above. The
[separate host diagnostic](evidence/p06-dependency-provenance/host-diagnostic/README.md)
retains actual attempts with their own frozen inputs and host-build scope.
[Attempt `05`](evidence/p06-dependency-provenance/host-diagnostic/execution-05-summary.json)
finished successfully at 2026-11-23 11:15:38 UTC against `19333193`: all 413
selected records passed, comprising 406 compilations, three archives, two
indexes and two shared links, and complete diagnostic graph validation passed.
The [independent host-original review](evidence/p06-dependency-provenance/host-diagnostic/review-05.json)
also passes, including all 819 actual child observations and unchanged original
bytes.
Its 12 stability checks, 144 generated inputs and 3,682 retained files remain
separately identified; the original failed attempts `03` and `04` are preserved.
Formal preparation, cache restoration, measurement staging and native execution
did not run. The diagnostic cannot establish the formal producer/managed-loader
join; `fresh_dependency_build_passed` and
`dependency_source_to_loaded_binary_verified` remain false.

All seven fields remain false: `qualified`, `ready_for_warm`, `warm_execution`,
`full_warm_coverage`, `acceptance_claimed`, `phase_acceptance`, and
`performance_acceptance`. P06/P06-T01 remain `in_progress`; complete all-40
qualification, the no-wrap premise, warm execution and A02/A03 remain separate.

## Previous continuation — native counter lifetime observations

The [native packet](evidence/p06-native-lifetime/README.md) retains the original
from `b4127b19a004b5aebb8d52eab9ceda0da3ff4561`, run `45130300651`, attempt 1,
job `137544022426`, artifact `14798140556`. Independent process, build, probe and
[aggregate reviews](evidence/p06-native-lifetime/reviews/w08_a01.md) pass within
their declared original-artifact scopes. Each of the four processes completes
33 run/reset pairs, 670 zero-pending fields, 264 MPM half reads and 33 flushes,
with reset count 1 → 34. Its terminal state is reproduced at actual destructor
entry, followed by an idle platform with zero ticks and reset count 34.

The separate gp `7` and `-1` probe contexts each retain 135 steps, 23 positive
pending samples, maximum balance 1, 137 read-only groups and final balance 0.
The native probe compiles and exits 0; the separate always-zero translation unit
compiles and exits 1 with the required exact assertion. These probe operations
are excluded from the **four-process, 132-launch, 4,224-word** managed matrix.

Fresh dependency source/build/product/loader provenance was the
[next bounded task](p06-dependency-provenance-handoff.md) after that original. The three qualification
obligations and all seven false claims remain unchanged. This result establishes
no warm execution, speedup or P06-A02/A03 acceptance. Full governance passes
3,813 tests; generic CI remains pending at the documentation checkpoint above.

## Previous continuation — complete managed-preflight archive replay

The [development audit](evidence/p06-managed-preflight-replay/development-audit.md)
identified the missing complete reader after the managed producer had already
emitted its successful original. The new reader takes seven external inputs:
the archive and its digest, source revision, source inventory and its digest,
and an independent Git-object derivation receipt and its digest. It rechecks
**999 retained source bodies and 17 payload bodies**, complete report/command
and hosted-envelope inventories, build identities, loader observations, all
four process logs, lifecycle records and before/after stability. It never
executes retained code or commands or opens recorded producer paths.

The reader closes three demonstrated consistency gaps: the application must
have all 30 required commands per format; the four generated headers and full
compiler flags must reproduce from pinned current trusted inputs; and each
backend log must contain exactly 46 records in valid prerequisite order.
The 43 model object identities per format have descriptors but no retained
bodies; their absent bytes are not claimed to have been rehashed. Cached
library identities do not prove dependency compilation provenance.

The correctly pinned failed original at
`8756f40029e59c87546fa22f4da33acd4e5d8e02`,
[run 45084009157](https://github.com/baabi-boo/AI-GPU/actions/runs/45084009157),
remains rejected with **`report.outcome: value differs`**. Its application build
failed before managed execution. The new host-only
[replay workflow](../../.github/workflows/p06-managed-preflight-replay.yml)
requires that exact rejection, not an arbitrary nonzero exit.

Independent [core/backend review](evidence/p06-managed-preflight-replay/agents/w04_a06.md)
passed 20 core and 15 backend tests on its recorded snapshot. Subsequent
[archive-loader review](evidence/p06-managed-preflight-replay/agents/w05_a03.md)
verified the managed reader's direct compilation of hash-checked current source
instead of cached bytecode: three new tests and two changed isolation methods
passed, with one method also repeated alone in a fresh interpreter. These
scoped runs are not added together as a final integrated suite. The
[evidence index](evidence/p06-managed-preflight-replay/README.md) retains the
other reviews and final verification/publication follow-ups; no new hosted or
complete-suite pass is asserted here.

All seven fields remain false: `qualified`, `ready_for_warm`, `warm_execution`,
`full_warm_coverage`, `acceptance_claimed`, `phase_acceptance`, and
`performance_acceptance`. The unresolved obligations remain
`all_40_component_lifetime_and_pending_balance`,
`dependency_source_to_loaded_binary_provenance`, and
`independent_complete_counter_qualification`. Replay reports
`native_execution="not_run"` and `retained_code_executed=false`. The
[historical native handoff](p06-managed-preflight-handoff.md) records the witness
and dependency gaps at that checkpoint. The later lifetime original supplies
its bounded observations; the current
[dependency handoff](p06-dependency-provenance-handoff.md) leaves complete
qualification open.

## Previous continuation — native counter diagnostics and inert replay

The [audit](p06-counter-diagnostics-audit.md) began at
`7455e008c1e001d3329e74fd55ffcd942592ec5f`. The
[model diagnostic contract](../designs/simx_counter_diagnostics_v2.md) extends
the earlier nineteen-selector coverage through actual backing storage, including
distinct D-cache banks and private TCU buffers. Each ordinary/checked boundary
variant exercises all 33 available selectors and 40 components with **6,389
checks and 1,788 half reads**. Seven model cases cover boundaries and separate
Core, cache aggregate, pending primitive, cache backing and TCU backing faults.
The twelve unavailable L2/L3 rows receive no query.

The [public diagnostic contract](../designs/simx_counter_public_diagnostics_v1.md)
adds five actual Processor/RAM modes: normal, immediate overflow, delayed
overflow, cache overflow and coherent terminal readout. Its build boundary
control is a sixth public-runner case. The corrected
[original native packet](evidence/p06-counter-diagnostics/native/index.json)
at `e5f1524`, [run 45031746149](https://github.com/baabi-boo/AI-GPU/actions/runs/45031746149),
passes all thirteen combined process cases and has
[independent original-artifact review](evidence/p06-counter-diagnostics/reviews/wave07/w07-native-public-audit.md).
Public observations retain ten actual Processor constructions/disposals and
seven complete terminal vectors: 231 selector queries and 462 successful half
reads, plus one separately failed cache half read. Seeded terminal values and
fresh unseeded scalar controls remain distinct from full managed matmul execution.

The latest [native run 45034575685](https://github.com/baabi-boo/AI-GPU/actions/runs/45034575685),
attempt 1, job `137245341329`, separately passes all thirteen cases at
`4268d2d5d811063bb886cde7bd0e27e61a79c9b4`, tree
`061ecbddc9b321edbd70c054c8efce4d188de04f`. Its
[independent original-packet audit](evidence/p06-counter-diagnostics/native/w10-native-checkpoint-audit.md)
checks the 1,046-member archive, matches 270 model and 683 public source bodies
against immutable Git, and reconciles the same public observation counts.
Model replay and public replay with the explicit Git-pinned 683-source manifest
pass. The original fixed 676-name public route rejects the expanded packet;
the earlier corrected pass locator remains unchanged.

The [lifetime argument](../designs/simx_counter_lifetime_v1.md) supplies a
conditional source proof for the selected route. A successful terminal checked
sum bounds prior nonnegative monotone sums only when zero origins, admitted
updates/resets, stable storage and no later update are established for the
entire context lifetime. Actual loaded dependency provenance and every full
warm-caller terminal premise remain unqualified. Recorded library/tool identities
alone do not establish absent payloads or cached compilation origin.

The offline model/public readers and explicit source-inventory helper were
published at `4268d2d5d811063bb886cde7bd0e27e61a79c9b4`. They consume complete
retained source inventories and require an externally supplied exact manifest
digest for the explicit inventory route. Invalid explicit inputs fail closed;
retained code remains inert. Their result is retained-data consistency only,
with `native_execution="not_run"` and `retained_code_executed=false`.

| Separate verification receipt | Observed result | Scope |
|---|---|---|
| [Clean hosted governance at `e5f1524`](evidence/p06-counter-diagnostics/host/index.json), run `45031746158` | 3,158 tests pass in 1,305.183 seconds | Predates the later replay/source-inventory additions |
| [Completed hosted governance at `4268d2d5`](evidence/p06-counter-diagnostics/host/checkpoint-4268d2d/receipt.json), run `45034575638` | 3,312 executed tests in 1,811.712 seconds: 3,310 `ok`, two `FAIL`, no errors or skips; exit 1 | Original failed run; two isolation guards stopped on trusted helper path resolution |
| [Clean local governance at `142b2d6`](evidence/p06-counter-diagnostics/host/local-clean-142b2d6/receipt.json) | All 3,318 distinct tests pass in 1,918.414 seconds on CPython 3.12.14; all four commands exit 0 | Independently reviewed clean detached source checkout; 365 source records match immutable Git before/after; no hosted or native execution claim |
| [Genuine-original public replay](evidence/p06-counter-diagnostics/reviews/wave07/w07-public-replay-integration-tests.md) | 40 methods / 247 subtests pass | Corrected original archive plus replay rejection controls; no native execution |
| [Source-inventory helper review](evidence/p06-counter-diagnostics/reviews/wave08/w08-source-inventory-review.md) | 48 methods / 278 subtests pass | Explicit expectations, parser and source-inventory rejection |
| [Independent replay integration review](evidence/p06-counter-diagnostics/reviews/wave08/w08-replay-integration-review.md) | 37 methods / 110 subtests pass | Both readers, genuine originals and independent rejection checks |
| [Checked replay review](evidence/p06-counter-diagnostics/reviews/wave06/w06-checked-replay-review.md) | 43 methods / 167 subtests pass | Model retained-data consistency and rejection controls |
| [Affected repair modules at `142b2d6`](evidence/p06-counter-diagnostics/reviews/wave10/w10-replay-guard-fix-exec-identity.md) | 89 methods pass in 139.141 seconds | Final two-file test repair; not a full governance run |
| [Independent final repair-method review](evidence/p06-counter-diagnostics/reviews/wave10/w10-replay-guard-review.md) | 8 methods / 670 subtests pass in 4.956 seconds | Root-collision and execution-witness controls at the exact reviewed test bytes |
| [Independent compiled-identity/original probes](evidence/p06-counter-diagnostics/reviews/wave10/w10-replay-guard-review.md) | 3 methods / 15 subtests pass in 4.437 seconds | Separately executed code-identity and genuine-original scope |

The [independent completed-log review](evidence/p06-counter-diagnostics/host/checkpoint-4268d2d/failed-review.md)
confirms that run `45034575638`, job `137245340992`, actually executed all
3,312 discovered IDs at `4268d2d5`, including all 154 additions, with no archive
skips. Its two failed guards rejected current trusted `baseline_inventory.py`
when the GitHub checkout pathname equaled the recorded producer source root;
neither guard completed. The original remains failed. The independently reviewed
test-only repair is published at `142b2d6aaea2fa4226118b857514113032d2e26c`, tree
`754ef8577f9a72785c0809048762c70b16cb4857`, closing both F2 findings. The
[independent clean local review](evidence/p06-counter-diagnostics/host/local-clean-142b2d6/review.md)
now reconciles all 3,318 executed IDs with `ok` results, including both formerly
failed guards and all six added methods, with no failures, errors or skips.
It verifies a clean detached checkout before/after and 365 unchanged source
records against immutable Git. This actual full-suite result is distinct from
the separately scoped focused tests.

The [hosted API observation](evidence/p06-counter-diagnostics/host/checkpoint-142b2d6/pending-receipt-20261122T165509Z.json)
records run `45040805357`, job `137264592244`, queued at 2026-11-22 16:55:09 UTC,
with no runner, steps or conclusion. Native retry `45040805341`, job
`137264592580`, was also queued at that observation. Neither has an executed
result in this retained receipt; the local suite does not supply a hosted or
native pass. The latest independently audited native diagnostic execution
remains `4268d2d5`.
The [host index](evidence/p06-counter-diagnostics/host/index.json)
preserves the separate concurrent local failure and `81ed687` hosted fixture
failure. The latter exposed an unpinned host interpreter observation; its repair
isolates the controlled fixture while retaining native CPython 3.12.14. The
`81ed687` native public-normal failure separately came from an unsupported host
CP-head writeback assertion; its failed original remains retained. Neither
hosted failure is attributed to concurrent edits.

At that diagnostic checkpoint, the [handoff](p06-counter-diagnostics-handoff.md)
and [qualification plan](p06-mpm-qualification-plan.md) still proposed the
four-process managed-caller preflight. The continuations above record its
original execution, complete inert replay and the later native lifetime witness.
The remaining dependency and complete lifetime-qualification premises are
explicit in the [current handoff](p06-dependency-provenance-handoff.md).
The unchanged
**24-process, 792-launch, 25,344-word** warm attempt still requires separately
reviewed complete qualification. Diagnostic/replay qualification, readiness,
warm execution and acceptance remain false; P06/P06-T01 stay `in_progress`,
A02/A03 open.

## Previous continuation — checked counter prerequisite

The [counter audit](p06-checked-counters-audit.md) selected checked arithmetic as
the next prerequisite after the high-half transport and simulator completion
repairs. `SIMX_CHECKED_COUNTERS=1` checks the actual selected backing counters,
pending-read balance and intermediate reductions before overflow or underflow.
The dedicated `PerfCounterError` follows `run_checked()` and guarded synchronous
processor queries into persistent failure; it does not terminate the process
outside the completion owner. The initial abort candidate was rejected during
independent review and is retained only as historical work.

The [implemented contract](../designs/simx_checked_counters_v1.md) covers audited
stored updates and successfully formed aggregates. It does not claim a complete
context-lifetime bound from process success alone. The
[integrated review](evidence/p06-checked-counters/reviews/integrated-review.md)
found no open F2/F3 in its bounded scope. The
[publication map](evidence/p06-checked-counters/publication.json) records exact
file-tree equivalence between reviewed local and published checkpoints; it does
not relabel earlier executions as runs under a later commit identity.

The implementation-stage runs passed **64 focused host test methods**:

| Suite | Methods | Scope |
|---|---:|---|
| Counter primitive and completion owner | 12 | Release/UBSan arithmetic, unchanged rejected values and actual `AsyncRun` failure retention |
| Production statistics integration | 6 | 48 field types, layout parity, actual aggregate operators and harness syntax |
| Native-runner enforcement | 27 | Real temporary identities with explicitly mocked native process execution |
| Hosted workflow contract | 14 | Actual preflight/interpreter bodies, failure pipelines and trust/resource invariants |
| Public counter-fault transport | 5 | Ten RAM/LLC cells through the actual runtime/backend/CP, with controlled Processor/RAM |

Five additional executing-interpreter tests extend the existing transport-runner
suite. These are separately scoped host results on their recorded input bytes.
The [immutable full-governance receipt](evidence/p06-checked-counters/local/governance-53f4ad08c/index.json)
records **3,043 passing tests in 1,647.227 seconds** at actual local checkpoint
`53f4ad08c469a1cc73fa604249b302f9416055e0`, with source and Python identity stable.
Its tree `80553bb237af44b187dd6d18178e851cd6671ec8` is identical to published
`a9227933c340fd44e73deaffafdd353fecf65492`; the receipt retains the actual local
execution identity. The 19 later workflow/public-runtime methods passed
separately. Those earlier results are not relabeled as a later full-suite run.
The subsequent [actual hosted governance receipt](evidence/p06-checked-counters/hosted/governance-index.json)
independently records **3,062 passing tests in 1,295.925 seconds** at published
`9fd7eac`, run `45017731138`, attempt 1, with zero failures/errors/skips and
successful job cleanup. Its original log passed independent review.

The [dedicated native run 45017731063](https://github.com/baabi-boo/AI-GPU/actions/runs/45017731063)
passed at published `9fd7eac203c77fa54c7af80fa0220ae09553cd55`, attempt 1.
The [independent original-packet review](evidence/p06-checked-counters/reviews/native-review.md)
confirms both real builds, 44 translation units and one link per variant, and
all five cells. That checkpoint's boundary matrix seeded **19 available
selectors**, leaving **14 available selectors unseeded** and **12 unavailable**.
The other cells
exercise an actual Core updater fault with fresh-context success, a production
cache aggregate fault and a separately scoped pending-counter primitive fault.
The original source, configuration, command and log bindings passed independent
review. Local native execution remains separately blocked by the unchanged
15 GiB disk reserve. The successful hosted packet keeps `qualified=false` and
`ready_for_warm=false`.

That checkpoint left backing-source coverage and native public failure/coherence
checks to the diagnostic continuation above. The terminal proof still requires
actual measurement/caller/dependency bindings before a new qualification reader
can admit fresh warm execution. Historical warm-v1 rejection, accepted cold
results, statistical predicates and P06-A02/A03 remain unchanged.

## Previous continuation — simulator completion prerequisite

The [audit](p06-simulator-completion-audit.md) begins at
`42809ff0c1b81384d7c9b079e4ef786be8407600`. SimX's legacy run swallowed model
exceptions, both host backends discarded asynchronous results, and a task ready
before its first poll could fail to expose the required busy edge. A guard for
future counter qualification cannot rely on a failure path that loses errors.

The [completion contract](../designs/simulator_completion_v1.md) separates
checked SimX execution from the legacy register-derived return; valid `gp`
values, including `-1`, remain successful. Both backends use `AsyncRun` to consume
outcomes, retain processor failure, preserve the launch edge and join outstanding
execution before freeing owned memory or processor state. Full cleanup in both
timing and functional SimObject frameworks disposes of abandoned channel
accounting after workers, scheduled events and inboxes have been removed. Normal
packet flow, reset/launch behavior, arithmetic, public error codes and ABI remain
unchanged.

The first clean checkpoint, `db5ebb3a16770004423f2456ec6d0caaa0aced6d`, passed
78 focused host tests and the hosted
[native completion run 45006726571](https://github.com/baabi-boo/AI-GPU/actions/runs/45006726571).
Its unit exercised real `Processor`/RAM, nine checked normal runs, three legacy
normal runs, one legacy caught exception and one checked `OutOfRange` exception,
with a fresh successful context after the fault. Its separate public-runtime
cell passed six serial launches across two contexts with nonzero `gp` and exact
outputs. Independent review binds the executed merge tree to that checkpoint.
The [governance run](https://github.com/baabi-boo/AI-GPU/actions/runs/45006726409)
passed all 2,988 tests. These receipts precede the CP error-boundary correction
described next; they are not verification of later production bytes.

A late consumer audit caught a compatibility regression in the initial broad
exception catch: CP-copy scratch `std::bad_alloc` became a terminal
`VX_ERR_INVALID_VALUE` instead of the inherited recoverable
`VX_ERR_OUT_OF_HOST_MEMORY`. The repair latches failures at actual processor
operations and leaves unrelated CP/host exceptions on their existing runtime
path. The unchanged lifecycle test now passes all three allocation-failure stages
in SimX/rtlsim × RAM/LLC (**four full lifecycle cells**), including resource
restoration, unchanged seeded data, no replay and same-device continuation.
Another **34 host cells** keep asynchronous and synchronous processor faults
terminal. All four built `db5ebb3` negative controls fail the intended OOM
assertion. Independent review found no remaining F2/F3 defect in this boundary.

At repaired production checkpoint
`4781ca96db15a1d130626edc7a73411a4f6c2e7c`, the clean focused suite passed
**83 tests in 87.502 seconds**, with source, tool and driver identities unchanged.
The compiled audited-parent replay also passed all eight intended old-backend
failure controls. The fresh
[native run 45009314161](https://github.com/baabi-boo/AI-GPU/actions/runs/45009314161)
passed both native cells, and independent original-artifact review verified the
actual repaired runtime/helper and contract bytes. The executed PR merge
`e929c52d05bad80b28dd4085a97838d7fe2de354` has the same tree,
`6dd0d759390cda78ec63ad0caacc00a08f03e2bc`, as that checkpoint.
The original ZIP and review are retained in the
[repaired native packet](evidence/p06-simulator-completion/checkpoints/native-4781ca9.tar.gz).

The declared native route is RV64 `p02-tfr`, timing SimX, `PERF=1`, one worker and
direct-RAM CP. It repeats the real-model fault/legacy-success/fresh-context unit
and six public success launches. It does not inject a native public-runtime
fault or establish native functional SimX, multiworker exception recovery or
processor RTL execution. The local 15 GiB native disk reserve remains enforced;
native execution used adequately provisioned hosted CI.

Both full Project Governance runs at the repaired tree passed independent
original-log review: [PR run 45009314170](https://github.com/baabi-boo/AI-GPU/actions/runs/45009314170)
completed **2,993 distinct tests in 1,864.865 seconds**, and
[push run 45009309941](https://github.com/baabi-boo/AI-GPU/actions/runs/45009309941)
completed **2,993 distinct tests in 1,891.161 seconds**. Every result was `ok`,
and each run includes the same 83 focused completion tests. The PR executed
same-tree merge `e929c52d`; the push executed `4781ca9` directly. These outcomes
cover governance and bounded host tests; they do not establish that the broader
CI matrix passed. The [completion packet](evidence/p06-simulator-completion/README.md)
retains the original logs, historical pending observations and exact source scope.
The later delivery
adds only README/project documentation and evidence. Independent source
projection checks the unchanged execution inputs against tested `4781ca9`;
earlier CI is not represented as an execution of the later documentation tree.
The [delivery ledger](evidence/p06-simulator-completion/delivery-ledger.md) records
all **60 actual agents across ten logical waves**, with follow-ups retained under
their original identities. Publication verification is recorded separately.

## Previous continuation — host counter transport

The [transport contract](../designs/host_mpm_transport_v1.md) preserves the
32-bit DCR wire format and public API while repairing RV64 half selection in
both production implementations. Architectural CSR semantics and the response
stage count stay unchanged. The [evidence index](evidence/p06-mpm-transport/README.md)
separates reviewed native/parent execution, completed circuit measurements and
retained failed setup attempts. The strict run used checkout
`6e6426a0bf761baab11e932a4c86b49a5de81217`, tree
`d6dd742a905e0f3e76c7374cc678ba87e5c2a19e`, identical to candidate
`18c888058ac851b802350c99770ed9ac2d27b582`. The
[alternative review](evidence/p06-mpm-transport/reviews/alternative-review.md)
closes the original cost review's specific missing-comparison F2. Shared decoding
saves 2/68 Beacon LUTs but adds 9/21 generic cells, worsens PERF-off path 7 → 8
and increases PERF-on watch endpoints 12 → 32. Retain the direct decoder; the
experimental code is not adopted. This is a measured choice between the tested
candidates, not global optimality or an area-gate pass. The
[enforcement review](evidence/p06-mpm-transport/reviews/enforcement-review.md)
records an F1 standalone executing-interpreter identity follow-up, with hosted
execution already checking interpreter equality. None of these results qualifies
older warm observations. Resume from the [transport handoff](p06-mpm-transport-handoff.md).

## Previous continuation — serial ownership and fixed workspace

The [development audit](p06-workspace-audit.md) at
`3235cd59d724663dda1bece20645d5ccf30462e1` found unguarded native context/operation
coexistence and errors that could be lost after later successful observations.
The [frozen contract](../designs/serial_matmul_workspace_v1.md) specifies the
implemented reservation, explicit-close lease and sticky-error behavior.
Observed cleanup failure poisons new managed work; timeout remains retryable and
retains all required resources. Raw runtime clients, separate linked copies and
concurrent methods on one owner remain outside the guard's qualification scope.

`WorkspacePolicy::reusable_single_tile` owns A128/B64/D128 requested bytes for
`(8,4,8)`; all input and poison writes, the kernel and output read remain per
operation. Default `per_operation` keeps all six supported format/shape
signatures. Real MLP, Python, PyTorch and cold-benchmark callers keep their
default allocation policy; the MLP rejects non-default policy before native open.

The [implementation packet](evidence/p06-serial-workspace/README.md) retains
source-bound host fault/control checks and their original limitations. The later
[original-artifact review](evidence/p06-warm-workspace/README.md) reconciles all
four SimX/processor-RTL × FP16/BF16 variants at `13dc0d1`, run `44925627664`:
eight processes, 32 native launches, 1,024 exact FP32 output words with no
mismatches, and all 60 observed tensor-buffer lifetimes. Offline replay checks
retained data; it does not rerun native binaries or establish physical memory
reclamation. Processor RTL still bypasses the AFU.

The [correctness runner](../../ci/project/p06_workspace_execute.py),
[manifest](../../ci/project/p06_workspace_contract.json) and
[handoff](p06-workspace-handoff.md) preserve that separate scope. Warm sampling
now has an [implemented contract](../designs/warm_workspace_benchmark_v1.md)
and runner, but the v1 analyzer unconditionally blocks full qualification on
counter transport. Neither the correctness review nor the transport repair
accepts performance or P06-A02/A03.

## Previous continuation — accepted native performance baseline

P04 is complete and supplies P06's accepted native-model prerequisite. P05 is an
independent track. The [qualification audit](p06-qualification-audit.md) completes
review of the baseline implemented in the [preceding audit](p06-benchmark-audit.md).
[P06-A01](evidence/p06-baseline/acceptance.json) accepts the original execution at
`84b6ca0ca75fba248ba330642bbf8764db3d459c`, run `44901052221`, attempt 1; the
[independent acceptance review](evidence/p06-baseline/reviews/acceptance-review.json)
records the exact obligations and limitations.

The [implemented contract](../designs/native_benchmark_v1.md) freezes three
accepted matmul shapes and the fixed model in each of FP16/BF16: **eight workloads**
on the RV64 `p02-tfr` SimX timing model. Each uses one retained warm-up followed
by five measured fresh processes. The complete suite passed **48 processes and 72
launches**, including **40 measured processes and 60 measured launches**.
Every process starts a fresh device context; the warm-up does not establish
warm-cache measurements. The counter table contains **45 rows: 33 available
and 12 explicitly unavailable**. Counts span the whole context, including all
three model launches, and do not provide per-stage or physical-device timing.

The [packet](evidence/p06-baseline/README.md) preserves both original archives and
failed prior attempts. Independent review reconciles 4,608 exact native output
words, 768 bridge words and 768 assembled output words, plus source, compiler,
dispatch, cleanup and raw-counter records. The new
[analyzer](../../ci/project/p06_analyze.py) replays the full matrix and derives
per-sample diagnostics under its [contract](../designs/native_baseline_analysis_v1.md).
Stricter serial timing containment rejects impossible lifecycle/advance totals
while preserving the original measurements and the 1,000 ns process allowance.

A separate host-only reproduction found an approximately 100 ms supervisor
exit-observation delay. Original host durations remain unchanged; exact exit
timestamps are unavailable, so no guessed correction or fine-grained host speedup
is inferred. Original-artifact qualification reviews the historical run; fresh
checkpoint regression execution at `9036b37` is recorded in the
[implementation validation packet](evidence/p06-analysis-validation/README.md),
with acceptance kept at its original source. The cold SimX counts motivate a small-workload
amortization experiment; they do not establish a causal bottleneck or successful
optimization. That continuation identified native multiple-live-operation
ownership as the prerequisite. Its subsequent implementation and current
verification scope are recorded in the workspace continuation above.

P06-A02/A03 remain open. This continuation establishes no native-RTL performance,
synthesis or physical speed result. P01-A03 still lacks qualified vendor `hw_emu`
evidence before P07, and the inherited [267 → 283 DSP area-gate failure](p04-executor-audit.md)
remains unresolved. The two-job, 4 GiB memory and 15 GiB disk prerequisites are
unchanged.

## Previous continuation — copying Python binding

The [development audit](p05-binding-audit.md) selected the first P05-T01 slice:
a Linux CPython 3.12 extension around the unchanged managed native owners.
The [binding contract](../designs/python_binding_v1.md) defines exact packed
FP16/BF16 inputs, owned FP32 results, explicit close and retryable timeouts.
The [compatibility matrix](p05-python-compatibility.md) separates qualified
SimX execution, host-only failure tests and unsupported framework behavior.

The [A01 record](evidence/p05-python/acceptance-binding.json) accepts the copying
binding at `e1420fd550f716df33a2556057b7086a03032cbe`, with binding-source SHA-256
`c4d476be1ab3dd73fbbe9b3027aac78db4a4890e536efea57319aecffcd6b19a`.
The installed FP16/BF16 matrix passed all six supported matmul signatures and ten
frozen model cases, using two output poisons per route. The combined matrix has
**144 native launches: 72 through Python and 72 through the native comparison**.
Its **660 event/profile pairs** comprise 360 Python and 300 native pairs; the
twelve standalone native comparison launches are unprofiled. The copied original
native packet is not an additional execution.

Each variant rebuilt a bound source archive offline and installed its wheel in a
fresh external environment. Hosted qualification used **CPython 3.12.14 and
G++ 11.4.0**; the separate local packaging checks used GCC/G++ 14.2.0.
The clean hosted source suite passed **2,174 tests in 421.584 seconds** at the
implementation revision. Independent numerical, dispatch and provenance audits
reconcile the original archives, actual outputs, source/build identities and
installation records in the [evidence packet](evidence/p05-python/README.md).

The [host history](evidence/p05-python/development/host-validation.md) retains
107 host-native lifecycle scenarios, eleven targeted probes, actual package
build checks and earlier failures. The changing-source local full-suite failure,
its isolated rechecks and the inherited configure timeout are not relabelled as
passes. Host fault injection does not establish accelerator arithmetic. Current
documentation records the tested implementation revision; it does not claim a
new execution at a later evidence-delivery commit.

Independent review found two inherited constraints at the new caller boundary:
SimX uses process-wide simulation state, and distinct queues can interleave
launch setup. The binding therefore permits one live native context and requires
completed explicit matmul close before resubmission. Models suspend the idle
matmul context and own their separate context until close. These restrictions
preserve the accepted runtime without changing native scheduling or arithmetic.

## Previous continuation — qualified managed model execution

The [executor audit](p04-executor-audit.md) selected P04-T02 after the accepted
fixture and managed operator work. The implemented model owns incomplete native
operations through timeout and cleanup, compares actual hidden results before
the host bridge, feeds its actual bytes into both output calls, and assembles
the returned row blocks. Profiling is opt-in; records preserve event-query
outcomes, actual launch arguments, comparisons, transfer bytes and resource
counters. The [record contract](../designs/mlp_execution_records_v1.md) and strict
consumer check these observations against the frozen inputs and build binding.

The fresh [native workflow](https://github.com/baabi-boo/AI-GPU/actions/runs/44762622060)
passed 62 bounded commands across four clean variants, with two distinct output
poisons per case. Exact checks cover 5,120 hidden words, 2,560 packed bridge words,
2,560 output-block words and 2,560 assembled-output words. Explicit tensor traffic
is 76,800 H2D bytes including destination poison and 30,720 D2H bytes; actual host
row assembly copies 10,240 bytes. Argument/control, module and setup traffic are
outside these totals. ReLU, exact conversion and assembly remain declared host
work; native matmuls never select a CPU fallback.

Initial preparation rejected cached `cocogfx` build products. A strict quarantine
restored the unchanged clean-source requirement. The next four native runs
succeeded, but their uploads omitted `.config.stamp`; those incomplete packets
remain failed qualification evidence. Corrected narrow artifact uploads retained
the stamps in the fresh accepted matrix. Earlier runs are not added to its totals.
Independent review also corrected and rechecked the evidence auditors' include
path and timing-consistency checks before acceptance.

The runner uses two build jobs, a polled 4 GiB process-group RSS cap, 15 GiB disk
reserve, 16 MiB command logs and bounded build/case deadlines. Selected source and
generated bodies plus binary hashes support reproduction; complete tool/native
binaries are not archived. Host steady-clock profiles and overlapping host wait
durations do not measure physical GPU latency. Processor RTL bypasses the AFU.
The [executor packet](evidence/p04-executor/README.md) records exact scope and
replay instructions. The inherited **267 → 283 DSP** area-gate failure remains
unresolved; no RTL, simulator behavior, baseline or tolerance changed here.

## Previous continuation — fixed tiny-model source contract

The [development-entry audit](p04-audit.md) maps the selected network onto three
native matmul calls per case using accepted shapes: one `(16,8,16)` hidden projection
and two `(8,4,8)` output row blocks. The planned host work is limited to ReLU,
exact FP32-to-FP16/BF16 conversion and copying the actual output row blocks.
The host bridge must consume actual first-layer results, after their exact
comparison; reference arrays may not supply subsequent native inputs. This
placement does not add native activation/cast support or CPU matmul fallback.

The original generated weights, input families, seeds, layouts and exact
preactivation/bridge/final targets are fixed before executor development. The
manifest pins the fixture, independent producer, accepted profile and relevant
source dependencies. The [P04-A01 acceptance](evidence/p04-fixture/acceptance.json)
binds this contract to clean source `10ace66193686e3862c3c218760b66c044f1d4ae`,
tree `775aa7d5f96cfc5f7346e591ca151f36c485d2cf`. All five formal commands passed:
fixture reproduction, contract validation, project governance, historical packet
consistency and the complete source suite. The suite passed **1,733 tests in
752.879 seconds**, including all **64 P04 tests**, with no errors, failures or
skips. The tested source remained unchanged. Python 3.12.14 and GCC 14.2.0
provided Python/reference and C++17/UBSan host checks; these results establish
no P04-A02/A03 execution, device dispatch, transfer timing or model performance.

The audit also preserves a separate unresolved CI area failure: tensor DSP usage
is **267 → 283**, beyond the unchanged 5% gate threshold. The linked audit names
the existing runs and a static candidate requiring measured attribution. This
continuation changes no RTL, native profile, golden baseline or gate tolerance;
its source checks cannot resolve that failure.

## Previous continuation — qualified managed native matmul

P03-T02 implements the six declared matmul signatures through an internal
managed `vortex2.h` wrapper and the matching ordinary WMMA kernel. The wrapper
owns copied host inputs, actual allocations, module/kernel handles, per-operation
queues and completion events. Timeouts retain ownership; primary execution and
cleanup errors remain distinct. The trusted runner validates runtime, backend,
kernel and host compiler records separately and binds exact artifacts to each
trace. Capability bits alone do not identify the numerical profile.

The [accepted packet](evidence/p03-managed-matmul/README.md) records clean source
`319ad63532cee17ae88fa75757a5ac87ed5c6a77`, tree
`d7768f5f392cef417e59ccadfc29f20d3f67f707`, with unchanged source, tools,
dependencies and artifacts throughout execution and independent review.

| Observed result | Scope |
|---|---|
| 176 case executions, 352 actual launches, 14,336 exact output words | 88 unchanged independent P02 fixtures on each of SimX and native processor RTL; FP16/BF16, three shapes each, two distinct output poisons |
| 210 bounded commands passed | Fresh configuration/builds, separate compiler records, numerical launches and RV64 lifecycle execution |
| Twelve lifecycle groups passed in each RV64/RV32 SimX configuration | Bounds, wait/event ownership, timeout retention, skipped work, module/setup allocation failures, three transfer allocation-failure stages, scratch cleanup and 32 release/recovery cycles |
| All 1,669 host tests passed in 427.714 seconds | No errors, failures or skips; includes 45 P03 tests: 12 contract, seven reader/profile, nine managed mocks and 17 record-parser checks |
| Peak sampled matrix RSS 1,484,550,144 bytes; 54,525,153,280 bytes disk free afterward | Two build jobs, 6 GiB polled RSS budget, 15 GiB disk reserve and 16 MiB per-command log limit; no downloads |

Shared runtime fixes retain resources through skipped commands and exceptions,
reject overflowing spans, roll back failed map reservations and reclaim partial
setup allocations. The software command processor retires a failed synchronous
transfer before freed staging can be replayed. Its successful tick ordering is
unchanged. The regression reads a seeded destination after the injected failure
and before recovery can conceal a stale write. No new timing/performance claim
or additional `model_parity` execution is made.

The independent qualification reviewer reconstructed the wire arguments and raw
output comparisons without using the new output parser. A separate reviewer
checked lifecycle scope; source/policy review verified CI coverage expansion,
unchanged installed interfaces, protected assets and historical A01 provenance.
The RV32 receipt's `cache_enabled=false` means compiler caching is disabled;
actual processor instruction/data caches are enabled.

Earlier dependency-header/public-kernel-name failures, the nested-submodule
preflight block and controlled interruptions for braces/inventory corrections
are retained as development history. They do not count toward acceptance.
Native processor RTL bypasses the AFU. Physical device recovery, arbitrary
simulator exceptions, partial-DMA rollback, exhaustive host-heap leak freedom,
vendor `hw_emu`, FPGA performance, PPA and silicon remain outside this evidence.

## Previous continuation — native operator contract

**P03-T01 is complete; P03-A01 is [accepted at source scope](evidence/p03-operators/acceptance.json).**
Clean source `6367ce34e12915e12271207b207f93bd4d391869` passed 1636 tests with
zero failures/errors/skips in 397.573 seconds. The exact tree is published as
`04c3cbf42c68e3b116051343083b86119f67f53d`; the [source mapping and receipts](evidence/p03-operators/README.md)
retain all identities. Four RV32/RV64 object compilations passed separately.
At that earlier checkpoint, independent review approved only the contract
boundary; A02/A03 were still open.

P03-T01 implements the [versioned manifest](../../ci/project/p03_operator_manifest.json),
[design contract](../designs/ai_operator_contract_v1.md) and internal C++17
[planner/encoder](../../sw/runtime/ai/contract.h). The only contract signatures
are ordinary dense FP16/BF16-to-FP32 matmul at `(8,4,8)`, `(8,4,16)` and
`(16,8,16)`, with row-major A, column-major B, row-major D and initial C=+0.
The implementation validates checked sizes, exact strides, tracked allocation
bounds/access, device/profile identity, representation width and nonaliasing.
Failures preserve caller output. All plans explicitly report execution unavailable.

The new 56-byte argument schema is internal and is not compatible with the
existing regression kernel argument block. That checkpoint required P03-T02 to supply its actual
reader/adapter, managed runtime wrapper and retained resource lifetimes before
launching it. No installed runtime ABI, P02 numerical contract, protected asset,
GPU datapath or simulator has changed. [The handoff](p03-operators-handoff.md)
records validation scope and the next bounded work.

The previous unfinished WGMMA publication is also reconciled. Its four immutable
archives are unchanged; a final W10F review replaces the stale active mapping,
while old captures, original failed audits and unfinished historical agent
approvals remain explicit. The new independent
[closure review](evidence/p02-wgmma/processor/reviews/closure-review.md) accepts
P02-A03 using the retained actual execution, not a fresh GPU-run claim.

## Completed WGMMA processor qualification

The [processor packet](evidence/p02-wgmma/processor/README.md) and
[WGMMA handoff](p02-wgmma-handoff.md) retain a finished, passing formal run at
clean source `4af2307e57202c1269e20f893267a5583ad3cba0`, tree
`42e5d6f2c9c0c2035c4d3ec8c86125e8cca45192`. The original report SHA-256 is
`b5b136bb3144613d7c32c47a888f744e864d9dab737c19e954f9da7dabcadb78`.
The source stayed clean and stable throughout execution. The final results are:

| Result | Demonstrated scope |
|---|---|
| 113 successful commands; 12 backend/configuration builds | Six frozen configurations on full SimX and native processor RTL; matching effective configuration and retained compiler/input provenance |
| 24 case executions, 48 launches and 24,576 exact output-word comparisons passed | Two signature cases per configuration/backend, each with two poisoned launches; dense FP16/BF16 SS/RS, FP16 SS row-major A and bounded sparse FP16 SS |
| Both sparse RTL witness cases passed | 64 completed metadata transactions across four launches, all 64 with observed waits; each launch covers eight physical warps, four issue instances and two CTAs |
| All 12 performance pairs passed | Exact retired-instruction equality and the unchanged 5% launch-delta cycle rule; maximum observed difference 1.356484% |
| Corrected original-packet CLI passed; 1,103 files verified | Independent report-digest anchor, retained-body/input/command consistency and reparsed arithmetic, witness and parity results; no binary replay |

Each sparse case records 723 and 651 slot-wait cycles on its two launches.
These are sums across scoreboard slots, not elapsed launch time. Per-slot
reservation, real XREG0 wait, matching release and eventual issue establish
ordering. The reviewed sparse binary places the load and dependent WGMMA at
adjacent PCs; the scoreboard records supply the dependency proof. Auxiliary
cache/stall counters retain their observed differences: the frozen parity
predicates are exact instructions and the cycle bound, not equality or causal
attribution of every auxiliary counter.

The [historical native unit](evidence/p02-wgmma/unit/README.md) retains its
original clean execution at `9006939aa123452b198bc0987e34aae8fab45fdd`: nine
commands, eight groups, 392 accepted/committed transactions and 3,072 checked
arithmetic words. Independent bridge review confirms all 417 named RTL/harness
paths remain unchanged at the processor source. Dense NRC16 RS supplies the
causal blocked-result/execute/dispatch pressure observation; its following eight
stable cycles do not each prove that full conjunction. Forced sparse-compute
pressure remains unclaimed. Unit totals are separate from processor totals.

The corrected verifier is published as
`359a8c007f450a8146540f795cb576b29818fa03`, equivalent to tested local
`5e3b74fd569169ad921315223c121a037ae656b7`, tree
`97116818da872f43f952a351eb6616fc327be438`. It requires exactly eight generic
checkout inputs and strict equality for every execution-inventory overlap. Only
unused `ci/blackbox.sh` may remain checkout-only, with its identity explicitly
reported and its body unverified. Mandatory consumer source copies and helper
closure remain required. The earlier verifier's checkout/source mismatch is
retained as a failure; the original execution packet was unchanged.

Tooling results retain separate source identities: 1,602 tests passed at local
implementation `7360bba` (the same tree later published as `4af2307`), and the
earlier verifier tree published as `ad94b69` passed 1,619 tests before the known
checkout-input correction. The corrected verifier's 22 focused tests passed.
Its actual hosted full suite at published `359a8c0` passed **1,624 tests in
312.155 seconds**, with zero failures, errors or skips. The
[independent hosted review](evidence/p02-wgmma/processor/reviews/w10d.md)
verified the decoded job log and source identity for
[Governance run 44241512544](https://github.com/baabi-boo/AI-GPU/actions/runs/44241512544).
This is a fresh observed full-suite result, not a sum of earlier test counts.
None of those tooling checks is GPU execution or an automatic acceptance decision.

Execution source `4af2307` also completed
[general CI run 44235141936](https://github.com/baabi-boo/AI-GPU/actions/runs/44235141936)
with all 42 jobs passing. Corrected-source
[general CI run 44241512594](https://github.com/baabi-boo/AI-GPU/actions/runs/44241512594)
was still in progress at the last retained observation; no complete pass is
claimed for that workflow or transferred to a later documentation revision.

The first formal attempt at local `7360bba` failed compilation under GCC 14.2.0
with `-Werror=dangling-reference`, before any case, launch or word comparison.
A separate Clang 20.1.8 compatibility probe also failed under the unchanged
warning policy. The GCC 12 preparation and successful retry retain both earlier
failures; see [host compiler compatibility](developer-guide.md#host-compiler-compatibility-for-wgmma).

Independent engineering and publication-integrity reviews support the
[P02-A03 acceptance](evidence/p02-wgmma/processor/acceptance.json), record
`p02-a03-wgmma-4af2307-359a8c0`, completing P02-T02 and P02. The original verifier
result remains `independent_review_required` with its acceptance and
phase-completion flags false; the separate reviewed acceptance record supplies
the decision. Native TFR/STD processor arithmetic retains integer
DPI helpers and bypasses the AFU. No full-AFU, vendor `hw_emu`, physical FPGA,
synthesis/PPA or silicon result follows. P01-A03 remains blocked. P03 was
`not_started` at that acceptance checkpoint; the newer contract work is above.

<a id="latest-continuation--full-processor-ordinary-wmma"></a>

## Earlier continuation — full-processor ordinary WMMA

Formal processor and API validation used clean source
`58faf6d68879e1db92122df493172eab59c02458`, tree
`cd35869ee89cb42685e9bac367667a7dffbe1b1d`. The
[WMMA evidence packet](evidence/p02-wmma/README.md) and
[handoff](p02-wmma-handoff.md) retain exact configurations, independent reviews,
source and compiler provenance, raw results and failed attempts.

| Result | Demonstrated scope |
|---|---|
| 88 source cases: 20 unchanged layout cases and 68 numerical cases, 44 per format | Independent FP16/BF16 expected words, normal and exceptional values, cancellation, tile layouts and K traversal |
| 176 case/backend executions, 352 launches and 14,336 exact output-word checks passed | All selected cases on both full SimX and native processor `rtlsim`, with two separately poisoned launches per case/backend and zero mismatched FP32 words |
| 47 actual RISC-V API expectations met: 17 successful compilations and 30 intended compiler rejections | Both WMMA/WGMMA class contexts, 94 context checks; explicit public-API rejection, without an unsupported-instruction hardware-trap claim |

The accepted arithmetic scope is ordinary dense WMMA under the unchanged
RV64 `p02-tfr` profile: FP16/BF16 inputs, FP32 accumulation/output, initial
C = +0, K = 8 or 16, `KUNROLL=1` and an `8 x 4 x 8` tile. A is row-major,
B is column-major, and C/D are row-major. The profile has one cluster/core,
four warps of four threads and issue width one. Native `rtlsim` uses the
TFR tensor and STD scalar floating-point paths; integer DPI helpers remain
present. The processor result bypasses the AFU and supplies no vendor `hw_emu`,
physical FPGA, silicon, WGMMA concurrency or timing-model parity qualification.

The initial development SimX cancellation failure remains retained: it returned
`33800000` where the frozen expected word was `00000000`. The build omitted the
resolved TFR selector despite its raw profile flag. Corrected configuration
propagation selects the existing TFR model, and the formal paired runs match
the original expected words. Production arithmetic, the profile, the numerical
specification, inherited goldens and earlier evidence are unchanged.

The first full offline suite at `58faf6d` ran **1,448 tests and failed one
inherited source-contract check**, with no errors or skips. That failure is
retained. The reporting-only child
`c9cf9ba0730f236e110a1d48a54d8f47a9faf9af`, tree
`df62aa14b7dee5e02ad85027ac0e3225d1d8e4a1`, changes only
`tests/regression/sgemm_tcu/main.cpp` to restore the legacy random-path iteration
report while preserving fixture reporting. Its exact patch passed the focused
source-contract test and all 15 host-adapter tests before the child was created.
The full suite at clean `c9cf9ba` passed all **1,448 tests**, with zero failures,
errors or skips in 589.248 seconds. The corrected-host replay passed **184
commands, 176 case/backend executions, 352 launches and 14,336 exact output
words**. Four hosts changed; all 108 nonhost artifacts remained identical.
The earlier failed suite remains retained, and the original fresh processor/API
results retain their `58faf6d` source identity.

Implementation `c9cf9ba` is published and remotely verified on `master`.
Project Governance run `43982209440` and the full CI run `43982209402` passed.
Both hosted scaled-format cells
passed all 20 cases each, including every one of the 20 changed case/XLEN
obligations. The [CI recovery record](evidence/p02-wmma/ci-recovery.json) keeps
those compatibility results separate from exact-bit A02 qualification.
An [independent recovery review](evidence/p02-wmma/recovery-review.json) verified
the original and published artifacts before accepting the bounded A02 scope.

At that checkpoint, P02-T02 stayed active for the subsequent WGMMA concurrency
matrix. The completed execution is recorded above. The ordinary A02 result
alone did not close P02, start P03 or change the blocked P01-A03 obligation.

## Earlier continuation — P02 contract and executable fixtures

The following A01 checkpoint predates the processor continuation above; its
reported execution results and outstanding work retain their original scope.

Formal validation used clean source
`a25321496d802f43830c1658487f1adf79c838c3`, tree
`7e459269e22f90691cf410e42068982f5a8c7a2d`. The
[evidence packet](evidence/p02-numerics/README.md) retains exact commands,
configuration, selected compiler-header identities, logs, source hashes,
independent reviews and failed attempts.

| Result | Demonstrated scope |
|---|---|
| 1,343 offline tests passed; zero failures, errors or skips | Project tooling, contract checks and host model-function tests |
| 98 native dense and the same 98 stalled fixtures passed, with 306 hold checks | Direct native TFR FEDP leaf, exact FP32 bits, without DPI arithmetic |
| 98 production-model fixtures passed | Host `TfrFedp` calls; no full SimX processor run |
| 47 actual RISC-V compiler cases passed: 17 positive, 30 intended rejections | Disabled-format and output-contract checks in both WMMA/WGMMA contexts, 94 context checks |
| Four existing FP16/BF16 WMMA/WGMMA kernel objects compiled | Compile-only integration; WGMMA uses explicit overrides outside the ordinary profile |

The runnable `p02-tfr` profile and 20 matrix-memory fixtures freeze the first
ordinary WMMA application geometry and layouts. The matrix fixture adapter and
their full-processor execution remain outstanding. Leaf enable stalls do not
establish WGMMA synchronization, metadata handling, multiple warps or backpressure.

The first clean candidate `135cfec14d1fed0b4e950bc243e69a91879e4275`
failed native harness compilation because raw profile enum flags did not supply
the resolved C++ selectors. The corrected Makefile uses the established resolved
flag path, and a real-profile regression preserves raw rejection guards. An
earlier dirty-source stall run exposed a shared Verilator-context lifecycle bug;
each DUT now owns its context. Both failures remain retained with their exact
provenance limits. Production arithmetic, inherited goldens and P01 evidence
were preserved. The [agent ledger](evidence/p02-numerics/agent-execution.json)
records collaboration separately from qualification.

## Preserved sequencing decision — staged numerical development entry

On 2026-11-16 the user directed an execution-sequencing change to avoid making
vendor-only tools a prerequisite for native AI software development. The
[machine-readable roadmap](roadmap.json) now permits P02 entry based on both
accepted P01-A01/A02 evidence records, with P00 complete. The governance
validator requires passing, compatible evidence for **every** named entry
acceptance before a phase may be `in_progress` or `complete`. A missing,
blocked or failed record will reject the transition. P02's existing three
acceptance obligations were unchanged and none was claimed accepted by that
entry decision. The later P02-A01 source result is recorded above.

**P01-A03 stays blocked and required.** P07 now also depends on full P01
completion, so an FPGA prototype cannot be declared complete without the
vendor integration result and later actual physical measurements. The
[staging handoff](p02-entry-handoff.md) records the next work, and
[ADR-004](decisions.md#adr-004--staged-native-development-entry-with-vendor-integration-retained)
records the decision. Historical evidence, failed attempts, vendor runbooks
and source-level numerical tolerances were not changed by this decision.

## Preserved continuation — supplemental tensor-oracle hardening

The [tensor-oracle guide](p01-tensor-oracles.md) and
[evidence index](evidence/p01-tensor-oracles/README.md) describe this supplemental
P01 correction and retain each execution's exact source and configuration.

- Class-aware NaN/infinity handling and overflow-safe finite ULP distances prevent
  nonfinite mismatches and signed overflow from producing false comparisons.
- FEDP preserves the FP32 accumulator C bits; independent packed FP16/BF16
  fixtures check operand layout, accumulation and numerical edge cases.
- Integer references use modular 32-bit arithmetic. Strict CLI checks reject
  malformed, empty and disabled-format selections; seeded single-case replay
  consumes the same input stream as the corresponding full run.

Matrix/full-suite source: **`ca8686d668ed9f2ff733ce7e3c12dd458b9776d8`**. Native matrix: **pass — nine builds, 62 commands and 95 CLI checks**.
Full tooling suite: **1,272 tests passed, zero failures/errors/skips in 336.269 seconds**. The earlier `20ea50d` native-matrix
attempt failed during compilation on a GCC diagnostic; retain that failure
separately from later retries and the accepted historical baseline.

At that tensor-oracle execution checkpoint, P00 was `complete`, the historical
P01-A01/A02 reports were unchanged, P01-A03 was blocked, and P02–P11 were
`not_started`. Those checks do not complete P01 or qualify physical hardware;
the newer staged-entry decision is described above.

<a id="latest-continuation--supplemental-local-afurtl-qualification"></a>

The later host-only diagnostic correction at `a25ee6663e37d5fe28e7a6fd40b3857083ddeecc`
preserves nonzero-exit context when child output contains invalid UTF-8. All 12
tensor host groups and the actual malformed-output negative control pass there.
Native consumer/configuration hashes remain identical to the matrix source; the
nine-build matrix and full-suite results above retain their original revision.

## Earlier continuation — supplemental local AFU/RTL qualification

The [local qualification guide](p01-local-qualification.md) documents the
[bounded runner](../../ci/project/local_qualification.py) for real execution
through the XRT runtime, local `libxrtsim` shim and full AFU RTL, alongside
focused CP/LLC-port and AXI-arbiter RTL unit harnesses. Its fixed application
cases cover integer transfers/launch, cold and warm reopen, and reordered AXI
memory traffic; FP16/BF16 GEMM are explicit selections with the frozen P01
configurations and reference tolerances. Separate generated build trees and
retained source, tool, dependency and configuration identities bound each run.

The frozen source `7e4ac5851f1f71d292ed1802c3f92456d96faf8d` completed
**all eight selected cases and 32 monitored commands**, including both native
TFR FP16/BF16-to-FP32 GEMMs. The same source passed **1,260 tooling tests in
293.241 seconds**. It fixes the stencil application's advertised block-size
option, rejects zero geometry before device work, places child compiler
temporary files on the monitored build filesystem, and retains accurate
helper-drift and process-launch diagnostics. The
[qualification handoff](p01-local-qualification-handoff.md) and
[evidence index](evidence/p01-local-qualification/README.md) retain the exact
commands, finished packets, configuration reviews and failed attempts.

The subsequent source `143c69fe284bc2a1628721cf8a4237ac82d2547d` strengthens
the CP/LLC test oracle while preserving its six functions and all 37 original
assertions. Both affected unit selections pass in a **fresh five-command
packet**. Paired isolated mutation proofs detect three faults that the original
harness missed. That follow-up also raises the governance job timeout from five
to ten minutes with matching policy text; its focused CI guardrail test passes.
The full tooling suite and eight-case matrix were **not rerun at this later
revision**. The handoff retains source-to-GitHub mappings and points to
commit-scoped delivery and hosted CI checks.

The initial published-head governance run at `1b1bf572` then found one stale
test expectation: five minutes instead of the reviewed ten-minute job budget.
The exact one-line correction at local source `420937e` (GitHub `f269505c`)
passed the full 1,260-test tooling suite again in **257.346 seconds**, with
clean, unchanged source and completed cleanup. The
[separate CI follow-up](evidence/p01-local-qualification/ci-followup/README.md)
preserves the failed hosted run, correction review, fresh full-suite evidence
and source mapping. Native results retain their earlier revisions; the original
sealed archive and 60-agent ledger remain unchanged.

The local shim uses modeled host/device memory and retains DPI-assisted integer
multiply/divide. STD floating-point and TFR tensor claims are limited to each
retained configuration; local AFU/unit evidence does not qualify vendor
loading/platform semantics, physical cache coherence or physical hardware.
At that earlier checkpoint, P00 was `complete`, P01-A01/A02 retained their
accepted reports, P01-A03 was blocked on vendor `hw_emu`, and P02–P11 were
`not_started`. The later staged entry and P02 completion are recorded above.

<a id="latest-tooling-continuation--compiler-records"></a>

## Earlier tooling continuation — compiler records

The shared [compiler-record validator](p01-compiler-records.md) resolves the
preparation planner's F1 glob ambiguity and the XRT execution inspector's
operand and record-aggregation gaps. It checks the runtime, kernel and host
compiler records independently, consumes option operands before crediting macro
definitions, requires the kernel's direct RV64 ISA/ABI selections, and preserves
the exact generated-runtime linker binding. Shell expansion syntax, unsupported
compiler transports and non-LF record separators cannot qualify a candidate.
The execution runner rejects invalid records before smoke launch and rejects
later configuration drift before recording success.

The clean implementation commit
**`f11190c87778ef049237650bbba4234ca62026b2`**, tree
`36335b94da7392e4c5fd24618d4ce85addbf2d20`, passed **1,120 tooling tests,
with zero failures, errors or skips**. The baseline at `9740532` passed 1,075
tests; the continuation adds 45 tests, including real compiler-preprocessor
oracles, actual Make-generated stamp compatibility, file-backed rejection cases,
runner failure handling and retained-helper provenance. The working tree was
clean before and after the full run, and all captured project Python source
hashes remained unchanged. The
[verification packet](evidence/p01-compiler-records/verification.json) retains
the exact commands, source identities and results; subsequent documentation and
publication records do not relabel that execution as a test of another revision.

The identical implementation tree is published on `master` as
[`623544c`](https://github.com/baabi-boo/AI-GPU/commit/623544cdd51f9c70a4e2fcef29ed3b56d8cce3fe);
the [publication map](evidence/p01-compiler-records/publication-map.json) retains
the original local commit bytes and exact remote tree/parent verification.

Use the [compiler-record handoff](p01-compiler-records-handoff.md) for review dispositions,
delivery state and the continuation's actual assignment record. This work
preserved the accepted numerical packets and established no new GPU, vendor
`hw_emu` or physical-device result. At that earlier checkpoint, P01-A03 remained
blocked, P02 was `not_started`, and the next bounded action was vendor/platform
qualification. The later native-development sequence is recorded above.

The [completed execution ledger](p01-compiler-records-agent-execution.json)
records 60 distinct assignments in ten logical waves. Hosted
[Project Governance](https://github.com/baabi-boo/AI-GPU/actions/runs/43790120429)
also passed all 1,120 tests on the published implementation. Its
[observation](evidence/p01-compiler-records/code-ci-final.json) keeps the general
CI workflow's still-queued state separate from that successful result.

## Implemented P01 work

The [P01 runbook](p01-baseline-runbook.md) supplies the reproduction sequence.
The implementation contains:

- An immutable [toolchain lock](../../ci/project/p01_toolchain.lock.json) and
  [bootstrap](../../ci/project/baseline_bootstrap.py) for the minimal RV64 tool
  set, with verified archive identities, bounded extraction and install receipts.
- A [six-case matrix](../../ci/project/p01_baseline.json) and strict
  [loader](../../ci/project/baseline_matrix.py), preserving catalog provenance,
  dimensions, random seeds and inherited numerical tolerances.
- [Source/tool/build inventory](../../ci/project/baseline_inventory.py) and
  [bounded process execution](../../ci/project/baseline_process.py), retaining
  exact identities, logs, failures and resource-stop reasons.
- A [sequential runner](../../ci/project/baseline.py) with read-only planning,
  fresh output directories, atomic progress records, effective configuration
  checks and CPU-reference success-marker checks.
- Independent tooling tests for provenance, matrix integrity, shell-token
  rejection, resource limits, descendant cleanup, archive safety and failure
  retention. Passing these tests does not demonstrate GPU numerical correctness.

| Frozen workload | Dimensions | Observed SimX / processor RTL results |
|---|---|---|
| FP16 → FP32 GEMM | `M=N=K=64` | `pass` / `pass` |
| BF16 → FP32 GEMM | `M=N=K=64` | `pass` / `pass` |
| TF32 → FP32 attention | `N=32, D=16, c=8, t=8` | `pass` / `pass` |

Each pair explicitly selects **TFR tensor and STD scalar arithmetic**. SimX
remains a software model. Processor `rtlsim` and supplemental full-AFU `xrtsim`
remain distinct from vendor `hw_emu`, physical FPGA execution and silicon.
Attention uses SS operands for both GEMMs. The unused `WGMMA_RS` command macro
does not establish RS coverage; the [erratum](evidence/p01/attention-operand-erratum.md)
preserves and corrects the original matrix's descriptive error.

## Historical reviewed execution packet

The GPU source checkout is pinned to
**`03181532b81fe95b1cfeac2ffb25d8597af689b2`**, separately from the evolving
baseline tooling published at **`e9c9ac01f93b0d84915340999100260f2599ec44`**.
All six executing helper snapshots match that implementation commit. Source/tree,
recursive submodule and generated-build identities are retained. The toolchain
tag `v3.0.2` resolves to immutable commit
`e3db4bcdf819a17f618ad9fc2472f8f7dea3192b`; the lock covers 18 archive parts,
**720,873,529 compressed bytes**.

| Observation | Outcome and boundary |
|---|---|
| Pinned source, recursive submodules and minimal RV64 tool provisioning | Prepared; inventory checks passed against the clean execution checkout |
| Memory-model dependencies, kernel library and host runtime | Built successfully; this does not prove a GPU workload result |
| Initial FP16 SimX attempt with GCC 14.2 | Failed during compilation of pinned spdlog/fmt with `-Werror=dangling-reference`, before the numerical workload ran; the failed command and log are retained |
| Dedicated GCC 11.3 compiler and completed numerical cases | Compiler smoke and all three paired workloads passed their CPU-reference checks |
| First FP16 processor-RTL build | Stopped because the supplied Verilator Makefile expected an absent `ccache` executable; the runner now explicitly sets `OBJCACHE=''`, and the bounded direct-compile retry passed. Both attempts are retained |
| Frozen six-case numerical matrix | [P01-A02 accepted](evidence/p01-native.json): all six cases pass; review reconciled 15 command logs, 18 configuration snapshots and 41 exported artifacts |
| Separate fresh generated-build smoke | [P01-A01 accepted](evidence/p01-build.json): fresh FP16 SimX generated build, five successful commands and zero reference errors; reused dependency libraries remain explicitly pinned |
| Supplemental full-AFU `xrtsim` smoke | [Pass](evidence/p01/xrtsim/report.json): four successful commands and all 16 integer reference points; vendor `hw_emu` remains a separate obligation |
| Historical source-root project/tooling checks | The reviewed baseline revision passed 346 tests and governance validation; this is not the current continuation's test count and does not certify numerical execution |
| Full vendor XRT `hw_emu` | Blocked by missing vendor tools/platform; no P01-A03 pass is claimed |
| Synthesis, physical FPGA and silicon qualification | Not performed by this baseline continuation |

The execution budget uses two compile workers, a 15 GiB free-disk reserve,
6 GiB sampled process-group RSS and bounded logs/time. Host available-memory
observations do not certify a cgroup limit; the execution environment does not
expose that limit. Keep this limitation in the packet.
The baseline's final [resource observation](evidence/p01/resource-observation.json)
records no budget stops, a highest sampled process-group RSS of **3,494,166,528 bytes
(about 3.25 GiB)**, and **53.48 GiB free disk** after all three packets completed.
Simulation durations and these host-resource measurements do not establish
physical accelerator performance.

The [historical packet](evidence/p01/history/README.md) retains failures and old
instrumentation with [raw-to-published hash mappings](evidence/p01/history-manifest.json).
The [implementation review](evidence/p01-review.md) records concrete findings,
independent corrections and acceptance reviews. The [P01 handoff](p01-handoff.md)
records the delivered scope and remaining vendor-integration obligation.

## Offline packet verification continuation

The published [offline packet verifier](p01-packet-verification.md) implements
P01-T06 evidence checks: original-byte verification, a separate unsigned
inventory, and an explicit published-export mode. It also adds a bounded
[CI consistency check](../../ci/project/check_baseline_packets.py) for the
retained native and clean-build exports. Run from the source root:

```sh
python3 ci/project/check_baseline_packets.py
python3 ci/project/baseline_packet.py verify-export docs/project/evidence/p01/native \
  --require-native-records
```

The [packet continuation handoff](p01-packet-handoff.md) records the initial
`e9c9ac0` checkpoint, incorporation of baseline delivery `25ca2e6`, and published
implementation [22c545c](https://github.com/baabi-boo/AI-GPU/commit/22c545c632628f9da9f18ccf8fb512a8bfac7f81).
That historical immutable release checkout passed all 591 governance/tooling
tests, the project checker, preflight and both published-packet checks. The handoff records
exact identities, independent review and hosted CI observations. This
continuation performed no new GPU execution and grants no new acceptance.
The six-case and clean-build evidence above remain the reviewed execution record;
P01-A01/A02 remain accepted and P01-A03 remains blocked. Published verification
checks public bytes and retained records, without proving original log bytes or
the asserted redaction relationship.

The separate [packet continuation ledger](p01-packet-agent-execution.json)
records that historical delivery's actual assignments and dispositions. The
original P00 and P01 execution ledgers remain separate historical records.

## Vendor hardware-emulation preparation

The [hw_emu runbook](p01-hwemu-runbook.md),
[manifest contract](p01-hwemu-manifest.md) and
[preparation handoff](p01-hwemu-handoff.md) describe the read-only P01-T05
preparation route. Its implemented source includes:

- Read-only [inventory and planning commands](../../ci/project/hwemu.py).
  Inventory reports local prerequisites without invoking vendor tools. Planning
  validates a strict inert manifest, file hashes and a matching retained receipt,
  clean source/submodule identities, existing generated-build copies and compiler
  records, lean XRT settings and bounded input/resource observations.
- The corrected XRT INI hook path, `sw/runtime/xrt/xsim.tcl`, with debug mode off
  and the inherited profiling/trace options disabled. Waveforms require explicit
  debug configuration plus
  `VORTEX_XRT_WAVEFORM=1`; the environment flag alone does not enable debug mode.

A successful plan establishes input consistency only. It retains
`launch_ready: false`, `vendor_qualification_verified: false`,
`execution_performed: false`, `phase_complete: false` and P01-A03
`acceptance_outcome: blocked`. The planner launches no workload and does not
enforce the candidate's execution budget. Actual vendor compatibility, artifact
production provenance and separately supervised execution still require review.
That preparation continuation established no new GPU execution, vendor-emulation
result or physical measurement. At that checkpoint, P01-A01/A02 retained their
accepted evidence, P01-A03 remained blocked and P02 was `not_started`.

## Vendor integration tooling continuation

The [vendor XRT runner](../../ci/project/xrt_baseline.py) now implements the
prepared-artifact P01-T05 route. Its [guide](p01-xrt-integration.md) defines the
fixed RV64 integer smoke, pinned platform/runtime/artifact manifest, reviewed
build receipt, fresh host/kernel build and tracing-disabled direct launch.
Independent tooling tests exercise blocked prerequisites, provenance drift,
configuration mismatches, process failures and reference-result handling.
The [continuation handoff](p01-xrt-handoff.md) records verification and delivery.
The [review record](p01-xrt-review.md) documents the corrected findings; the
separate [execution ledger](p01-xrt-agent-execution.json) records **60 completed
assignments in ten waves of six**, without counting or changing the historical
P00/P01 and concurrent preparation assignments.

The combined implementation at `ae27591d1e4b7c9f2ec802c75fd6556b95a0483b`
passed **1,075 tooling tests, with zero failures, errors or skips**. The
[merge verification packet](evidence/p01-xrt-merge/merge-verification.json)
retains the exact source identity, test log and immutable-base R2 classification.
The working tree was clean before and after that run, and all 92 recorded
selected source hashes stayed unchanged. Later documentation and delivery
records are separate from this tested source checkpoint. The original
[875-test packet](evidence/p01-xrt-tooling/verification.json) and intermediate
1,071-test result remain historical observations at their own revisions.
The [publication map](p01-xrt-publication-map.json) distinguishes these local
execution identities from API-created GitHub commits with identical trees;
the actual test runs are not relabelled as later executions.

The two tools have separate manifest, receipt and report schemas; their shared
`schema_version: 1` does not make inputs interchangeable. The XRT runner requires
its own independently reviewed manifest/receipt and a fresh build directory,
constructs fixed commands and does not consume a `hwemu.py` candidate. There is
no automatic adapter or promotion from a preparation plan to execution. The
later [compiler-record continuation](p01-compiler-records.md) resolves the
read-only planner's F1 compiler-glob follow-up and strengthens both inspectors.
That correction does not grant a preparation candidate launch readiness or
replace the execution runner's independent input review.

That vendor-tooling continuation found no vendor executables, vendor roots or
qualified platform/artifact packet. No vendor `hw_emu` job ran, and it left the
then-existing accepted native evidence and phase states unchanged. P01-A03
remains blocked; tooling tests or a read-only plan cannot supply its missing run.

## Next bounded action

**Next bounded action:** verify or configure exact private control delivery and
the public age recipient, obtain and verify the final published execution and
retention revision's own full strict Actions result under the
[checked environment](governance-runbook.md), and dispatch one
complete [manual hosted attempt](p06-hosted-warm-guide.md) on a runner that passes
unchanged capacity and native admission. The reconciled `622662ad` pass remains
base-revision evidence. Require the final published revision's own complete strict
invocation and retained original receipts. Preserve the earlier strict
results and first failure unchanged. Use the
[advisory readiness screen](evidence/p06-qualified-warm/runbook.md#read-only-readiness-screen)
to record input and resource observations without authorizing launch.
Follow the [execution and retention audit](p06-execution-retention-audit.md),
[retention contract](../designs/qualified_warm_retention_review_v1.md),
[tooling packet](evidence/p06-execution-retention/README.md) and
[qualified warm handoff](p06-qualified-warm-handoff.md).

Live provider secret configuration was not inspected. Private control delivery
and the public recipient were not supplied to this session, and no local
native admission is established.

After those prerequisites and the unchanged production admission checks are
satisfied, execute one complete fresh 24-process qualified warm attempt, preserve
its complete or explicitly partial original and confirm encrypted delivery.
After successful private decryption, validate and restore retained bytes with
the checked commands, independently replay the
complete native original from a separate trusted reader checkout, and evaluate
the frozen predicates. Retention success alone establishes no complete native
result or producer authentication. Retain all **792 launches and 25,344 exact
output words**, including excluded primes and warm-ups; a complete valid result
may reject the performance hypothesis. Pending reads remain a transient balance
outside the 40 cumulative components.

The old four-process proof rejects the changed current caller; preserving its
no-flag grammar does not make that proof admit current execution. Replay of
unchanged historical archives remains supported. The new route uses its own
explicitly selected, independently reviewed projection; no earlier archive is
promoted into a fresh warm result.

The fresh matched warm attempt retains **24 processes, 792 launches and 25,344
exact output words**, including excluded primes and warm-ups. Preserve all
[sampling/rejection rules](../designs/warm_workspace_benchmark_v1.md), the
[accepted cold baseline](evidence/p06-baseline/README.md), two build jobs, one
simulator worker, 15 GiB disk reserve and 4 GiB memory/RSS prerequisites.
All seven current provenance/lifetime qualification, readiness, warm and
acceptance fields stay false. Warm v1's unconditional
`P06-WARM-RV64-MPM-HIGH-HALF` block and
`absolute_no_wrap_bound="not_established"` remain unchanged.

P06-A02 still requires matching correctness, native RTL and applicable
parity/performance evidence. A03 requires a reviewed target budget and
synthesis/resource/timing reports. Neither local SimX provenance nor counter
qualification alone closes those gates. Preserve the inherited 267 → 283 DSP
finding, the RV64 area finding and P01-A03 vendor `hw_emu`. See the
[phase guide](phases/p06-performance.md) and [backlog](backlog.md).

**Completed parallel framework task:** preserve the accepted copying binding
and source-scoped [P05-A02/A03 decisions](evidence/p05-torch-replay/README.md).
P05 is `complete` for the two documented eager operators, six matmul signatures
and fixed model on the tested PyTorch/CPython/RV64 SimX configuration. Use the
[inert replay handoff](p05-torch-replay-handoff.md) for retained review;
any expansion of operators, environments or execution modes needs its own
contract and qualification. The [phase guide](phases/p05-framework.md) keeps
training, a full device backend and physical performance outside this result.

**Parallel blocked hardware task:** P01-T05 still needs a qualified vendor
release/platform, matching prepared `hw_emu` artifact packet and actual reviewed
DMA/launch/completion smoke through the [vendor integration guide](p01-xrt-integration.md).
Do not spend money, install oversized vendor tooling, claim a P01-A03 pass or close
P01 without the missing evidence. This work must be completed before P07.

## Preserved P00 history

P00 was authorized and merged through
[pull request 1](https://github.com/baabi-boo/AI-GPU/pull/1). The original source
baseline is `da55a516a48b49013724f697d3c12a48932b449f`; the reviewed source candidate
was `5a97e59ed95163c585106250194f816353d6ca4e`, tree
`9f65ae6e2bce7adeaec2432c11756510028c8bc0`. The reviewed PR head was
`bebef861742165db1d0d78352ac008b079a35fdd`, and the verified merge commit was
`106b01945d102eec169e68400b2cb8df985236cb`.

The [accepted delivery record](evidence/setup-accepted.json),
[merge observation](evidence/setup-merged.json),
[source validation](evidence/setup-validation.json),
[command log](evidence/setup-validation.log),
[independent review](evidence/setup-review.md),
[publication observation](evidence/setup-publication.json) and earlier
[blocked delivery record](evidence/setup-delivery.json) remain unchanged.
Their historical checks and workflow observations do not qualify P01.
The original [P00 agent ledger](agent-execution.json) records its 60 completed
assignments across 10 waves; it is not the ledger for this P01 continuation.
The separate historical [P01 ledger](p01-agent-execution.json) records the baseline
delivery's completed assignments. Neither historical ledger counts the current
hardware-emulation preparation; requested totals do not establish completion or
hardware evidence.
The protected README illustration, upstream attribution and inherited golden
results remain preserved; see the [baseline inventory](baseline.md).

## Required handoff for every continuation

Read [AGENTS.md](../../AGENTS.md), this page and the canonical roadmap against
the current checkout. Use the [handoff template](handoff.example.md) to record
exact changes, tested source/tooling identities, commands, results, not-runs,
review findings, publication state and one next bounded action. Update status
and phase evidence together. Preserve failures and never convert missing native
or integration evidence into a passing gate.

## Preserved baseline collaboration history

The historical [P01 execution ledger](p01-agent-execution.json) records **60 completed
distinct agent assignments across 10 logical waves**, scheduled with at most three
subagents active concurrently for the accepted baseline delivery. It does not
count assignments in later hardware-emulation or local-qualification continuations. The original
P00 ledger remains unchanged. The completed historical assignments support that
implementation and review; vendor A03 remains blocked independently of agent count.
