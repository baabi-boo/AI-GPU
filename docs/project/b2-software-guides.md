# B2 software guides

Use these guides for entry points, dependencies and limits of the opt-in
software. The [software handoff](b2-software-handoff.md) ties individual
results to revisions through PR #28. See the [current integration](b2-integration.md)
for newer checks and [project status](status.md) for open gates.

## PyTorch, compilation and native kernels

- [PyTorch device](../designs/b2_torch.md)
- [Compiled training and exported models](../designs/b2_torch_compile.md)
- [Native autograd bindings](../designs/b2_torch_kernels.md)
- [Trainable transformer layers](../designs/b2_torch_layers.md)
- [Mixed-precision optimizer](../designs/b2_torch_optimizer.md)
- [Delayed scaling](../designs/b2_torch_precision.md)
- [Packed matrix training](../designs/b2_torch_packed.md)
- [Low-bit calibration and GPTQ](../designs/b2_torch_weights.md)
- [Sparse embedding training](../designs/b2_torch_embedding.md)

## Transformer training

- [Packed-document attention](../designs/b2_torch_qkv.md)
- [Chunked vocabulary loss](../designs/b2_torch_lm.md)
- [Training from local model weights](../designs/b2_torch_decoder.md)
- [Fused feed-forward blocks](../designs/b2_torch_feedforward.md)
- [Streaming state-space layers](../designs/b2_torch_sequence.md)
- [Gated delta mixers](../designs/b2_torch_delta.md)

## Vision and spatial operations

- [Tiled and transposed PyTorch convolution](../designs/b2_torch_vision.md)
- [Weighted patches and adaptive pooling](../designs/b2_torch_patches.md)
- [Image pyramids and resampling](../designs/b2_torch_resize.md)
- [Affine grids and trainable warps](../designs/b2_torch_grid.md)
- [Standard PyTorch layers on B2](../designs/b2_torch_dispatch.md)
- [Spatial normalization](../designs/b2_torch_channel.md)
- [Adapting a local model](../designs/b2_torch_models.md)
- [Deformable filters](../designs/b2_torch_deform.md)
- [Region alignment and multiscale pooling](../designs/b2_torch_roi.md)
- [Compiled image training](../designs/b2_torch_fx_vision.md)
- [Functional normalization and running state](../designs/b2_torch_fx_norm.md)

## Audio and sequence models

- [Encoder-decoder attention](../designs/b2_torch_cross.md)
- [Packed and streaming recurrent layers](../designs/b2_torch_recurrent.md)
- [CTC training](../designs/b2_torch_ctc.md)
- [Transcript search and timing](../designs/b2_torch_search.md)
- [Fused transducer training](../designs/b2_torch_transducer.md)
- [Streaming Fourier analysis](../designs/b2_torch_spectral.md)
- [Trainable acoustic features](../designs/b2_torch_features.md)
- [Sample-rate conversion](../designs/b2_torch_resample.md)
- [Acoustic encoders and speech objectives](../designs/b2_torch_recognizer.md)
- [Streaming energy normalization](../designs/b2_torch_pcen.md)
- [Transducer beam search](../designs/b2_torch_transducer_search.md)
- [Differentiable time alignment](../designs/b2_torch_alignment.md)

## Training, compilation and collectives

- [Contrastive training](../designs/b2_torch_contrast.md)
- [Triplet mining](../designs/b2_torch_triplet.md)
- [Distributed ranking evaluation](../designs/b2_distributed.md#distributed-ranking-evaluation)
- [Incremental grouped-query attention](../designs/b2_compiler.md#incremental-grouped-query-attention)
- [Multi-adapter inference](../designs/b2_compiler.md#route-live-batches-across-adapter-slots)
- [Sequence-owned attention histories](../designs/b2_compiler_decode.md)
- [Scalar maps and register budgets](../designs/b2_compiler_maps.md)
- [Device helpers, segmented scans and derivatives](../designs/b2_compiler_inline.md)
- [RV64 image inspection and compiler replay](../designs/b2_compiler_elf.md)
- [Cooperative row reductions](../designs/b2_compiler_fold.md)
- [Segmented prefix scans and streaming](../designs/b2_compiler_scan.md)
- [Session ranker](../designs/b2_distributed_ranker.md)
- [Planning table ownership](../designs/b2_distributed_rankplan.md)
- [Comparing placement changes](../designs/b2_distributed_rankcheck.md)
- [Exact scoring on a table owner](../designs/b2_distributed_owner.md)
- [Local restart benchmark](../designs/b2_distributed_rankbench.md)
- [Live training migration](../designs/b2_distributed_elastic.md)
- [Direct restore to new owners](../designs/b2_distributed_checkpoint.md)
- [Branching and inspecting training histories](../designs/b2_distributed_snapshots.md)
- [Sparse optimizer recovery](../designs/b2_distributed.md#sparse-training-on-table-owners)
- [Distributed retrieval](../designs/b2_distributed.md#exhaustive-distributed-retrieval)
- [Resumable compiled optimization](../designs/b2_compiler.md#execute-a-resumable-optimizer-step)
- [Distributed checkpoint recovery](../designs/b2_distributed.md#recovery-across-changes-in-rank-count)
- [Automatic differentiation](../designs/b2_compiler.md#differentiate-and-compile-a-training-graph)
- [Compiled convolution and gradients](../designs/b2_compiler.md#grouped-convolution-and-its-two-adjoints)
- [Sparse matrix compilation](../designs/b2_compiler.md#structured-sparse-matrix-instructions)
- [Routed expert compilation](../designs/b2_compiler.md#routed-expert-layers)
- [PyTorch distributed training](../designs/b2_torch_distributed.md)
- [Distributed collectives](../designs/b2_distributed.md)

## Language model serving

- [Local decoder commands](../designs/b2_serving_cli.md)
- [Paged decoder](../designs/b2_serving.md)
- [Rectangular checkpoint reads](../designs/b2_weight_windows.md)
- [Serving GPTQ and AWQ checkpoints](../designs/b2_serving_lowbit.md)
- [Fitting, calibrating and exporting low-bit projections](../designs/b2_serving_quantize.md)
- [Transferring cache pages](../designs/b2_serving_kv.md)
- [Prefill and decode workers](../designs/b2_serving_prefill.md)
- [Selecting prefixes under file and byte limits](../designs/b2_serving_placement.md)
- [Packed gated experts](../designs/b2_serving_experts.md)
- [Compressed DeepSeek attention](../designs/b2_latent.md)
- [Model parallelism with B2 collectives](../designs/b2_parallel.md)
- [Local completion API](../designs/b2_http.md)
- [Loading and composing PEFT adapters](../designs/b2_serving_adapters.md)
- [Serving mixed adapters](../designs/b2_serving_live.md)
- [Model aliases and live reload](../designs/b2_serving_manifest.md)
- [Token and regular expression constraints](../designs/b2_serving_guided.md)
- [Structured JSON generation](../designs/b2_serving_json.md)
- [Shared-prompt beam search](../designs/b2_serving_beam.md)

## Kernel libraries, runtime and tools

- [Tensor compiler and Triton-style kernels](../designs/b2_compiler.md)
- [Quantization and grouped matrix kernels](../designs/b2_kernels.md)
- [Embedding tables and bags](../designs/b2_kernels.md#embeddings-and-variable-length-bags)
- [Host and native runtime](../designs/b2_runtime.md)
- [Typed memory and queue transfers](../designs/b2_runtime.md#numpy-views-on-software-board-storage)
- [File-backed tensor histories](../designs/b2_runtime.md#file-backed-tensor-histories-on-linux)
- [Sparse checkpoints and migration](../designs/b2_runtime.md#sparse-checkpoints-and-migration)
- [C17](../designs/b2_runtime.md#c17-software-drm-client)
- [Python software-device clients](../designs/b2_runtime.md#python-software-board-client)
- [Linux driver and PCI mock](../designs/b2_driver.md)
- [SimX profiler](../designs/b2_profiler.md)
- [Trace debugger](../designs/b2_debugger.md)
- [HBM timing and trace replay](../designs/b2_simx_hbm.md)
- [Guarded transfers and background scrubbing](../designs/b2_simx_guard.md)
- [AXI traffic through guarded HBM](../designs/b2_simx_axi.md)
- [Network interfaces and open RTL issues](../designs/b2_simx_niu.md)
- [Routing and multicast](../designs/b2_simx_router.md)
- [Network control and telemetry](../designs/b2_simx_monitor.md)
- [Collective transport and standalone extension limits](../designs/b2_simx_collective.md)
