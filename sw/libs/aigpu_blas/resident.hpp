// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "pack_wmma.hpp"
#include "plan.hpp"

#include <vortex2.h>

#include <memory>

namespace aigpu::blas::wmma {

/// All three handles are borrowed from the same device. The module contains
/// the conversion, repacking and grouped GEMM entries for the tile profile.
struct Context {
  vx_device_h device = nullptr;
  vx_queue_h queue = nullptr;
  vx_module_h module = nullptr;
};

enum class Stage : uint8_t {
  none,
  validate,
  capability,
  allocate,
  address,
  resolve,
  upload,
  quantize,
  repack,
  multiply,
  reduce,
  clear,
  read_reports,
  read_statistics,
  read_results,
  publish
};

struct Outcome {
  Status status = Status::ok;
  Stage stage = Stage::none;
  vx_result_t runtime = VX_SUCCESS;
  uint32_t group = UINT32_MAX;
  uint32_t worker = UINT32_MAX;

  bool success() const {
    return status == Status::ok && runtime == VX_SUCCESS;
  }
};

/// A read-only, device-resident WMMA panel. Replacing a panel invalidates
/// pointers in earlier plans. Keep panels alive until the last use completes.
class Resident {
public:
  Resident();
  Resident(Resident&&) noexcept;
  Resident& operator=(Resident&&) noexcept;
  ~Resident();

  /// Upload a panel already prepared by the host.
  static Outcome upload(Context context, const Panel& source, Resident& result);

  /// Repack canonical quantized device planes without a host round trip.
  static Outcome repack(Context context, PanelInfo info, Buffer data, Buffer scales,
                        uint32_t max_blocks, Resident& result, Pruning* statistics = nullptr);

  /// Perform conversion and packing on the device from host FP32 data.
  static Outcome quantize(Context context, Side side, kernels::Matrix<const float> input,
                          quant::Specification spec, Policy policy, uint32_t max_blocks,
                          Resident& result, Pruning* statistics = nullptr);

  bool valid() const;
  vx_device_h device() const;
  PanelInfo info() const;
  PackedBuffers buffers() const;

private:
  struct Data;
  std::unique_ptr<Data> data_;
};

/// Supply an external device destination and bind immutable resident operands.
Status product(const Resident& left, const Resident& right, Destination output,
               Tiling tiling, Group& result);

/// A reusable uploaded table, scratch, report storage and resolved kernel.
/// Calls are synchronous and must be serialized on this instance.
class Prepared {
public:
  Prepared();
  Prepared(Prepared&&) noexcept;
  Prepared& operator=(Prepared&&) noexcept;
  ~Prepared();

  static Outcome prepare(Context context, const Plan& plan, uint32_t max_blocks,
                         Prepared& result);
  Outcome execute(Context context);
  Resources resources() const;

private:
  struct Data;
  std::unique_ptr<Data> data_;
};

/// For signed INT8 supply 'integers'. For other formats supply 'values'.
/// Exactly one output view is required. Every output is independent.
struct Projection {
  const Resident* left = nullptr;
  const Resident* right = nullptr;
  kernels::Matrix<float> values;
  kernels::Matrix<int32_t> integers;
  kernels::Matrix<const float> residual;
  kernels::Span<const float> bias;
  OutputTransform transform;
  Tiling tiling;
};

/// Stage host epilogue inputs and read back every logical result. Host output
/// views are modified only after all launches and readbacks have succeeded.
Outcome project(Context context, kernels::Span<const Projection> requests, uint32_t max_blocks);

} // namespace aigpu::blas::wmma
