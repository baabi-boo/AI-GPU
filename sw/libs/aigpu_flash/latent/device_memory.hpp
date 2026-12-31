// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "plan.hpp"
#include "reverse_plan.hpp"
#include "runner.hpp"

namespace aigpu::flash::latent {

/// Device mirror of a validated transpose. This index refers to a
/// particular table epoch and can survive repeated backward passes.
class DeviceReverse {
public:
  DeviceReverse() = default;
  DeviceReverse(DeviceReverse&&) noexcept = default;
  DeviceReverse& operator=(DeviceReverse&&) noexcept = default;

  static Outcome upload(const Engine& engine, const ReversePlan& plan, DeviceReverse& result) {
    ReverseIndex host = plan.index();
    if (!engine.context().device || host.absent()) {
      return {Status::invalid_argument, Stage::validate};
    }
    DeviceReverse next;
    auto size = plan.size();
    next.device_ = engine.context().device;
    next.allocation_ = std::make_unique<blas::wmma::detail::Allocation>();
    Outcome outcome = next.allocation_->allocate(engine.context(), size.total);
    if (!outcome.success()) {
      return outcome;
    }
    auto storage = next.allocation_->buffer();
    auto& index = next.index_;
    index.epoch = host.epoch;
    index.count = host.count;
    Status status = storage.subrange(0, size.offsets, index.offsets);
    if (status == Status::ok && size.links) {
      status = storage.subrange(size.offsets, size.links, index.links);
    }
    if (status != Status::ok) {
      return {status, Stage::address};
    }
    outcome = next.allocation_->write(engine.context(), 0, host.offsets.as<const uint32_t>().data,
                                      size.offsets, Stage::upload);
    if (!outcome.success()) {
      return outcome;
    }
    if (size.links) {
      outcome = next.allocation_->write(engine.context(), size.offsets,
                                        host.links.as<const Reference>().data, size.links,
                                        Stage::upload);
      if (!outcome.success()) {
        return outcome;
      }
    }
    result = std::move(next);
    return {};
  }

  bool matches(const Engine& engine) const {
    return allocation_ && engine.context().device == device_;
  }

  ReverseIndex index() const & {
    return allocation_ ? index_ : ReverseIndex{};
  }

  ReverseIndex index() const && = delete;

  size_t bytes() const {
    return allocation_ ? allocation_->buffer().bytes : 0;
  }

private:
  vx_device_h device_ = nullptr;
  std::unique_ptr<blas::wmma::detail::Allocation> allocation_;
  ReverseIndex index_;
};

/// The engine and runtime device must outlive this allocation. Tensor
/// planes are byte-addressable, while the attention workspace contains
/// separate naturally aligned records and FP64 partials.
class DeviceMemory {
public:
  DeviceMemory() = default;
  DeviceMemory(DeviceMemory&&) noexcept = default;
  DeviceMemory& operator=(DeviceMemory&&) noexcept = default;

  static Outcome allocate(const Engine& engine, const Plan& plan, DeviceMemory& result) {
    if (!engine.context().device || !plan.ready()) {
      return {Status::invalid_argument, Stage::validate};
    }
    DeviceMemory next;
    next.device_ = engine.context().device;
    next.tensors_ = std::make_unique<blas::wmma::detail::Allocation>();
    Outcome outcome = next.tensors_->allocate(engine.context(), plan.tensor_bytes());
    if (!outcome.success()) {
      return outcome;
    }
    const auto& inner = plan.attention();
    if (inner.bytes()) {
      outcome = Workspace::allocate(engine, inner.grid(), plan.training(), inner.budget().parameters,
                                    inner.workspace_parts(), next.attention_);
      if (!outcome.success()) {
        return outcome;
      }
    }
    if (next.bytes() != plan.bytes()) {
      return {Status::incomplete, Stage::allocate};
    }
    Status status = plan.bind(next.tensors_->buffer(), next.attention_.tape(), next.views_);
    if (status != Status::ok) {
      return {status, Stage::address};
    }
    result = std::move(next);
    return {};
  }

  bool matches(const Engine& engine) const {
    return tensors_ && engine.context().device == device_;
  }

  Storage views() const & {
    return tensors_ ? views_ : Storage{};
  }

  Storage views() const && = delete;

  const Partitions* split() const & {
    return attention_.split();
  }

  const Partitions* split() const && = delete;

  size_t bytes() const {
    return tensors_ ? tensors_->buffer().bytes + attention_.bytes() : 0;
  }

private:
  vx_device_h device_ = nullptr;
  std::unique_ptr<blas::wmma::detail::Allocation> tensors_;
  Workspace attention_;
  Storage views_;
};

} // namespace aigpu::flash::latent
