// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native_plan.hpp"
#include "runner.hpp"
#include "../device_storage.hpp"

#include <algorithm>
#include <vector>

namespace aigpu::moe::experts::native {

/// Stage the result until all routing checks and all device readbacks
/// have succeeded. Output publication has no remaining allocation or
/// numerical work and cannot fail partway through a valid transaction.
class Publication {
public:
  explicit Publication(const Request& request)
      : output_(request.dimensions().output_elements) {}

  float* data() {
    return output_.data();
  }

  static bool metadata(const aigpu_moe_arrays& arrays) {
    return arrays.indices || arrays.weights || arrays.counts;
  }

  void publish(const aigpu_moe_arrays& arrays, const Map& map) const {
    if (arrays.indices || arrays.weights) {
      auto entries = map.assignments.as<const Assignment>();
      for (size_t i = 0; i < map.spec.assignments(); ++i) {
        if (arrays.indices) {
          arrays.indices[i] = entries[i].expert;
        }
        if (arrays.weights) {
          arrays.weights[i] = entries[i].weight;
        }
      }
    }
    if (arrays.counts) {
      auto ranges = map.ranges.as<const Range>();
      for (size_t i = 0; i < map.spec.experts; ++i) {
        arrays.counts[i] = ranges[i].count;
      }
    }
    std::copy(output_.begin(), output_.end(), arrays.y);
  }

private:
  std::vector<float> output_;
};

/// Inference does not consume the saved training records.
struct Inference {
  template <typename Runner>
  Outcome operator()(Runner&, const Tape&, Memory, const Forward&) const {
    return {};
  }
};

/// Explicit CPU invocation shares route selection, FP32 projection
/// order, mixture accumulation, and strict input validation.
class HostExecution {
public:
  template <typename Pullback = Inference>
  Outcome run(const Request& request, aigpu_moe_arrays arrays, uint32_t workers,
              Pullback pullback = {}) {
    if (!workers) {
      return {Status::invalid_argument, Stage::validate};
    }
    Status status = request.check(arrays);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    Publication published(request);
    Views views;
    status = bind(request, arrays, published, views);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    status = routing_.allocate(request.routing);
    if (status == Status::ok) {
      status = memory_.allocate(request.memory);
    }
    if (status != Status::ok) {
      return {status, Stage::allocate};
    }
    Host runner{workers};
    Routing routing{views.routing(), routing_.workspace()};
    auto routed = routing.run(runner, Publication::metadata(arrays));
    if (!routed.success()) {
      return {routed.status, Stage::repack};
    }
    Map map = routing.workspace.tape.map;
    auto forward = views.experts(map, request.geometry, memory_.views().forward);
    auto result = forward.run(runner);
    if (!result.success()) {
      return {result.status, Stage::multiply};
    }
    Outcome backward = pullback(runner, routing.workspace.tape, memory_.views(), forward);
    if (!backward.success()) {
      return backward;
    }
    published.publish(arrays, map);
    return {};
  }

private:
  HostStorage routing_;
  HostMemory memory_;

  Status bind(const Request& request, const aigpu_moe_arrays& arrays, Publication& publication,
              Views& views) const {
    for (size_t i = 0; i < output; ++i) {
      if (!request.present(i)) {
        continue;
      }
      auto source = request.source(arrays, i);
      // Device arena uploads encode all tensor values, even the
      // weights of experts which receive no assignments this time.
      for (size_t j = 0; j < source.storage.size; ++j) {
        if (!kernels::finite(source.storage[j])) {
          return Status::nonfinite;
        }
      }
      Status status = Tensor::input(source, views.values[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    views.enabled = {reinterpret_cast<uintptr_t>(arrays.enabled), request.sizes.enabled_bytes};
    return Tensor::destination(request.destination(publication.data()), views.values[output]);
  }
};

/// Native execution borrows an existing engine, allocates per-request
/// tensors and leaves all staged values private until final publication.
class Execution {
public:
  template <typename Pullback = Inference>
  Outcome run(Engine& engine, uint64_t capacity, const Request& request,
              aigpu_moe_arrays arrays, Pullback pullback = {}) {
    Status status = request.check(arrays);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    if (request.sizes.device_bytes > capacity) {
      return {Status::insufficient_storage, Stage::allocate};
    }
    Views views;
    Resources state;
    Outcome outcome = prepare(engine, request, arrays, views, state);
    if (!outcome.success()) {
      return outcome;
    }
    Device runner(engine);
    Routing routing{views.routing(), state.routing.workspace()};
    auto routed = routing.run(runner);
    if (!routed.success()) {
      return failed(runner, routed.status, Stage::repack);
    }
    const auto map = routing.workspace.tape.map;
    auto forward = views.experts(map, request.geometry, state.memory.views().forward);
    auto result = forward.run(runner);
    if (!result.success()) {
      return failed(runner, result.status, Stage::multiply);
    }
    outcome = pullback(runner, routing.workspace.tape, state.memory.views(), forward);
    if (!outcome.success()) {
      return outcome;
    }
    Publication published(request);
    Map host;
    std::vector<uint64_t> compact;
    if (Publication::metadata(arrays)) {
      size_t bytes = request.routing.size().map;
      compact.resize(bytes / sizeof(uint64_t));
      Buffer destination{reinterpret_cast<uintptr_t>(compact.data()), bytes};
      outcome = state.routing.download(engine, destination, host);
      if (!outcome.success()) {
        return outcome;
      }
    }
    auto y = request.destination(published.data());
    outcome = state.arena.decode(engine.context(), request.slot(output), y);
    if (outcome.success()) {
      published.publish(arrays, host);
    }
    return outcome;
  }

private:
  struct Resources {
    DeviceStorage routing;
    DeviceMemory memory;
    Arena arena;
    blas::wmma::detail::Allocation mask;
  };

  static Outcome failed(const Device& runner, Status status, Stage stage) {
    if (runner.last().success()) {
      return {status, stage};
    }
    return runner.last();
  }

  static Outcome prepare(const Engine& engine, const Request& request,
                         const aigpu_moe_arrays& arrays, Views& views, Resources& state) {
    auto context = engine.context();
    Outcome outcome = Arena::allocate(context, request.shapes(), state.arena);
    if (outcome.success()) {
      outcome = DeviceStorage::allocate(engine, request.routing, 0,
                                        request.sizes.routing_bytes, state.routing);
    }
    if (outcome.success()) {
      outcome = DeviceMemory::allocate(engine, request.memory, state.memory);
    }
    if (outcome.success() && request.sizes.enabled_bytes) {
      outcome = state.mask.allocate(context, request.sizes.enabled_bytes);
      if (outcome.success()) {
        outcome = state.mask.write(context, 0, arrays.enabled, request.sizes.enabled_bytes, Stage::upload);
      }
    }
    if (!outcome.success()) {
      return outcome;
    }
    if (state.arena.bytes() != request.sizes.arena_bytes
        || state.routing.bytes() != request.sizes.routing_bytes
        || state.memory.bytes() != request.sizes.workspace_bytes) {
      return {Status::incomplete, Stage::allocate};
    }
    views.enabled = state.mask.buffer();
    for (size_t i = 0; i < plane_count; ++i) {
      if (!request.present(i)) {
        continue;
      }
      size_t slot = request.slot(i);
      auto access = i == output ? Access::writable : Access::input;
      Status status = state.arena.view(slot, views.values[i], access);
      if (status != Status::ok) {
        return {status, Stage::address};
      }
      if (i != output) {
        outcome = state.arena.encode(context, slot, request.source(arrays, i));
        if (!outcome.success()) {
          return outcome;
        }
      }
    }
    return {};
  }
};

} // namespace aigpu::moe::experts::native
