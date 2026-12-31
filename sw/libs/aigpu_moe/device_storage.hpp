// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "runner.hpp"
#include "storage.hpp"

namespace aigpu::moe {

/// A synchronous device owner for route construction, compact map,
/// pullbacks and optional local objectives. Keep the device alive
/// beyond the owner, and the owner alive beyond any returned views.
class DeviceStorage {
public:
  DeviceStorage() = default;
  DeviceStorage(DeviceStorage&&) noexcept = default;
  DeviceStorage& operator=(DeviceStorage&&) noexcept = default;

  static Outcome allocate(const Engine& engine, const Plan& plan, uint32_t sequences,
                          size_t budget, DeviceStorage& result) {
    if (!engine.context().device || !plan.ready()) {
      return {Status::invalid_argument, Stage::validate};
    }
    size_t local = 0;
    if (sequences) {
      Status status = Local::capacity(plan.spec(), sequences, local);
      if (status != Status::ok) {
        return {status, Stage::validate};
      }
    }
    size_t bytes;
    if (!kernels::checked_add(plan.size().total, local, bytes) || bytes > PTRDIFF_MAX) {
      return {Status::overflow, Stage::validate};
    }
    if (bytes > budget) {
      return {Status::insufficient_storage, Stage::validate};
    }
    DeviceStorage next;
    next.device_ = engine.context().device;
    next.plan_ = plan;
    next.storage_ = std::make_unique<blas::wmma::detail::Allocation>();
    Outcome outcome = next.storage_->allocate(engine.context(), bytes);
    if (!outcome.success()) {
      return outcome;
    }
    Buffer region = next.storage_->buffer();
    Status status = plan.bind(region, next.workspace_);
    if (status != Status::ok) {
      return {status, Stage::allocate};
    }
    if (sequences) {
      Buffer section;
      status = region.subrange(plan.size().total, local, section);
      if (status == Status::ok) {
        status = Local::bind(next.workspace_.tape, sequences, section, next.local_);
      }
      if (status != Status::ok) {
        return {status, Stage::allocate};
      }
    }
    result = std::move(next);
    return {};
  }

  bool matches(const Engine& engine) const {
    return storage_ && device_ == engine.context().device;
  }

  Workspace workspace() const & {
    return storage_ ? workspace_ : Workspace{};
  }

  Workspace workspace() const && = delete;

  Local local() const & {
    return storage_ ? local_ : Local{};
  }

  Local local() const && = delete;

  size_t bytes() const {
    return storage_ ? storage_->buffer().bytes : 0;
  }

  Outcome summary(const Engine& engine, Summary& output) const {
    if (!matches(engine)) {
      return {Status::invalid_argument, Stage::validate};
    }
    Summary value;
    Outcome outcome = storage_->read(engine.context(), 0, &value, sizeof(value), Stage::read_statistics);
    if (!outcome.success()) {
      return outcome;
    }
    Status status = value.check(plan_.spec());
    if (status != Status::ok) {
      return {status, Stage::read_statistics};
    }
    output = value;
    return {};
  }

  Outcome objective(const Engine& engine, Objective& output) const {
    if (!matches(engine) || local_.absent()) {
      return {Status::invalid_argument, Stage::validate};
    }
    Objective value;
    Outcome outcome = storage_->read(engine.context(), plan_.size().total, &value,
                                      sizeof(value), Stage::read_statistics);
    if (!outcome.success()) {
      return outcome;
    }
    Status status = value.check(plan_.spec(), local_.count);
    if (status != Status::ok) {
      return {status, Stage::read_statistics};
    }
    output = value;
    return {};
  }

  /// Read only the compact prefix into caller-owned host memory,
  /// then validate both directions of the permutation on the host.
  Outcome download(const Engine& engine, Buffer host, Map& output) const {
    if (!matches(engine)) {
      return {Status::invalid_argument, Stage::validate};
    }
    Map map;
    Status status = plan_.bind(host, map);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    Outcome outcome = storage_->read(engine.context(), 0, host.as<uint8_t>().data,
                                      plan_.size().map, Stage::read_results);
    if (!outcome.success()) {
      return outcome;
    }
    Metrics ignored;
    status = tensor::run_host(Audit{map}, 1, ignored);
    if (status != Status::ok) {
      return {status, Stage::read_results};
    }
    output = map;
    return {};
  }

private:
  vx_device_h device_ = nullptr;
  std::unique_ptr<blas::wmma::detail::Allocation> storage_;
  Workspace workspace_;
  Local local_;
  Plan plan_;
};

/// Upload a previously computed compact map without allocating the
/// full dense gate tape. Supports host scheduling and resident experts.
class DeviceMap {
public:
  DeviceMap() = default;
  DeviceMap(DeviceMap&&) noexcept = default;
  DeviceMap& operator=(DeviceMap&&) noexcept = default;

  static Outcome upload(const Engine& engine, const Map& host, size_t budget, DeviceMap& result) {
    if (!engine.context().device) {
      return {Status::invalid_argument, Stage::validate};
    }
    Plan plan;
    Status status = Plan::build(host.spec, SIZE_MAX, plan);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    if (plan.size().map > budget) {
      return {Status::insufficient_storage, Stage::validate};
    }
    Metrics ignored;
    status = tensor::run_host(Audit{host}, 1, ignored);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    DeviceMap next;
    next.device_ = engine.context().device;
    next.storage_ = std::make_unique<blas::wmma::detail::Allocation>();
    Outcome outcome = next.storage_->allocate(engine.context(), plan.size().map);
    if (!outcome.success()) {
      return outcome;
    }
    Buffer allocation = next.storage_->buffer();
    status = plan.bind(allocation, next.map_);
    if (status != Status::ok) {
      return {status, Stage::allocate};
    }
    Buffer sources[] = {host.summary, host.ranges, host.assignments, host.rows};
    Buffer destinations[] = {next.map_.summary, next.map_.ranges, next.map_.assignments, next.map_.rows};
    for (size_t i = 0; i < sizeof(sources) / sizeof(Buffer); ++i) {
      auto source = sources[i].as<const uint8_t>();
      const auto& destination = destinations[i];
      outcome = next.storage_->write(engine.context(), destination.address - allocation.address,
                                      source.data, destination.bytes, Stage::upload);
      if (!outcome.success()) {
        return outcome;
      }
    }
    result = std::move(next);
    return {};
  }

  Map view() const & {
    return storage_ ? map_ : Map{};
  }

  Map view() const && = delete;

  size_t bytes() const {
    return storage_ ? storage_->buffer().bytes : 0;
  }

  bool matches(const Engine& engine) const {
    return storage_ && device_ == engine.context().device;
  }

private:
  vx_device_h device_ = nullptr;
  std::unique_ptr<blas::wmma::detail::Allocation> storage_;
  Map map_;
};

} // namespace aigpu::moe
