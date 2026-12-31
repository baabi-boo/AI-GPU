// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arena.hpp"
#include "resident_io.hpp"
#include "../aigpu_quant/affine.hpp"

#include <map>
#include <string>
#include <type_traits>
#include <vector>

namespace aigpu::blas::device {

using tensor::Metrics;

/// A target module defines a typed invocation(operation) overload alongside
/// the operation. Items count independent worker or whole-warp tasks.
struct Invocation {
  const char* entry;
  size_t items;
  Stage stage;
  bool whole_warp = false;
};

/// Synchronous Vortex2 launches on one RV64 tile context. The instance
/// retains per-worker reports, optional metrics and resolved kernel handles.
/// Keep the borrowed handles valid and serialize calls on each instance.
class Engine {
public:
  Engine() = default;
  Engine(Engine&&) noexcept = default;
  Engine& operator=(Engine&&) noexcept = default;

  static Outcome create(Context context, uint32_t max_blocks,
                        bool collect_metrics, Engine& result);

  Context context() const;
  uint32_t max_blocks() const;
  bool collecting() const;
  size_t resolved() const;

  template <typename Operation>
  Outcome run(const Operation& operation, Metrics* metrics = nullptr) {
    static_assert(std::is_standard_layout<Operation>::value);
    static_assert(std::is_trivially_copyable<Operation>::value);
    if (!state_ || (metrics && !collecting())) {
      return {Status::invalid_argument, Stage::validate};
    }
    Status status = operation.check();
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    Invocation program = invocation(operation);
    tensor::Launch<Operation> arguments;
    arguments.operation = operation;
    Outcome outcome = prepare(program, arguments.dispatch, arguments.metrics);
    if (!outcome.success()) {
      return outcome;
    }
    status = arguments.check();
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    wmma::detail::Entry* entry = nullptr;
    outcome = resolve(program, entry);
    if (!outcome.success()) {
      return outcome;
    }
    outcome = entry->run(state_->context, arguments, state_->reports, program.stage);
    if (!outcome.success() || !collecting()) {
      return outcome;
    }
    auto& host = state_->readback;
    uint32_t workers = arguments.dispatch.workers();
    outcome = state_->statistics.read(state_->context, 0, host.data(),
                                       workers * sizeof(Metrics), Stage::read_statistics);
    if (!outcome.success()) {
      return outcome;
    }
    uint32_t failed = UINT32_MAX;
    Metrics total;
    status = arguments.summarize({host.data(), workers}, failed, total);
    if (status != Status::ok) {
      return {status, Stage::read_statistics, VX_SUCCESS, UINT32_MAX, failed};
    }
    if (metrics) {
      *metrics = total;
    }
    return {};
  }

private:
  struct State {
    Context context;
    uint32_t blocks = 0;
    wmma::detail::Allocation reports;
    wmma::detail::Allocation statistics;
    std::vector<Metrics> readback;
    std::map<std::string, std::unique_ptr<wmma::detail::Entry>> entries;
  };
  std::unique_ptr<State> state_;

  Outcome prepare(Invocation program, kernels::Dispatch& dispatch, Buffer& metrics) const;
  Outcome resolve(Invocation program, wmma::detail::Entry*& entry);
};

/// Convert a packed device tensor directly to a different representation
/// with fresh output scales, retaining the output in an arena slot.
Outcome convert(Engine& engine, const Arena& source, size_t from, Arena& destination,
                size_t to, Metrics* metrics = nullptr);

} // namespace aigpu::blas::device

namespace aigpu::tensor {

inline blas::device::Invocation invocation(const Convert& op) {
  return {"aigpu_convert", op.output.chunks(), blas::device::Stage::quantize};
}

} // namespace aigpu::tensor
