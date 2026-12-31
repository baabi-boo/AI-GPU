# B2 software integration handoff

This page records the work merged in [PR #28](https://github.com/baabi-boo/AI-GPU/pull/28).
See [subsequent integration](b2-integration.md) for current results and
the [software guides](b2-software-guides.md) for runnable examples.

## Measured scope

The [ADR-007 tracker](../../ci/project/b2_program_tracker.py) measured
**392,043** production lines and **446,932** separate verification lines
at `9f4623037`. This is **78.41%** of the 500,000-line minimum.
The initial checkout `54fbcecf6` had 147,948 and 342,441 respectively.
Both measurements use the same `96424fa` base and committed files.
The audit returned no errors, anti-bloat warnings or frozen-path violations.

| Sector | Lines at `9f4623037` |
|---|---:|
| Bootstrap | 9,712 |
| RTL and silicon | 127,178 |
| SimX | 7,711 |
| Compiler | 61,630 |
| Kernels | 76,150 |
| Driver and runtime | 61,610 |
| Frameworks and tools | 48,052 |

These are local preparatory increments. Wave 16 is still in progress.
The [ledger](b2_program_ledger.json), acceptance criteria and release
requirements are unchanged. P01-A03 still requires vendor XRT `hw_emu`.
No board, silicon, foundry or external maintainer approval is implied.

## What runs

| Revision | Component and evidence | Scope |
|---|---|---|
| `12544371a` | [Typed tensor graphs](../designs/b2_compiler.md), interchange and evaluation. 32 host tests passed. | Python and NumPy |
| `a5c748af1` | [Stream and pool runtime](../designs/b2_runtime.md). Stream and memory tests passed. | C++ host |
| `d3cd6ebfe` | [Quantization and INT8](../designs/b2_kernels.md). 6,135,355 conversion checks, 721,005 cold-pair checks, four host captures and 2,678 device checks passed. | Host and 15 RV64 SimX launches |
| `7280e5a39` | [Grouped WMMA](../designs/b2_kernels.md#warp-matrix-products). 545,971 packing, 9,311,225 scheduling, 1,884 repacking and 222,625 device checks passed. | Host with UBSan and RV64 SimX |
| `d936ad55d` | [Compilation and checkpoints](../designs/b2_compiler.md). 83 compiler, 15 checkpoint and 12 SDK tests passed, including shared concatenation with 1,024 consumers. | Host, simulated DXA transport fixtures |
| `e2183c93a` | [Graph replay, strided tensors, host paging and trace export](../designs/b2_runtime.md#graphs-and-capture). Seven binaries plus live trace validation passed, including separate ASan with UBSan and TSan runs. | C++ host |
| `401302dbb` | [Counter and DXA profiles](../designs/b2_profiler.md). 49 tests passed. Nine matching SimX runs yielded 276 measurements. Eight rejection controls passed. | Host, native SimX and offline inspection |
| `a65c27276` | [Linear algebra and activation derivatives](../designs/b2_kernels.md). Host UBSan suites passed 208,694, 457,660, 187,737 and 1,236 checks. The device image passed 940 checks. | Host and RV64 SimX |
| `00aae7b33` | [Native runtime](../designs/b2_runtime.md). Seven host suites and trace validation passed. Device tests exercised storage reuse, six command-processor batches, 80 pitched DMA operations, two split-K INT8 projections and failed event dependencies. | Release tests passed. See shutdown caveat below. |
| `7c43e7d87` | [RV64 lowering](../designs/b2_compiler.md). 102 compiler, 15 weight and 12 SDK checks passed. Six injected device errors and recovery, projection replay and 131 generated scalar stages passed. | Host and RV64 SimX |
| `e1b9bfe1c` | [Trace debugger](../designs/b2_debugger.md). 46 tests passed. Checked 244 PCs across nine RV32 and RV64 ELF images against LLVM. Matched 76 fetched words, 1,024 instructions and 960 lane accesses in a native capture. | Host and RV64 SimX debug capture |
| `82065cf73` | [Local-memory wakeup regression](../../tests/unittest/lmem_wakeup/). Timing and functional regressions passed. Three RV32 catalog checks passed. | SimX and RTL simulation |
| `6db1c92be` | [DNN kernels](../designs/b2_kernels.md). Five host suites and 682 device checks passed for reductions, normalization, softmax and weighted loss. | Host with UBSan and 16 RV64 entries |
| `57ebd6bab` | [Paged KV cache](../designs/b2_serving.md). 27 tests including grouped attention, local windows, rotary embeddings, prefix reuse and transactional appends passed. | NumPy |
| `2da028932` | [Runtime C interface](../designs/b2_runtime.md). Five C17 clients checked 162 exports and imports. | Release, ASan with UBSan and separate TSan |
| `daa3570c4` | [Posted writes](../../tests/unittest/simx_posted/). The direct simulator leak stopped reproducing. The RV32 catalog checks remained unchanged. | SimX and RTL simulation |
| `56b75f8b5` | [Cooperative tiles](../designs/b2_compiler.md). 135 compiler, 15 weight and 12 SDK tests passed. Six tile variants, tuning, overflow recovery and scalar lowering passed. | Host and RV64 SimX |
| `b2e436972` | [Continuous batching](../designs/b2_serving.md). 60 tests passed including speculative verification, sampling, prefix reuse, admission and rollback. | NumPy |
| `20dcf4f85` | [Tiled attention](../designs/b2_kernels.md). 103,872 host checks and 315 device checks passed. | Host with UBSan and 12 RV64 forward and backward entries |
| `305d8ac0e` | [Local model loading](../designs/b2_serving.md). 73 tests and nine Transformers comparisons passed. | Host CPU |
| `151809614` | [Native runtime C interface and decompression](../designs/b2_runtime.md). Checked 168 host-only and 246 extended exports, 24 kernel launches including seven batches and 11,425,719 standalone DE cycles. | Host, RV64 SimX and Verilated `VX_de_top` |
| `0acc0767e` | [Paged attention](../designs/b2_kernels.md). 1,695,429 host checks, C17 bindings, 311 RV64 checks and a ctypes exercise passed. | Host with UBSan and RV64 SimX |
| `50adfe9bb` | [Native paged decoder](../designs/b2_serving.md#rv64-attention-inside-the-decoder). 24 calls across three small local decoders passed. | Host decoder with RV64 SimX attention |
| `b82d77b88` | [Worker and tokenization](../designs/b2_serving_text.md). 101 default tests and six optional Tokenizers checks passed. | Host |
| `52e3e8e48` | [WMMA lowering](../designs/b2_compiler.md). 162 compiler, 15 checkpoint and 12 SDK checks passed. Two device schedules passed including overflow recovery. | Host and RV64 SimX |
| `ff76dfb1a` | [Collective plans and graph operations](../designs/b2_runtime.md). Six suites passed 1,292,744 checks. | Host logical ranks |
| `7aa70e415` | [Completion API](../designs/b2_http.md). Four unconstrained text completions, guided chat and ten concurrent async streams passed with the OpenAI 2.9.0 client. | Local loopback |
| `f48aaba3b` | [Listener shutdown](../designs/b2_http.md). Reproduced body truncation and retested with 100 blocked model requests and 30 forced partial responses. | Host |
| `1340c6b1e` | [Latent attention](../designs/b2_kernels.md). Forward, gradient, layout and folding suites passed 21,390 host checks. C17, 665 RV64 checks and ctypes passed. | Host with UBSan and RV64 SimX |
| `7874aa834` | [C and NumPy collectives](../designs/b2_runtime.md). Verified 32 exports, 71,264 C checks, 21 Python tests and two optional dtype tests. | Host logical ranks |
| `efd94412a` | [Compressed KV](../designs/b2_latent.md). Four additional CPU reference comparisons and 20 native attention calls passed. | Host decoder with RV64 SimX attention |
| `f829b1bf1` | [Local decoder commands](../designs/b2_serving_cli.md). 165 serving tests passed, including a subprocess HTTP request and shutdown. Compressed native generation matched all five host token IDs and accepted two draft tokens. | Host and RV64 SimX attention |
| `d232feea1` | [Routed experts](../designs/b2_kernels.md). Ranking, capacity, dispatch, pullback and storage tests passed 213,725 checks. The RV64 image passed 780 checks. | Host with UBSan and RV64 SimX |
| `037844050` | [Local process collectives](../designs/b2_runtime.md). Stream exchange, failures, workers, split groups and distributed graph execution passed 2,644,594 checks per build. | Linux host, release, ASan with UBSan and separate TSan |
| `4ef16ba6b` | [Parallel decoder](../designs/b2_parallel.md). 173 default tests, 20 integration tests and 13 Transformers comparisons passed. | Host collective library and optional RV64 SimX attention |
| `8caebfa9c` | [Triton-style programs and DXA](../designs/b2_compiler.md). 170 compiler, 15 checkpoint, 12 SDK and 29 frontend tests passed. Seven JIT examples verified output, plus an overflow rejection. | Python and RV64 SimX |
| `fae7dbfd1` | [Gated experts](../designs/b2_kernels.md). 276,910 forward, 4,074 gradient, 1,774 workspace and 615 device checks passed, plus C17 and Python clients. | Host and RV64 SimX |
| `2ef1fc739` | [Serving dispatcher](../designs/b2_serving_text.md). Reproduced the stale active count after cancellation. Both targeted cases passed 55 repetitions each. | Host |
| `ad605846c` | [Sparse decoders](../designs/b2_serving_experts.md). 184 default tests, 216 routing variants, nine Transformers comparisons and three small SimX decoder comparisons passed. | Mixed CPU and RV64 SimX |
| `b2da6571c` | [Measured kernel tuning](../designs/b2_compiler.md). 170 compiler, 15 checkpoint, 12 SDK and 63 frontend tests passed. Matrix and atomic candidates, persistent selection and two-workload deployment replay passed. | Host and RV64 SimX |
| `595de4d31` | [PyTorch PrivateUse1 device](../designs/b2_torch.md). 31 build, device, RNG and storage tests plus both examples passed, including eight concurrent threads. | Host, GCC 14 and PyTorch 2.9.1+cpu |
| `34973956f` | [Resident collective jobs](../designs/b2_runtime.md). 843,287 host checks and 160 verified launches across two- and three-process groups passed. | Host transport, RV64 SimX, ASan with UBSan on host clients and separate host TSan |
| `75cf015a8` | [Fused derivatives](../designs/b2_kernels.md). 97 operator checks, C17 clients and finite-difference comparisons for six operations and for grouped and tied expert gradients passed. | Host and RV64 SimX |
| `26d515b2b` | [Weighted objectives](../designs/b2_kernels.md). 3,320 layout and reduction checks passed with C17 controls and finite differences for logits and normalized dense targets. | Host and RV64 SimX |
| `5a7597c0d` | [PyTorch operators and AMP](../designs/b2_torch.md). 60 tests and three documented examples passed. The suite checks overlap before mutation and compares training steps to CPU references. | Host PrivateUse1, PyTorch 2.9.1+cpu |
| `877680a44` | [Distributed collectives](../designs/b2_distributed.md). 78,290 C17 checks, 55 exports, 40 Python tests and two optional dtype controls passed. The portable ABI repeated 71,264 checks, 32 exports and 21 Python tests. | Linux host processes |
| `75c9a0f33` | [Grouped attention training](../designs/b2_kernels.md). 283,266 projection and allocation checks passed. Direct, split and broadcast derivatives passed the C17 and ctypes comparisons. | Host and RV64 SimX |
| `97897b1a1` | [Autograd bindings](../designs/b2_torch_kernels.md). 25 host tests, an example and two gradient graphs covering projection, normalization, experts and classification passed. | Host and RV64 SimX with staged tensors |
| `a24f5afc9` | [Attention pullback](../designs/b2_torch_attention.md). 35 host tests, an example and all three outputs and eight derivatives of a masked attention graph passed. | Host and RV64 SimX |
| `4eb5a970c` | [Microscaling and model rewrites](../designs/b2_compiler.md). 214 compiler, 18 SDK, 12 project and 67 frontend tests passed. All 56 scalar stages agreed exactly, six malformed cases rejected and a subsequent run succeeded. | Host and RV64 SimX |
| `e42c26f2d` | [Runtime partitions](../designs/b2_runtime.md). 4,096 placement comparisons, bidirectional copies, quarantine and recovery passed. Seven C17 clients covered 198 exports. The native build covered 276 exports with eight clients and 24 kernel launches. | Host logical partitions and RV64 SimX native clients |
| `c39210e02` | [Module training](../designs/b2_torch_layers.md). 11 module tests and a training example passed, including frozen weights and FP32 adapter export under BF16 autocast. | Host and RV64 SimX kernels, host optimizer |
| `0eb687768` | [Optimizer plans](../designs/b2_kernels.md). 36,541 checks, C17 controls and mixed-group updates with global clipping, state and overflow handling passed. | Host and RV64 SimX |
| `8e6a126a5` | [Native optimizer bindings](../designs/b2_torch_optimizer.md). 16 tests, the example and a four-step comparison passed. The maximum parameter difference was below 6 × 10⁻⁸. One step skipped an injected infinity. | Host and RV64 SimX |
| `fb25a0298` | [Delayed quantization](../designs/b2_kernels.md). 1,706,315 calibration and encoding checks, C17 clients and the ctypes codebook and history comparisons passed. | Host and RV64 SimX |
| `dbd9550df` | [Precision streams](../designs/b2_torch_precision.md). 14 host tests and the example passed. Two NVFP4 steps and an E4M3FN forward with MX E2M3 upstream agreed with host encoding. | Host and RV64 SimX |
| `a47951da1` | [Linux device control](../designs/b2_driver.md). 35,560 mock checks per release, ASan with UBSan and TSan build, C++ client, 32-bit UAPI checks and offline module link passed. | Linux mock endpoint and Debian 6.12.117 headers |
| `a99d098ea` | [Packed matrix kernels](../designs/b2_kernels.md). 123,678 planning and reduction checks, C17 clients and independent derivative comparisons passed. | Host and RV64 SimX |
| `b285612b7` | [Packed training](../designs/b2_torch_packed.md). 16 tests and two examples passed. The three-step FP8 projection updates matched PyTorch exactly, with a separate NVFP4 shared-batch gradient error below 1.5 × 10⁻⁸. | Host and RV64 SimX, PyTorch 2.9.1+cpu |
| `cd1ab8ab7` | [Native MX programs](../designs/b2_compiler.md). Four formats matched physical TFR replay on a 9 × 11 × 67 problem. The device rejected six invalid input sets, then accepted a zero-scale run. | Host and RV64 SimX, bank model |
| `ae4551ce7` | [Score gradients](../designs/b2_kernels.md). 105,233 host sharding checks and 846 simulated DNN checks passed after rebuilding the changed records. | Host and RV64 SimX |
| `e44132a62` | [Driver storage](../designs/b2_driver.md). 946,408 checks passed in each of release, ASan plus UBSan and TSan, with C++17 and ILP32 ABI checks. | Mock and offline Linux 6.12.117 module build |
| `963b596df` | [Distributed updates](../designs/b2_torch_distributed.md). 34 reference and collective tests passed on the final sparse-option change. The two-process run checked 45 collective submissions on each rank. | Linux local sockets and PyTorch 2.9.1+cpu |
| `d166950a1` | [Embeddings](../designs/b2_kernels.md#embeddings-and-variable-length-bags). C17, 16,206 routing and layout checks and five simulated requests passed. | Host and RV64 SimX |
| `afbe3afd9` | [Tagged transfers](../designs/b2_torch_distributed.md#point-to-point-transfers). 34 distributed tests and a two-process run with 47 collectives and eight directed messages per rank passed. | Host, CPU and logical PyTorch devices |
| `52428e432` | [Tensor arithmetic](../designs/tensor_numerics_v1.md). Skipping alignment for zero FP8 products removed an invalid shift. 1,024 UBSan cases, 98 unchanged FP16/BF16 fixtures and four MX simulations passed. | Model and RV64 SimX |
| `48aa6472a` | [Driver dispatch](../designs/b2_driver.md). Queue lifecycle, ring generations, fault replay and asynchronous teardown passed in 960,176 checks per build. | Mock and offline Linux module link |
| `85eedf528` | [Embedding training](../designs/b2_torch_embedding.md). 116 host tests and two examples passed. Three sparse training steps and a packed maximum pullback agreed with dense PyTorch. | Host and RV64 SimX |
| `88a8ce1a2` | [QKV transforms](../designs/b2_kernels.md#packed-qkv-normalization-and-learned-rotary-tables). 32,828 checks, C17 and 135 host scenarios passed. Default and cached binaries matched. | Host and RV64 SimX |
| `be1c0729b` | [Compiler WGMMA](../designs/b2_compiler.md). 381 host tests and 24,576 oracle checks passed. SS8, RS16 and SS32 each produced 1,085 values. Mixed-format execution and error recovery passed. | Host and RV64 SimX |
| `9b62aeee4` | [Projected attention](../designs/b2_torch_qkv.md). 231 host tests and two examples passed. All three streams and eight derivatives agreed with the dense reference within 6 × 10⁻⁷. | Host and RV64 SimX |
| `ede7afa2f` | [Driver health](../designs/b2_driver.md). 1,000,255 checks per release, ASan with UBSan and TSan build passed. C++17, ILP32, four examples and a module link passed. | Mock and offline Debian 6.12.117 headers |
| `0e8fe3172` | [Vocabulary objective](../designs/b2_kernels.md). C17, 1,392 plan checks, 170 host cases and five simulated cases plus fault recovery passed. | Host and RV64 SimX |
| `9d6cf546b` | [Chunked training](../designs/b2_torch_lm.md). 249 host tests and two examples passed. Two simulated head updates matched dense PyTorch within 2.39 × 10⁻⁷. | Host and RV64 SimX |
| `fc57ec370` | [Feed-forward training](../designs/b2_kernels.md). 67,571 checks, C17, host and simulated forward and derivative comparisons passed. Both build modes produced identical binaries. | Host and RV64 SimX |
| `23eec245b` | [Driver bridge](../designs/b2_runtime.md). 3,991,458 checks per release, ASan with UBSan and TSan build plus 1,197 checks with three affine kernel launches passed. | Host queue mock and RV64 SimX |
| `52c3e3a69` | [Local decoder training](../designs/b2_torch_decoder.md). 267 tests and two examples passed. One update used 36 kernel calls including 12 pullbacks. All 18 gradients agreed with the reference within 6.6 × 10⁻⁷. | Host and RV64 SimX |
| `a6c0f4cfb` | [Online attention compilation](../designs/b2_compiler.md). 313 compiler, 18 SDK and 77 frontend tests passed. Simulated single and triple buffering agreed with the reference within 6 × 10⁻⁸ over 564 stores each. | Host and RV64 SimX |
| `16a75ad52` | [Selective scan](../designs/b2_kernels.md#selective-state-space-scan). C17 and 660,946 checks passed, along with host complex-step comparisons and simulated derivatives. | Host and RV64 SimX |
| `98801e4c0` | [Fused decoder branches](../designs/b2_torch_feedforward.md). 282 tests and two examples passed. The simulated branch produced identical forward values and all 11 derivatives agreed within 1.2 × 10⁻⁷. | Host and RV64 SimX |
| `0fe0d9855` | [Partition evidence](../designs/b2_driver.md). 1,000,255 base and 103,208 optional checks per release, ASan with UBSan and TSan build passed. The Linux module linked separately. | Software-only mock with transient OpenSSL keys, offline Debian 6.12.117 headers |
| `5efc024f4` | [Configuration staging](../../configure). Six staging cases, header and generated-tree tests passed. 584 file hashes and modes matched a baseline build. | Local out-of-tree build |
| `7c78efbf7` | [Causal convolution](../designs/b2_kernels.md#streaming-causal-convolution). C17, 286,761 plan and indexing checks, and host and device gradients passed. Default and cached image and library hashes matched. | Host and RV64 SimX |
| `99e9f8384` | [Streaming recurrent layers](../designs/b2_torch_sequence.md). The 301-test PyTorch run and four tiny Mamba-2 comparisons passed. The separate native example checked 13 gradients. | Host and RV64 SimX |
| `10767ae31` | [Frozen weights](../designs/b2_kernels.md#portable-image-format). C17, 114,440 C++ checks, GPTQ import, projections, gradients and cache lifetime passed. Clean and cached builds matched. | Host and RV64 SimX |
| `650c384dc` | [Sharded feed-forward layers](../designs/b2_distributed.md#tensor-parallel-feed-forward-layers). 17,977, 6,363 and 12,862 host checks per build. Two cooperating RV64 ranks exercised uneven shards and overflow rejection. | Release, ASan with UBSan, TSan and SimX with host communication |
| `79c58f6f3` | [PyTorch compilation](../designs/b2_torch_compile.md). 326 framework tests and both examples passed. Native classifier and attention programs replayed from cache. | Host and RV64 SimX |
| `ddeed46ce` | [Gated delta memory](../designs/b2_kernels.md#grouped-gated-delta-rule-and-gated-linear-attention). C17, 328,489 C++ checks, ctypes and replay comparisons passed. | Host and RV64 SimX |
| `40beae13b` | [Fused normalization](../designs/b2_compiler.md#fused-row-normalization-and-activation-packing). 354 compiler, 18 SDK, 12 project and 83 DSL tests passed. 41 compiler and six schedule tests passed again after a shape fix. | Host and RV64 SimX |
| `07a10edbb` | [Lossless evictions](../designs/b2_driver.md#evicting-managed-pages-with-lossless-backing). 1,016,046 checks plus the C++ client per build. The optional suite added 103,208 checks. | Mock driver, release, ASan with UBSan, TSan and offline Kbuild |
| `34d0d05f1` | [Spatial convolution](../designs/b2_kernels.md#grouped-depthwise-and-transposed-convolution). C17, 63,033 C++ checks, 228 independent host cases and simulated device comparisons passed. | Host and RV64 SimX |
| `bc4397384` | [Low-bit PyTorch](../designs/b2_torch_weights.md). 350 framework tests, two examples and nine calls on each backend passed. | Host and RV64 SimX |
| `5b30a4d58` | [Working-set service](../designs/b2_driver.md#working-set-fault-service). 1,826,504 checks per build and 103,208 additional checks with the optional provider. C++17, ILP32 and the offline Linux module build passed. | Mock driver, release, ASan with UBSan and TSan |
| `73738c835` | [Patches and pooling](../designs/b2_kernels.md#window-extraction-overlap-add-and-pooling). Two C17 clients, 4,932 patch and 564,099 pooling checks and independent Python comparisons passed. | Host and RV64 SimX |
| `c5bfe4310` | [Grouped delta training](../designs/b2_torch_delta.md). 362 framework tests, two examples and four offline Qwen3-Next mixer comparisons passed. | Host and RV64 SimX |
| `90ee06969` | [Routed expert compilation](../designs/b2_compiler.md#routed-expert-layers). 383 compiler, 18 SDK and 88 DSL tests passed. After a correction to host work accounting, 29 compiler and five DSL cases passed. | Host, RV64 SimX and cached schedule replay |
| `1b68eff5d` | [Page-aware runtime](../designs/b2_runtime.md#managed-cache-and-pressure). 4,047,817 host checks and 14,007 native integration checks passed, including four simulated affine launches. | Mock driver and RV64 SimX |
| `b8550f2ff` | [Spatial training](../designs/b2_torch_vision.md). 382 framework tests and two examples passed. The final 21 convolution tests include both BatchNorm axis regressions. | Host and RV64 SimX |
| `c3f2f55f0` | [Weighted patches and pooling](../designs/b2_torch_patches.md). 400 framework tests, two examples and 39 focused tests passed after correcting extrema index staging. | Host and RV64 SimX |
| `62f7abeb7` | [Indexed scatter and separable resize](../designs/b2_kernels.md#unpool-and-separable-resize). C17, 135,600 scatter checks, 348,296 resize checks and Python integration passed. | Host and RV64 SimX |
| `88f8917c2` | [Pyramids and reconstruction](../designs/b2_torch_resize.md). 418 framework tests, two examples and 57 focused tests passed, including exact blend endpoints. | Host and RV64 SimX |
| `2935763e0` | [Affine and grid kernels](../designs/b2_kernels.md#grid-sampling-and-affine-coordinates). C17, 67,506 checks and host and device Python calls passed. | Host and RV64 SimX |
| `579ba3e9d` | [Trainable warps](../designs/b2_torch_grid.md). 437 framework tests and two examples passed. The 76-test follow-up includes exact odd-frame identities. | Host and RV64 SimX |
| `c76e77d51` | [Structured sparse matrix instructions](../designs/b2_compiler.md#structured-sparse-matrix-instructions). 419 compiler, 18 SDK and 92 DSL tests passed. Direct and staged sparse schedules matched physical replay. | Host, RV64 SimX and cached JIT replay |
| `ed9f91408` | [Historical fixture checks](../../ci/project/test_p06_pinned_measurement_fixture.py). 44 fixture, exporter and contract tests and a separate 125-test qualification suite passed. | Synthetic tests, unchanged proofs |
| `fa8a59eb4` | [Image normalization](../designs/b2_kernels.md#image-normalization-and-running-statistics). C17, 10,768 plan and arithmetic checks and Python calls for all four normalization modes passed. | Host and RV64 SimX |
| `2d031f166` | [Sparse checkpoints and migration](../designs/b2_runtime.md#sparse-checkpoints-and-migration). 1,833,591 driver, 4,050,219 runtime and 14,031 native checks passed. The optional provider added 103,208 checks. | Mock endpoint, offline Linux module build and six RV64 SimX launches |
| `c13cbeeb8` | [Standard PyTorch layers](../designs/b2_torch_dispatch.md). 459 framework tests passed. Later runs covered 60 focused tests, 17 final spatial dispatch tests and two examples. | Host and RV64 SimX |
| `ad30c9752` | [Channel normalization](../designs/b2_torch_channel.md). The final 20 focused tests and both examples passed. Masked training and frozen evaluation exercised four calls including two pullbacks. | Host and RV64 SimX |
| `0cd20039a` | [C17 software DRM client](../designs/b2_runtime.md#c17-software-drm-client). The release build passed 16 clients and checked 315 exports. | Host software device |
| `84ae09828` | [Grouped deformable convolution](../designs/b2_kernels.md#grouped-deformable-convolution). C17, 55,792 C++ checks and independent Python derivative comparisons passed. | Host and RV64 SimX |
| `7c4a39e60` | [Local model preparation](../designs/b2_torch_models.md). 499 framework tests and two examples passed. The 62-test follow-up checks shared weights, optimizer continuity, registration and running state. | Host ResNet and a smaller host and RV64 classifier |
| `362259e17` | [Python software-device client](../designs/b2_runtime.md#python-software-board-client). 33 tests and one example passed. Layout assertions cover 78 structures. | Linux LP64 host |
| `a7b02e567` | [Region pooling](../designs/b2_kernels.md#region-alignment-and-pooling). C17, 59,841 C++ checks and Python comparisons passed, including a corrected sub-bin midpoint case in the C and C++ suites. | Host and RV64 SimX |
| `59f947c84` | [Learned displacement fields](../designs/b2_torch_deform.md). 54 focused tests and both examples passed. | Host and RV64 SimX |
| `207ac77d2` | [Compiler convolution and adjoints](../designs/b2_compiler.md#grouped-convolution-and-its-two-adjoints). 445 compiler, 18 SDK and 96 frontend tests passed. The grouped training graph issued 56 WMMA instructions and stored 328 elements. | Host, RV64 SimX and JIT |
| `9eba05b17` | [Region feature extraction](../designs/b2_torch_roi.md). 45 focused tests and two examples passed. Cross-level routing preserves box order and gradients. | Host and RV64 SimX for the rotated box example |
| `47cb8fd42` | [Grouped cross-attention](../designs/b2_kernels.md#projected-cross-attention). C17, 108,058 geometry and scheduling checks, and an independent differentiation tape passed. | Host and 16 RV64 launches |
| `6d3efbab2` | [Compiled image layers](../designs/b2_torch_fx_vision.md). 46 tests and two examples passed. A half-precision encoder and decoder matched the rounded FP64 result in the forward and both pullbacks. | Host and RV64 SimX, including cached replay |
| `e506f87a1` | [Directional recurrence](../designs/b2_kernels.md#directional-recurrent-layers). C17, 75,029 C++ checks and scalar differentiation passed. Extreme candidate saturation retains the signed endpoint displacement. | Host and RV64 SimX |
| `c817579a9` | [Typed transfers and graph ports](../designs/b2_runtime.md#numpy-views-on-software-board-storage). 42 tests passed with standard types and again with optional low-precision types. | NumPy and software DRM |
| `5f94a310f` | [Differentiate TensorIR](../designs/b2_compiler.md#differentiate-and-compile-a-training-graph). 488 compiler, 18 SDK and 96 Triton checks passed. The 44-test follow-up covers both low-precision convolution adjoints. All six classifier results were exact. All eight decoder results passed with maximum error below 2.24e-8. | Host and two generated RV64 programs |
| `3836e3740` | [Compiled spatial normalization](../designs/b2_torch_fx_norm.md). 65 tests, then 22 focused tests and two examples passed. Two training steps and evaluation produced maximum error below 9.54e-7, including running statistics. | Host and five compiled RV64 invocations |
| `0ca7045de` | [CTC objective](../designs/b2_kernels.md#connectionist-temporal-classification). C17, 15,901 C++ checks and Python path enumeration passed. Coverage includes capped score differences under large shared biases. | Host and RV64 SimX |
| `fd517ed2f` | [Local tensor history](../designs/b2_runtime.md#file-backed-tensor-histories-on-linux). 26 tests and three Python client examples passed. | Trusted local Linux filesystem and software board |
| `2836f3b33` | [Trainable cross-attention](../designs/b2_torch_cross.md). 59 focused tests and two examples passed. The native comparison covered all 16 derivatives with maximum absolute error below 1.2e-7. | Host and RV64 SimX |
| `00eb43e95` | [Packed and streaming recurrence](../designs/b2_torch_recurrent.md). 71 tests and two examples passed. A projected bidirectional LSTM matched both outputs and 11 gradients. | Host and RV64 SimX |
| `613fc30c1` | [Transcript search](../designs/b2_kernels.md#transcript-search-and-forced-alignment). C17, 53,501 C++ checks and Python enumeration passed, including forced timing and constrained paths. | Host and RV64 SimX |
| `61c8e6a44` | [Sharded checkpoints](../designs/b2_distributed.md#sharded-software-board-tensors). 33 tests and one example passed, including three save participants, two restore processes and an axis change. | Unix sockets, software boards and host CCL |
| `43155bf4b` | [CTC training](../designs/b2_torch_ctc.md). 74 tests and two examples passed. A weighted example matched the reference loss, posterior, score gradients, weights and bias within 4.77e-7. | Host and RV64 SimX |
| `27421bc18` | [Compiled optimizer steps](../designs/b2_compiler.md#execute-a-resumable-optimizer-step). The 59 focused checks passed. Ten AdamW microsteps and two factored Adafactor steps matched reference execution across 1,038 stages. | Host, RV64 SimX and offline replay |
| `94fb18833` | [Transducer objective](../designs/b2_kernels.md#recurrent-neural-transducer-objective). C17, 54,417 C++ checks and Python comparisons passed for direct scores, joint projections and edge probabilities. | Host and RV64 SimX |
| `b353d291a` | [Replica transfers](../designs/b2_distributed.md#replication-and-reduction-of-managed-tensors). 23 tests and a Python example passed, including the optional low-precision encodings. | Host CCL with `ml_dtypes` |
| `3f9f0727c` | [Timed speech decoding](../designs/b2_torch_search.md). 69 tests and two examples passed. All three selected transcripts, frame paths and scores matched exhaustive search on the tiny fixture. | Host and RV64 SimX |
| `7dcba54b1` | [Short-time Fourier transforms](../designs/b2_kernels.md#short-time-fourier-analysis-and-synthesis). C17, 79,641 C++ checks and Python tests of analysis, synthesis, gap handling and pullbacks passed. | Host and RV64 SimX |
| `b951b248b` | [Fused transducer training](../designs/b2_torch_transducer.md). 62 tests and two examples passed. The loss, both posterior arrays and all six gradients agreed with monotone path enumeration within 4.77e-7. | Host and RV64 SimX |
| `6cf0d2baf` | [Mel analysis](../designs/b2_kernels.md#mel-spectra-cepstra-and-temporal-derivatives). C17, 71,431 C++ checks and Python comparisons passed for filter banks and temporal features. | Host and RV64 SimX |
| `28938d17b` | [Streaming Fourier transforms](../designs/b2_torch_spectral.md). 57 tests and two examples passed. Four native calls per backend compared analysis, synthesis, envelope and both gradients within 1.19e-7. | Host and RV64 SimX |
| `7aaac9bec` | [Sharded optimizers](../designs/b2_distributed.md#synchronous-sharded-optimizers). The 35 training tests, 33 managed tensor tests and one example passed. | Host CCL and software boards |
| `ac672597e` | [Projection adapters](../designs/b2_compiler.md#projection-adapters). 589 compiler, 18 SDK and 96 frontend tests passed, followed by 41 focused checks. Two updates each used 68 stages including six WMMA stages. | Host and RV64 SimX |
| `d8da7f9d8` | [Rational resampling](../designs/b2_kernels.md#rational-resampling-and-its-transpose). C17, 368,429 C++ checks and Python comparisons passed. | Host and RV64 SimX |
| `10f298125` | [Acoustic features](../designs/b2_torch_features.md). 54 tests and two examples passed. The fixed example matched both reference gradients exactly and the features within 1.78e-15. | Host and RV64 SimX |
| `6cd93a77b` | [Sharded embeddings](../designs/b2_distributed.md#row-sharded-embeddings). 38 tests and one example passed, including maximum-rank index pullbacks. | Host CCL |
| `b6ecbba8a` | [Sample-rate conversion](../designs/b2_torch_resample.md). 51 tests and two examples passed. The selected two-channel input matched the independent interpolation matrix and all four derivatives after rounding to FP32. | Host and RV64 SimX |
| `0aa841ec4` | [Energy normalization](../designs/b2_kernels.md#streaming-per-channel-energy-normalization). C17, 307,881 C++ checks and Python tests passed, including clipped maximum selection, reset and state gradients. | Host and RV64 SimX |
| `cbf9cd415` | [Sparse optimizers](../designs/b2_distributed.md#sparse-training-on-table-owners). 42 tests and one example passed, with sparse updates, precision checks and a three-to-two process restart. | Host CCL with `ml_dtypes` |
| `8fd513e37` | [Speech models](../designs/b2_torch_recognizer.md). 70 tests and two examples passed. Three forward and three backward calls compared a GRU, projection and CTC loss to PyTorch within 4.77e-7 including all seven gradients. | Host and RV64 SimX |
| `c6dc5e429` | [Distributed retrieval](../designs/b2_distributed.md#exhaustive-distributed-retrieval). 26 tests and an example passed, including candidate exclusions, hard negatives and a sparse parameter update. | Host CCL |
| `133879cda` | [Multi-adapter deployments](../designs/b2_compiler.md#route-live-batches-across-adapter-slots). 624 compiler, 18 SDK and 96 frontend tests passed. Dense and grouped convolution each exercised two revisions and four clients, with exact results after packing and replay. | Host and RV64 SimX |
| `0443c4601` | [Streaming energy controls](../designs/b2_torch_pcen.md). 59 tests and two examples passed. The fixed comparison reproduced both outputs, history and eight gradients exactly. | Host and RV64 SimX |
| `cfd419217` | [Bidirectional retrieval](../designs/b2_kernels.md#bidirectional-contrastive-retrieval). C17, 250,799 C++ checks and Python comparisons passed, including both directions and eight gradients. | Host and RV64 SimX |
| `e5185d344` | [Metric learning](../designs/b2_kernels.md#triplet-selection-and-metric-learning). C17, 48,149 C++ checks and Python tests passed for explicit and mined triples. | Host and RV64 SimX |
| `966bbc109` | [Contrastive training](../designs/b2_torch_contrast.md). 40 tests and two examples passed. The rankings matched and maximum error across loss and eight gradients was at most 4.66e-10. | Host and RV64 SimX |
| `87a22a377` | [Triplet training](../designs/b2_torch_triplet.md). 36 tests and two examples passed. The selected triples, loss and four derivatives matched the fixed reference exactly. | Host and RV64 SimX |
| `ed1cc3b1e` | [Distributed evaluation](../designs/b2_distributed.md#distributed-ranking-evaluation). 28 tests passed with and without `ml_dtypes`. Three processes evaluated twelve queries. The broader run passed 326 tests and 14 documentation examples. | Host CCL |
| `951fa459b` | [Incremental attention](../designs/b2_compiler.md#incremental-grouped-query-attention). 644 compiler, 18 SDK and 96 frontend tests passed. Two configurations each ran four dependent turns, including forks and four evictions. The FP32 context agreed within 1.50e-8 and BF16 matched exactly. | Host and RV64 SimX with host-supplied projections, positions and cache |
| `27935b7ca` | [Dynamic time warping](../designs/b2_kernels.md#differentiable-dynamic-time-warping). C17, 198,316 C++ checks and Python comparisons passed, including six derivatives. | Host and RV64 SimX |
| `50e7e08fc` | [Sequence alignment](../designs/b2_torch_alignment.md). 35 tests and two examples passed. The loss, visits and six gradients matched exhaustive path enumeration within 2.33e-10. | Host and RV64 SimX |
| `82e4cb093` | [Transducer search](../designs/b2_torch_transducer_search.md). 48 tests and one example passed, including ragged GRU and LSTM streams and competing prefixes under a large blank bias. | PyTorch host |
| `9f4623037` | [P06 descriptor ownership](../../ci/project/test_p06_pack_descriptor_ownership.py). Nine tests passed separately under `/tmp` and `/dev/shm`. | Linux host |

Check totals refer to assertions inside the named suites. The later suites
include prior coverage. They are neither additive test counts nor a full
[governance qualification](governance-runbook.md).

## Reproduce the checkpoint

From the source root, set `TOOLS` to the Vortex tool directory and `BUILD`
to a new out-of-tree directory. Use the [developer guide](developer-guide.md)
for dependencies. This run used Python 3.12, NumPy 2.3.5 and GCC 12 for
the timing simulator. GCC 14 hit a bundled fmt warning treated as an
error in this environment. The compiler warning policy is unchanged.

```sh
SRC=$(pwd -P)
python3 ci/project/b2_program_tracker.py --verify --json
mkdir -p "$BUILD"
cd "$BUILD"
"$SRC/configure" --xlen=64 --profile=aigpu-b2-tile \
  --osversion=ubuntu/focal --tooldir="$TOOLS"
export PYTHONPATH="$SRC:$SRC/python:$SRC/compiler"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
make -j1 -C hw
make -j1 -C sw/kernel
make -j1 -C sw/runtime stub simx
make -j1 -C tests/runtime_b2 run
python3 -m unittest discover -s "$SRC/tests/compiler" -p 'test_*.py'
python3 -m unittest discover -s "$SRC/tests/python/sdk" -p 'test_*.py'
python3 "$SRC/ci/project/test_aigpu_compiler.py"
make -j1 -C tests/libs/aigpu_moe_dnn quant-host
make -j1 -C tests/libs/aigpu_blas int8-host
make -j1 -C tests/libs/aigpu_gemm gemm-host
make -j1 -C tests/libs/aigpu_quant run-simx
make -j1 -C tests/libs/aigpu_gemm run-simx
make -j1 -C tests/tools/aigpu_prof run
make -j1 -C tests/tools/aigpu_dbg run elf
make -j1 -C tests/libs/aigpu_linear linear-host
make -j1 -C tests/libs/aigpu_linear run-simx
make -j1 -C tests/runtime_b2/native check-native
python3 "$SRC/tests/compiler/test_rv64_simx.py" --runtime "$BUILD"
make -j1 -C tests/unittest/lmem_wakeup run
make -j1 -C tests/libs/aigpu_dnn dnn-host
make -j1 -C tests/libs/aigpu_dnn run-simx
make -j1 -C tests/libs/aigpu_flash flash-host
make -j1 -C tests/libs/aigpu_flash run-simx
make -j1 -C tests/runtime_b2/capi check
make -j1 -C tests/runtime_b2/partition check
make -j1 -C tests/driver/aigpu_drm check
make -j1 -C tests/runtime_b2/drm check
make -j1 -C tests/runtime_b2/drm_native check-native
make -j1 -C tests/runtime_b2/capi_native check-native
make -j1 -C tests/runtime_b2/codec check check-port
python3 -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_*.py'
python3 "$SRC/tests/compiler/test_tile_simx.py" --runtime "$BUILD"
python3 "$SRC/tests/compiler/test_tune_simx.py" --runtime "$BUILD"
python3 "$SRC/tests/compiler/test_wmma_simx.py" --runtime "$BUILD"
python3 "$SRC/tests/compiler/test_block_load_simx.py" --runtime "$BUILD"
python3 -m unittest discover -s "$SRC/tests/python/triton" -p 'test_*.py'
python3 "$SRC/tests/python/triton/test_jit_simx.py" --runtime "$BUILD"
python3 "$SRC/tests/python/triton/test_tuning_simx.py" --runtime "$BUILD"
python3 "$SRC/tests/python/triton/test_microscale_simx.py" --runtime "$BUILD"
python3 "$SRC/tests/compiler/test_scaled_simx.py" --runtime "$BUILD"
make -j1 -C tests/ccl check
make -j1 -C tests/ccl/capi check
make -j1 -C tests/ccl/distributed check
make -j1 -C tests/ccl/transport check
make -j1 -C tests/ccl/device check-host check-native
export PYTHONPATH="$SRC/sw/ccl/python:$PYTHONPATH"
export AIGPU_CCL_LIBRARY="$BUILD/sw/ccl/capi/obj/release/libaigpu_ccl.so"
python3 -W error "$SRC/tests/python/aigpu_serve/ccl_reference.py"
make -j1 -C tests/libs/aigpu_moe moe-host all
make -j1 -C tests/libs/aigpu_paged paged-host all native
make -j1 -C tests/libs/aigpu_latent latent-host all native
make -j1 -C tests/libs/aigpu_experts experts-host all native
make -j1 -C tests/libs/aigpu_operators operators-host all native
export VORTEX_DRIVER=simx LD_LIBRARY_PATH="$BUILD/sw/runtime" VORTEX_CP_POLL_TIMEOUT_S=60
(cd tests/libs/aigpu_moe && ./moe_device)
for target in paged latent; do
  dir="$BUILD/tests/libs/aigpu_$target"
  (cd "$dir" && "./${target}_device")
  python3 "$SRC/tests/libs/aigpu_$target/test_native.py" "$dir/libaigpu_flash_native.so" "$dir/kernel.vxbin"
done
dir="$BUILD/tests/libs/aigpu_paged"
python3 "$SRC/tests/python/aigpu_serve/native_simx.py" "$dir/libaigpu_flash_native.so" "$dir/kernel.vxbin"
dir="$BUILD/tests/libs/aigpu_latent"
python3 "$SRC/tests/python/aigpu_serve/latent_simx.py" "$dir/libaigpu_flash_native.so" "$dir/kernel.vxbin"
dir="$BUILD/tests/libs/aigpu_experts"
(cd "$dir" && ./experts_device)
python3 "$SRC/tests/libs/aigpu_experts/test_native.py" "$dir/libaigpu_flash_native.so" "$dir/kernel.vxbin"
(
  export VORTEX_DRAM_MODEL=bank VORTEX_CP_POLL_TIMEOUT_S=240
  python3 "$SRC/tests/python/aigpu_serve/moe_device.py" "$dir/libaigpu_flash_native.so" "$dir/kernel.vxbin"
  cd "$BUILD/tests/libs/aigpu_operators"
  ./operators_device
  python3 "$SRC/tests/libs/aigpu_operators/test_native.py" ./libaigpu_flash_native.so ./kernel.vxbin
  python3 "$SRC/tests/libs/aigpu_experts/test_train.py" ./libaigpu_flash_native.so ./kernel.vxbin
  for suite in objectives attention optimizer delayed packed embedding qkv lm ffn ssm causal weights delta conv \
      patch pool unpool resize grid channel_norm deform roi cross recurrent ctc decode rnnt stft mel resample pcen \
      contrast triplet soft_dtw; do
    python3 "$SRC/tests/libs/aigpu_$suite/test_native.py" ./libaigpu_flash_native.so ./kernel.vxbin
  done
)
```

For the optional PyTorch and Linux checks use the linked design notes
at the listed revisions. The packed training image SHA-256 was
`628380a750ef76fba21651eb1749e77ad89518d0f487876e61ad7f2e0624d20e`.
Its three SGD steps used FP8 weight, input and gradient storage, FP32
arithmetic and host-backed loss evaluation. Loss decreased from 0.7141
to 0.2464 on a two-row fixture. The driver link used an empty PCI ID
table. No module was installed or loaded, and no PCI device was bound.

The embedding image SHA-256 was
`6df657628717e706890bff8e7cc18eafc01e6b7e647a76c50972aed916d1b4a9`.
Three weighted sparse updates lowered loss from 1.2174 to 1.0366.
The QKV image SHA-256 was
`c15d6d3f35b17bf80d94adde95bc1c26c56d5346b649a9890fb30571f73905bc`.
A second QKV run produced a ten-second command progress advisory
before completing successfully. The vocabulary loss image SHA-256 was
`fa38986fed2fdfc4b59ee008bbb4cf4fed1826fd983abd3629af8f518c9e0fbb`.
Weighted language-model head loss fell from 1.5775 to 1.5393.
Full training comparisons use small fixtures. Sequence preference and
multi-document isolation tests ran against the host library.

Six decoder configurations were compared with the local serving model.
Four tiny Transformers 4.57.6 comparisons covered Llama and Qwen2 with
both tied and independent heads. The largest parameter gradient error
was below 1.2 × 10⁻⁷. The separate simulated training example decreased
loss from 8.3980 to 7.9767. It used CPU orchestration and staged
operators, with ten-second command warnings during the run. The image
hashes below identify the separate native operator checks.

| Kernel | RV64 image SHA-256 |
|---|---|
| Feed-forward | `3d75b7b84849b1b74bd2024a3e6cbc511f3a718711ffd2836d025707c0c2442c` |
| Selective scan | `ed731c6611d8057c0e9919712c0989d43e166af8aaf8cc43f13c0ff3abc1d0f9` |
| Causal convolution | `d5a8494ef463754928787c531a1b76ee8455f6479154828d717dc5a031a94400` |
| Low-bit weights | `e0482b10dc99426ccb419d44e03d7201e3ebf865ab757aa8f02afc7ec041c05a` |
| Gated delta memory | `57a068c1b7708cabcdcb2e383fb1334d5fa8750d71f719c9825901b7d6fc6fb3` |
| Spatial convolution | `6f89a755eb08dcd1251530d7cf1e04a40f819cd319b00ab6e1cf3f4316f2d10b` |

The earlier score-gradient image emitted a 10-second command
processor advisory and completed within its configured 240-second
poll timeout. Use the [distributed test recipe](../designs/b2_torch_distributed.md#reproduce)
for the separate host-only PyTorch tests. With two microbatches per
worker, model parameters, gradients and momentum buffers matched
the full-batch CPU reference over five updates. Reference loss fell
from 0.3793 to 0.1907. PyTorch reported no built-in timing support for
the logical device.

The MX compiler run covered 247 compiler, 18 SDK, 12 project and 69
DSL tests. The 16 focused MX tests passed again after the diagnostic
bit position was corrected. A separate 16,384-case model comparison
covered MXFP8, MXBF8, MXFP4 and NVFP4. The four-format SimX program
retired 116,847 instructions. One result differed from sequential
scalar FP32 arithmetic by one ULP. Replay in the specified hardware
order matched all four results exactly.

The later WGMMA runs used a separate tile with `-DWGMMA_RS` on both
the kernel and SimX runtime, GCC 12 and the bank memory model. Run
`tests/compiler/test_wgmma_simx.py` and
`tests/python/triton/test_wgmma_schedule_simx.py` with `--runtime`
pointing at that build. Each layout matched five tensors exactly.
The largest GELU or SiLU difference was below 6 × 10⁻⁸.
These checks do not establish RTL cycle parity.

The integration run built the two applications with `all` and launched
`quant_device` and `gemm_device` with `VORTEX_DRIVER=simx` and
`LD_LIBRARY_PATH` set to the matching, separately built RV64 tile
`sw/runtime`. The grouped product image SHA-256 was
`a854effff01d11a9b0954f671ab708cadb64464b68e4012f641cdfcb71452890`.
Use a separate [PMU build](../designs/b2_profiler.md#native-counters) for
instrumented runs. Nine `demo -n16` runs matched at 5,856 instructions
and 10,326 cycles. Three `sgemm_tcu -m32 -n32 -k32` runs matched at
3,168 instructions and 2,121 cycles. No conversion of these cycle
counts to physical throughput has been established.

The linear, native runtime and tensor compiler runs used the same separate
RV64 tile simulator built before the local-memory change. The linear
image SHA-256 was
`c14e22129332fdf3c13367031bc6f34c42e536313bd62a643d609e02d2f6dbbf`.
For the compiler test, 119 of 131 outputs were bit-exact and the
remaining floating outputs passed with relative tolerance `2e-5` and
absolute tolerance `1e-6`. The run reported 1,839 items, 1,832 thread
completions, a sum of 55,877 MINSTRET and a maximum MCYCLE of 445,102.
Some long device submissions emitted 10-second progress advisories
before completing. The runtime host sanitizers and native device teardown
are separate results. LeakSanitizer reported 449,596 bytes in 2,320
allocations on the native path. A separate device open and release with
the original simulator reproduced shutdown leaks without the new runtime.
At `daa3570c4` a minimal open and close on the bank DRAM model went
from 240 direct bytes in two allocations to no reported leaks. The
native runtime passed with ASan and UBSan on that model. With default
Ramulator, the minimal case went from 943,424 to 943,064 bytes. All
4,731 remaining allocations were indirect. Treat default shutdown as
an open issue. No suppression was used.

The dense tile comparison matched four of six outputs exactly. The
maximum absolute error was `2.98e-8`. The optional [serving reference
test](../designs/b2_serving.md#independent-checks) compared all logits
at 11 positions for each of three chunk sizes, five greedy tokens and
repeated batched generation. Maximum absolute logit error was `1.79e-7`
against local CPU models. These small models check the checkpoint
formats and operator math. They do not measure throughput on large models.

For decompression, 220 raw and 297 framed records covered success and
error paths. A directed control confirmed that an invalid status or a
short successful output resets the port. The Verilated leaf test uses
assertions and checks consumption and output counts independently of
the software path. It does not test a board, a host PCIe interface or
the full memory system.

### Decoder and compiler comparisons

The direct WMMA schedule matched four of seven outputs bit for bit,
with maximum absolute error `1.49e-7`. The dedicated producer schedule
matched five of seven exactly with maximum absolute error `5.96e-8`.
The two schedules returned 112 and 416 receipts respectively. A mixed
projection matched exactly. Recovery after overflow and the native tuner
also ran on the RV64 tile profile.

For the native decoder runs, the shared simulator included the posted
write fix. The paged device image SHA-256 was
`83c42e2e98f95d96e1f6b34b9a8f9cc8e33559f35625ae3c20911fce57f49d25`.
The latent image was
`920061a3a495b3186c9bc2e58008cea0525e890f08348f8612ff391a1194b52f`.
These tests used the default DRAM backend. Some long commands emitted
progress advisories before returning successfully.

| Decoder | Cache format | Native calls | Largest absolute logit difference vs host |
|---|---|---:|---:|
| Llama | FP32 | 16 | 0 |
| Qwen2 with a sliding window | INT8 | 4 | 0 |
| DeepSeek V3 | expanded BF16 | 4 | 1.20e-7 |
| DeepSeek V2 | compressed FP32 | 16 | 2.39e-7 |
| DeepSeek V3 with a sliding window | compressed BF16 | 4 | 1.20e-7 |

Differences are rounded up. At six positions the two compressed
fixtures used 432 and 240 KV bytes respectively, compared with 1,296
and 648 expanded bytes. The low-rank widths differ. The CPU-only
compressed comparison with four locally initialized Transformers
checkpoints had maximum absolute error below `9e-8`. A separate
command-line run used a two-layer DeepSeek V2 fixture, a compressed
target and an expanded host draft with proposal width two. After a
fix to isolate simulator progress messages, the five output IDs were
`8,8,8,8,0` in both modes and the JSON records parsed intact. Device work
covers attention. The remaining decoder and service execute on the host.
These fixtures establish no throughput or full-model accuracy claim.

### Parallel decoder and kernel execution

The 13 parallel comparisons used CPU Torch 2.9.1 and Transformers
4.57.6. The nine expanded and four compressed tests completed 14,988
host collective calls and reported 13,805,952 payload bytes. Maximum
absolute logit errors were below `1.79e-7` and `8.95e-8` respectively.
An eight-rank decoder with two lanes, two expert owners and two stages
also reproduced the five IDs and both draft acceptances above, with
53 host collectives and 137 transfers. These logical ranks share one
process. Separate tests used trusted local processes over Unix sockets.

The compiler's larger scalar test compared 132 outputs, with 120 exact
matches. Both JIT matrix schedules used four DXA issue sites and two
WMMA sites and matched their references exactly. A 45-stage grouped
DXA kernel needed 934 configuration writes. The remaining 90 entries
of the 1,024-entry command ring cover submission and flushing. Serial
execution also passed at 48 stages with 1,008 configuration writes.

### Sparse decoders, gradients and process groups

The [gated expert comparisons](../designs/b2_serving_experts.md)
made 358 host calls with 1,296 assignments. The largest absolute logit
difference from Transformers was below `8.95e-8`. A separate bank-model
simulation used two attention calls and two expert calls each for
Qwen2-MoE and DeepSeek V2 and V3. Maximum absolute logit differences
from the host decoder were `5.97e-8`, `5.97e-8` and `1.20e-7` or less,
respectively. Shared expert branches ran on the host. The masked
capacity test disabled one of five tokens and dropped six of eight
requests. The operator image for the subsequent gradient tests had
SHA-256 `2b3012258de3c21bc085b34684f6de822a3650955fb564ac0308a955a5e241d4`.

The collective jobs used separate rank-local SimX processes, with
43 and 41 verified launches in the pair, then 23, 23 and 30 in the
triple. The image SHA-256 was
`567fd81db5fe51cabcce629aadbc5ffb8d8b06f452ad0a65c923d7e8088e6828`.
Payload exchange used host staging. No physical interconnect was
measured. For serial host-only storage, transfers, generator state
and checkpoint validation, follow the separate [PyTorch build and
test instructions](../designs/b2_torch.md).

### From PyTorch to the B2 training ABI

The [native comparisons](../designs/b2_torch_kernels.md#reproduce)
staged inputs through host memory. When given the RV64 image, each
session used SimX with bank memory. The PyTorch plugin used host
storage on two logical ordinals. The table gives maximum absolute
differences against independent graphs on PyTorch 2.9.1+cpu.

| Workload | Outputs | Gradients |
|---|---:|---:|
| Low-rank projection, normalization, log-softmax and SiLU | 2.99e-8 | 1.50e-8 |
| Routed classifier, three admitted and three dropped requests | 1.20e-7 | 1.87e-8 |
| Split attention, entropy and log-partition loss | 1.20e-7 | 1.79e-7 |

Three adapter steps yielded cross-entropy values of `0.69314718`,
`0.55581397` and `0.44566709` on both paths. The base matrix remained
zero. The ordinary PyTorch SGD update ran on the host. A separate C17
optimizer test used RV64 image SHA-256
`961ce2afbc2b998e9d0a2c338dc0f1df4b6b00c29acae13d1f29e62fe0551c2d`.
Some concurrent SimX runs printed ten-second command progress warnings.
They finished within the configured polling limit. These checks
establish numerical behavior only.

### Static graphs and retained weights

The compiled classifier retired 5,467 instructions forward and
11,004 backward across 23 and 47 launches. Its output matched
eager PyTorch exactly. All seven gradients agreed within 4.5 × 10⁻⁸.
The attention example used eight forward and 17 backward launches.
Its maximum output and gradient differences were below 1.2 × 10⁻⁷
and 2.4 × 10⁻⁷. Requiring compiled module cache hits reproduced both
comparisons. These programs used the separate WGMMA register-source
build described above.

The low-bit example used a 468-byte NF4 image with reordered columns,
exact overrides and three groups per row. Nine calls included four
pullbacks and a low-rank adapter. The largest difference against a
dense calculation on reconstructed weights was below 4.8 × 10⁻⁷.
Both backends reported 1,404 bytes of avoided copying and no remaining
images after release. This quantifies reuse, with no claim about
physical traffic or accuracy on a deployed model.

### Recurrent and spatial training

The [delta comparison](../designs/b2_torch_delta.md#checks) exercised
one forward and one pullback against an FP64 recurrence. The output,
terminal matrix memory and ten gradients agreed within 1.5 × 10⁻⁸.
Four separate offline comparisons used tiny random Qwen3-Next mixers
in Transformers 4.57.6. They exercised only the linear-attention block.

The [convolution comparison](../designs/b2_torch_vision.md#reproduce)
used a shared filter for a grouped, lowered encoder and an indexed
transposed decoder. Four calls included two pullbacks. Both outputs
and five gradients agreed within 7.46 × 10⁻⁹ of a separate FP64
PyTorch calculation. The [patch comparison](../designs/b2_torch_patches.md#reproduce)
used the same native pair and eight calls. The largest error across
its patch, fold, pooling and gradient results was below 6 × 10⁻⁸.

The [resize](../designs/b2_torch_resize.md#checks) and
[grid](../designs/b2_torch_grid.md#checks) examples each exercised two
forward calls and two pullbacks. The largest errors against FP64 were
below 1.5 × 10⁻⁸ and 4.8 × 10⁻⁷ respectively. A separate
[standard PyTorch model](../designs/b2_torch_dispatch.md#reproduce)
used convolution, average pooling, transposed convolution and bilinear
resize through the same grid-capable build. The model also used a
host reference SiLU. The eight native calls per backend agreed with
the FP64 model within 6 × 10⁻⁸ for the image and all four gradients.
Several simulated commands issued 10-second advisory messages and
then retired normally within the configured timeout.

The local Transformers 4.57.6 comparison used randomly initialized
ResNet weights. On the host, both standard dispatch and model adaptation
matched PyTorch training and evaluation, including gradients and buffers.
An adapted convolution, BatchNorm, SiLU and linear classifier ran eight
native calls on each backend, with maximum error below 2.4 × 10⁻⁷
against FP64. The deformable filter and rotated-region examples each
used two native calls. For those fixed inputs all outputs and five
and four gradients respectively matched the FP64 references rounded
to FP32. The two examples used different builds of the spatial library.

Keep each library and image paired. The recorded SHA-256 values are
specific to these builds.

| Example | RV64 image | Host library |
| --- | --- | --- |
| Delta | `57a068c1b7708cabcdcb2e383fb1334d5fa8750d71f719c9825901b7d6fc6fb3` | `c03ea4faea90bffe229b29ea9001db58f77aa09b108119ae91d98687b694f142` |
| Convolution | `19d7aef26747c1626a7317f278790f0202a4b36248a71f229fde7e6be6d8442f` | `1b076e5f32f617b6ac4d59f80355ba805b9065252b68e14238d5307aa3938277` |
| Resize | `55bf95d2736f1cc3d0baad491632f12b4556a7bb61c9f9a1eeb39862fe625ffa` | `0f984f956172891b57e11804709e25c1698cdb8f2ac3f3a333c45c1b52e33a45` |
| Grid and ATen | `2120280b2ebba4f0a4bc533c2602567999ce6be33755a116fdd4c936799aa7bd` | `bd218ed90fc22b54cec3de25f1e209530bcad5f32288ba98651b188842288f6f` |
| Normalization and classifier | `16a1ddf86ce30875106b68af6da98a7f82c1400092aef0989bd358798f0577b9` | `c5cb7a0c91a76ccc718df824335dfe2dc9f86e969bbccb82ace6bd1ee4712a7a` |
| Deformation | `a717d9630e4515099baf4c7bca5c7e1e3b3246b7de1161a38eea13dbb4690a6b` | `055d23936655918b736f3dad2cacc3f4e6948948f716de01fe467b13b2e4409c` |
| Rotated regions | `f406ab6791ac8cc9ed619bf313fb1da8778b83126f374757ff475b1bce1423fb` | `6a84a295249560d638c0471d5d44c97bdc8b27ea4c2df851571c585afaf3ef5c` |
| Cross-attention | `b44da408c186975aec133b3c2d11f6cfa15750e461c461da486b47ce3a30af5c` | `43cdc3784b25c87e0301a5eef74eeeeb69c3db84acc49590a7635f89da8ca82e` |
| Recurrence | `3db37b838c5e8176c23e849ae6a0b2320a1769ce457f7ff44d3ea8d585182042` | `2bfa1c4a566b725775add67e563d819d38f881092d19e0e1653f1d7f2d54a659` |
| CTC | `d54400949603e7f8b933628959e2e3baf91c3e5f097b324f2aec1cf777c62016` | `3569959d4401386e98e58e2d326b00f612d34dc46e6753acd3c5bbc20a51324f` |
| Search | `e89382b481f21413942677f6b38620a9d711cc6c80c78d7965cd738ad6558cef` | `0aad4589e4a96a4ef5c4483f0c02a9c0564876c8f0f32feca35ce307e22a6c61` |
| Transducer | `3df6d75705ff422bcc523a270af2585ad782a789e24d4a26661d36b95d53e481` | `21a3cf68add7bb8a8b2662bdf4f8a5bcaf9f78952da94e64c5de0af375866fab` |
| Fourier | `3657c580cbdc598d8dee39fd3dc0194b833c9a5ecfffff82e232074e0765095b` | `cf433084914a2d7082bace2ae278f9be9dca146ccb4bbc781ba5cafed7ce41c6` |
| Mel | `119fbcc491535b20f20ec9a0edc72cbe937b89cb29759f6ce3ed28251d9f3ede` | `02078d74efe9364bc4e4ecd792f3c2de43b1a89a43246a989704dac47715b116` |
| Resampling | `1f6c94181cdc47fc817bfd3a6de9156a3989df6420691cfd821340b55d46aa12` | `7fb3cbdc176d6dac5c27373f4d3a153c5a7cac730886446e146c1aaaa2cf357e` |
| Recognizer | `30598ee1ab4aea2826300ded0a4e92a4742b08c4b03920bf10b2e858a1f646e5` | `1d9d3ca44bff2b9059746ad997445ffac26c97dd9a53b9b0ac26754d71987bbc` |
| Corrected energy kernel | `8b4c59d64e0573f2a15fec459a13eb4d848f88aaedf5bb268a17826f176ee293` | `431124eef9eb91feca3040f8f72938a3a8676794a6ef7a3d6d6125c1034244c8` |
| Contrastive loss | `423e4b934d1dfcf1cb28e328aded17d6579a72543747ed91086f1d6b5dafc418` | `c9f9ae129dce2fa0eba54a3bd12d9bfcdd8b44f95ede6823f54d8419fb7714ac` |
| Triplet mining | `ee69cbcf6b92c1944b17ea6bf60ceca79b05380712c6bbf24639df8e0575e4c4` | `4922df0a3ade562925a86e0a938dff044c19074b24cf8570d10d10b5e257f086` |
| Dynamic time warping | `0fe17a92a8c30ddbc0a31febd16400c05a4c36588851058f2e22a6dfd471c2d2` | `bd59718ab8ab73b2c32ac8f00109641ff97a8a592be7b5006691006e73737fb1` |

The [training ABI setup](../designs/b2_torch_kernels.md) supplies
the library, dispatch plugin and matching image. Run these checks
with the bank simulator. The Python examples use small deterministic
inputs. Command-processor polling advisories occurred during several
examples. All four completed within the configured limit.
The full 684-test PyTorch host run passed in 207.619 seconds with
the Fourier-capable library. The first run loaded the earlier
emission interval code and reproduced the median regression.

```sh
export PYTHONPATH="$SRC/tests/python/aigpu_torch:$SRC/python:$SRC/compiler"
python -B -W error -m unittest -v test_recurrent test_ctc test_speech_decode test_transducer
for example in recurrent ctc search transducer; do
  python -B -W error "$SRC/tests/python/aigpu_torch/${example}_roundtrip.py"
done
```

The recognizer comparison used the earlier PCEN-capable image. Its
three operators do not use the energy kernel. For a fresh run, use
the newest matching pair. The sharded tests below use the distributed
CCL library and mock driver environment in the
[distributed guide](../designs/b2_distributed.md). Run from the
configured build tree with the appropriate Python environment for
each suite.

```sh
python -B -W error -m unittest -v test_spectral test_audio_features test_resample test_recognizer
python -B -W error -m unittest -v test_pcen test_contrast test_triplet test_alignment test_transducer_search
for example in spectral mel resample recognizer pcen contrast triplet alignment; do
  python -B -W error "$SRC/tests/python/aigpu_torch/${example}_roundtrip.py"
done
for suite in training managed embedding sparse retrieval evaluation; do
  PYTHONPATH="$SRC/tests/ccl/managed:$SRC/sw/runtime_b2/python:$SRC/sw/ccl/python:$PYTHONPATH" \
    python3 -B -W error -m unittest discover -s "$SRC/tests/ccl/$suite"
done
python3 -B -W error "$SRC/tests/compiler/test_adapters_simx.py" --runtime "$BUILD"
python3 -B -W error "$SRC/tests/compiler/test_routing_simx.py" --runtime "$BUILD"
python3 -B -W error "$SRC/tests/compiler/test_kv_simx.py" --runtime "$BUILD"
```

The final PyTorch host discovery run used PyTorch 2.9.1+cpu, the
dispatch plugin and the dynamic time warping pair. It passed 803
tests in 80.562 seconds. Set up the [native library](../designs/b2_torch_kernels.md)
and [FX paths](../designs/b2_torch_compile.md#native-execution) before running
`python -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_torch"`.
Simulator comparisons run separately. The latest operator library also
passed 35 earlier C17 client executables and 36 Python host clients.
Its 133 exported functions agreed with the declarations in 39 headers.

### Compiled residual training

Follow [the FX setup](../designs/b2_torch_compile.md#native-execution)
for the absolute build and cache paths. The convolution test uses a
direct warp schedule on the corrected RV64 tile simulator. The
residual test changes activations and module parameters between uses
of the same graphs. PyTorch 2.9.1 reports incompatible metadata for
some reduced-precision running buffers. The compiler rejects those
graphs before publishing a state change.

```sh
export PYTHONPATH="$SRC/tests/python/aigpu_torch:$SRC/python:$SRC/compiler"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -W error -m unittest -v test_fx_spatial test_fx_vision test_fx
python -W error "$SRC/tests/python/aigpu_torch/fx_conv_roundtrip.py"
python -W error "$SRC/tests/python/aigpu_torch/fx_spatial_roundtrip.py"
```

For the [native cross-attention test](../designs/b2_torch_cross.md#verification)
use the operator library and kernel image from a single build.
The simulated training example completed after command-processor
polling warnings. Its runtime does not demonstrate throughput.

## DXA copy parity

A delayed input wakes local memory when the port reservation is made.
Previously the idle check saw no delivered input and could return to sleep
before the packet arrived. Counting reserved entries keeps the component
awake. On an otherwise identical RV64 default build with DXA enabled,
a one-group copy had hit an eight-second command-processor timeout with
the original local memory. It completed after the change. Four and eight
groups retained exactly the original instruction and cycle counts.

| RV64 groups | Retired on both | SimX cycles | RTL cycles |
|---:|---:|---:|---:|
| 1 | 232 | 1,050 | 997 |
| 4 | 832 | 3,426 | 3,373 |
| 8 | 1,632 | 6,594 | 6,541 |

These are diagnostic runs of `dxa_copy -d1 -s0 N -t0 16` for `N` of
16, 64 and 128. The catalog gate uses RV32. In a separate default
build, without the tile profile, run the following with the tool
environment configured as in the developer guide.

```sh
"$SRC/configure" --xlen=32 --osversion=ubuntu/focal --tooldir="$TOOLS"
make -j1 -C hw
make -j1 -C sw/kernel
make -j1 -C sw/runtime stub
VX_XLEN=32 THREADS=1 OBJCACHE="" VORTEX_CP_POLL_TIMEOUT_S=30 \
  python3 -m pytest -s -q \
  'ci/test_runner.py::test_case[dxa:model_parity-copy:rtlsim]' \
  'ci/test_runner.py::test_case[dxa:perf_gate-copy-nt4:rtlsim]' \
  'ci/test_runner.py::test_case[dxa:perf_gate-copy-nt16:rtlsim]' -m dxa
```

The parity test retired 1,608 instructions on each simulator. SimX took
6,520 cycles and RTL took 6,467 cycles, a 0.82% gap against a 5% limit.
The four-thread and sixteen-thread RTL tests matched their original
baselines at 6,467 and 1,829 cycles respectively. No baseline was edited.

## Review and open work

Non-author reviewers examined each candidate before local integration.
The runtime reviewer checked the compiler and kernels. The compiler
reviewer checked the runtime. The kernel reviewer checked the profiler,
debugger and local-memory correction.
Findings corrected and rechecked included direct graph result bounds,
worker shutdown, ILP32 partition arithmetic, shared concatenation limits
and valid zero-cycle idle cores. Later fixes covered temporary lifetimes,
failed-event launch ordering, bounded BF16 conversion, inactive lane
writes, corrupt gzip inputs and overlapping allocation histories.
Further checks corrected cancellation in weighted cross-entropy,
batch memory limits, mutable draft state, a sanitizer link flag and
decompression abort handling. The native decoder checks also covered
exclusive session ownership and geometry validation. Subsequent reviews
found partial UTF-8 stream handling, missing early HTTP metrics, a
shutdown race and a public gradient traversal that needed to validate
its index. CLI checks reject incompatible options. Each correction has
a directed regression. Later checks covered the command ring bound,
small router losses, masked-token bounds, interrupted waits, parallel
KV sizing and input views that could exceed transport limits when
copied. Recent corrections covered reusable expert state, profile
timeout propagation, references to temporary plans, unchanged-size
stride changes and release of training scratch after failed uploads.
The latest checks caught a missing readback buffer in the host memory
estimate, overlap during gradient unscaling, adapter export under
autocast, tiny changes lost to cancellation in classification metrics
and missing scales on a packed conversion. Additional regressions
cover incomplete loss-scale policies, stale operator images after
source-list changes, overlapping PCIe capabilities and incidental
attributes on ordinary PyTorch projections.
Additional fixes covered cancellation in tied and dominant softmax
gradients, invalid transfer replies, empty CCL split strides, subgroup
identity during teardown and unsupported sparse reduction metadata.
Recent checks caught unstable normalized routing at very small scores,
gradient errors on tied extreme logits, cancellation in relative
attention scores and premature rounding in selective decay. Filter
and staging tests cover priority of template outputs and pruning a
build inside a source tree reached through a symbolic link.
More recent regressions cover affine zero-point ties, cancellation
in a normalized key prediction, one-row normalization shapes, view
aliasing, loss overflow and precision loss during format selection.
The expert host evaluator now computes the hidden vector once across
output stripes. A 4,097-column regression counts projection calls.
BatchNorm folding rejects ambiguous unbatched and channel-last logical
axes, while keeping batched channels-last memory formats available.
Recent regressions check packed sequence limits before copying,
empty transcript budgets, large grouped losses, optimizer clipping
flags and cancellation in a joint network's hidden adjoint. One
median boundary case discarded both sides of an occupied frame
distribution. Complementary sums now keep those decisions exclusive.
Later reviews caught FP16 gradient overflow across Fourier frames,
large polyphase allocations during crop selection, premature feature
expansion and an exponent derivative that lost a tiny bias. The
sparse optimizer now applies decoupled weight decay before subtracting
the update, preserving a small gradient on full decay. The compiler
reviewer checked the PyTorch changes, the kernel reviewer checked
the distributed tools and the runtime reviewer checked the compiler
and C++ kernels.
For the final series the runtime reviewer checked the retrieval and
alignment kernels, triplet bindings and transducer search. The kernel
reviewer checked incremental attention, distributed evaluation and
descriptor ownership. The compiler reviewer checked the remaining
PyTorch bindings. Corrections included preserving a small cosine
stabilizer, handling the zero hinge boundary, widening row stride
arithmetic and keeping residual scores under a dominant blank bias.
This internal review does not supply
a formal wave review, an external sign-off or a waiver.

The [P248 public build](dxa-cold-pair-replay.md) passed the cold build,
pair replay and INT8 client test targets. The live demo on the original
checkout exceeded its 230-second translation limit under Verilator 5.050,
including the serial-extended profile. A separate direct diagnostic build
with translation statistics completed translation in 333 seconds. Its
file runner can supply raw pin transcripts for decoder checks only. It
has no qualifying receipt. Keep the original time limit and repeat the
public demo on a host that meets it before claiming live client coverage.

The standalone diagnostic binary exercised nine successful cases and
nine injected second-read failures across two runs. Each successful
result matched the expected dense product. Each injected failure withheld
output. Under load, individual invocations in full-run attempts exceeded
the 45-second limit, so this does not establish an uninterrupted pass.

The first local governance rehearsal at `9d6cf546b` recorded errors
in the inherited-process timeout test and generated-tree setup, and
a failure in the machine filter timing check. The process test was
intermittent in isolation. No time limit was raised. A second clean
checkout at `5efc024f4` passed the generated configuration checks but
hit a 30-second timeout in the local helper identity test. The same
test passed separately in 17.7 seconds with a memory-backed temporary
directory. The first checkout also recorded a managed runtime setup
error and two generated benchmark setup errors. A third clean
rehearsal at `bc4397384` with memory-backed temporary storage also
recorded an inherited-process timeout error. Older synthetic P06
replays also read the live configure and two simulator sources after
they changed. The test fixtures now preserve all three original Git
blobs from `c0b44ce64`. Both frozen proofs still reject each of six
divergent live sources when substituted individually. These are local runs
on unpublished revisions. The second and third rehearsals were stopped
after errors to reduce contention. No rehearsal establishes qualification.

In a separate group of 455 qualified-warm tests, two cancellation
cases exceeded their readiness limits and two short-lived child tests
lacked the expected subprocess record. All four passed in an isolated
seven-test run with memory-backed temporary storage and unchanged
timeouts. Cancellation failures recurred in a larger rerun.
The next complete focused rerun of all 455 tests passed in 707.747
seconds with a memory-backed temporary directory and standard Python
bytecode cache. Another 60 tests passed together in 111.624 seconds,
covering subprocess collection, Git filtering, generated configuration,
managed runtime and benchmark compiler records. Time limits were
unchanged.

The original strict run at `9d6cf546b` finished with **six failures and
57 errors** across 5,918 tests in 18,032.072 seconds. Separate groups
of 44 P06 replay and exporter tests and 125 qualification tests passed.
Four of the six failures reproduced when a directory walk left a lower
file descriptor available. The revised test reserves intervening slots
to verify reuse of the exact closed descriptor at either path depth.
Production cleanup and admission rules are unchanged. Thirteen XRT
cancellation and formal parser tests passed with memory-backed
temporary storage and pinned Yosys. The B2 suite also passed all 223
tests with `W15_TEST_YOSYS` set to the pinned Yosys 0.69 executable
using `python3 -B -m unittest discover -s ci/project -p 'test_b2_*.py'`
from the source root. A full strict rerun is still required.

Next, compare waveform and precomputed inputs through a full update.
Keep host and native paths identified, investigate the remaining
Ramulator allocations and repeat the P248 demo on a suitable build host.
