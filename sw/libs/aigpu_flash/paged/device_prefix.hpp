// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "projection.hpp"
#include "runner.hpp"

namespace aigpu::flash::paged {

/// One device allocation for the lengths and packed prefix scan.
class DevicePrefix {
public:
  DevicePrefix() = default;
  DevicePrefix(DevicePrefix&&) noexcept = default;
  DevicePrefix& operator=(DevicePrefix&&) noexcept = default;

  static Outcome upload(const Engine& engine, const PrefixPlan& plan, DevicePrefix& output) {
    if (!engine.context().device) {
      return {Status::invalid_argument, Stage::validate};
    }
    Prefix input = plan.prefix();
    Status status = input.validate();
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    DevicePrefix next;
    next.storage_ = std::make_unique<blas::wmma::detail::Allocation>();
    next.device_ = engine.context().device;
    Outcome outcome = next.storage_->allocate(engine.context(), plan.bytes());
    if (!outcome.success()) {
      return outcome;
    }
    auto& mirror = next.prefix_;
    mirror = input;
    auto allocation = next.storage_->buffer();
    size_t first = input.batch.limits.bytes;
    size_t second = input.starts.bytes;
    status = allocation.subrange(0, first, mirror.batch.limits);
    if (status == Status::ok) {
      status = allocation.subrange(first, second, mirror.starts);
    }
    if (status == Status::ok) {
      status = mirror.check();
    }
    if (status != Status::ok) {
      return {status, Stage::upload};
    }
    outcome = next.storage_->write(engine.context(), 0, input.batch.limits.as<const Sequence>().data,
                                   first, Stage::upload);
    if (!outcome.success()) {
      return outcome;
    }
    outcome = next.storage_->write(engine.context(), first, input.starts.as<const uint32_t>().data,
                                   second, Stage::upload);
    if (!outcome.success()) {
      return outcome;
    }
    output = std::move(next);
    return {};
  }

  Prefix prefix() const & {
    return storage_ ? prefix_ : Prefix{};
  }

  Prefix prefix() const && = delete;

  bool matches(const Engine& engine) const {
    return storage_ && engine.context().device == device_;
  }

private:
  std::unique_ptr<blas::wmma::detail::Allocation> storage_;
  vx_device_h device_ = nullptr;
  Prefix prefix_;
};

} // namespace aigpu::flash::paged
