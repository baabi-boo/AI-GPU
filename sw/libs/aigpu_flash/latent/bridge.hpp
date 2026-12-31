// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "runner.hpp"
#include "../native_session.hpp"

namespace aigpu::flash::native {

static_assert(sizeof(aigpu_mla_shape) == 60 && offsetof(aigpu_mla_shape, scale) == 52);
static_assert(sizeof(aigpu_mla_sizes) == 80 && offsetof(aigpu_mla_sizes, device_bytes) == 72);

struct LatentArguments {
  const float* queries;
  const float* latent;
  const float* positions;
  const float* projection;
  const uint32_t* pages;
  float* output;
};

/// The physical table is a single-head cache. Grouped projection weight
/// sharing is independent of the number of physical rows per token.
class LatentRequest {
public:
  enum Plane : size_t { query, code, position, weight, absorbed, hidden, result, count };

  static Status plan(const aigpu_mla_shape& shape, LatentRequest& output) {
    if (shape.content > UINT32_MAX - shape.rotary) {
      return Status::overflow;
    }
    LatentRequest next;
    next.spec = {{1, shape.queries, shape.keys, shape.heads, shape.kv_heads,
                  shape.content + shape.rotary, shape.values}, shape.rank, shape.rotary};
    Status status = next.spec.check();
    if (status != Status::ok) {
      return status;
    }
    const auto& grid = next.spec.grid;
    auto compact = next.spec.compact();
    aigpu_flash_shape base{shape.queries, shape.keys, shape.heads, 1, compact.width,
                           compact.values, shape.window, shape.page_size, shape.page_count,
                           shape.first_offset, shape.partitions, shape.scale, shape.cap};
    status = GeometryPlan::create(base, next.geometry);
    if (status != Status::ok) {
      return status;
    }
    size_t rows = grid.query_rows();
    size_t cache = next.geometry.stored_rows();
    next.planes_[query] = matrix(rows, grid.width);
    next.planes_[code] = matrix(cache, shape.rank);
    next.planes_[position] = matrix(cache, shape.rotary);
    next.planes_[weight] = matrix(next.spec.projection_rows(), shape.rank);
    next.planes_[absorbed] = matrix(rows, compact.width);
    next.planes_[hidden] = matrix(rows, compact.values);
    next.planes_[result] = matrix(rows, grid.values);
    size_t arena;
    status = Arena::required(next.planes(), arena);
    if (status != Status::ok) {
      return status;
    }
    size_t bytes;
    if (!kernels::checked_add(arena, next.geometry.metadata.total, bytes)
        || !kernels::checked_add(bytes, next.geometry.workspace, bytes)
        || bytes > PTRDIFF_MAX) {
      return Status::overflow;
    }
    next.sizes = {next.cells(query), next.cells(code), next.cells(position),
                  next.cells(weight), next.cells(result), next.geometry.stride,
                  arena, next.geometry.metadata.total, next.geometry.workspace, bytes};
    output = next;
    return Status::ok;
  }

  Span<const quant::Shape> planes() const {
    return {planes_, count};
  }

  kernels::Matrix<const float> input(LatentArguments args, size_t index) const {
    const float* data[] = {args.queries, args.latent, args.positions, args.projection};
    if (index >= absorbed) {
      return {};
    }
    return kernels::contiguous<const float>({data[index], cells(index)}, planes_[index].rows,
                                            planes_[index].cols);
  }

  kernels::Matrix<float> output(LatentArguments args) const {
    return kernels::contiguous<float>({args.output, cells(result)}, planes_[result].rows,
                                      planes_[result].cols);
  }

  Status check(LatentArguments args) const {
    if (geometry.paged() != (args.pages != nullptr)) {
      return Status::invalid_argument;
    }
    auto destination = output(args);
    Status status = destination.check();
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < absorbed; ++i) {
      auto source = input(args, i);
      status = source.check();
      if (status != Status::ok) {
        return status;
      }
      if (destination.region().overlaps(source.region())) {
        return Status::overlap;
      }
    }
    if (geometry.paged()) {
      Span<const uint32_t> pages{args.pages, geometry.stride};
      status = pages.check(pages.size);
      if (status != Status::ok) {
        return status;
      }
      if (destination.region().overlaps(pages.region(pages.size))) {
        return Status::overlap;
      }
    }
    return Status::ok;
  }

  latent::Contract spec;
  GeometryPlan geometry;
  aigpu_mla_sizes sizes{};

private:
  quant::Shape planes_[count];

  size_t cells(size_t index) const {
    return planes_[index].rows * planes_[index].cols;
  }
};

class LatentExecution {
public:
  Outcome run(Session& owner, const LatentRequest& request, LatentArguments args) {
    Status status = request.check(args);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    if (request.sizes.device_bytes > owner.capacity()) {
      return {Status::insufficient_storage, Stage::allocate};
    }
    auto& engine = owner.engine();
    Outcome outcome = allocate(engine, request, args.pages);
    if (!outcome.success()) {
      return outcome;
    }
    using Plan = LatentRequest;
    Tensor views[Plan::count];
    for (size_t i = 0; i < Plan::count; ++i) {
      bool read = i < Plan::absorbed;
      status = arena_.view(i, views[i], read ? Access::input : Access::writable);
      if (status != Status::ok) {
        return {status, Stage::address};
      }
      if (read) {
        outcome = arena_.encode(engine.context(), i, request.input(args, i));
        if (!outcome.success()) {
          return outcome;
        }
      }
    }
    Rules rules = request.geometry.rules(metadata_);
    rules.batch.grid = request.spec.grid;
    latent::Cache cache{views[Plan::code], views[Plan::position], metadata_.table()};
    latent::Input input{rules, views[Plan::query], views[Plan::weight], cache};
    latent::Intermediates memory{views[Plan::absorbed], views[Plan::hidden]};
    latent::Inference inference{input, memory, views[Plan::result], {}};
    Device runner(engine);
    auto result = inference.run(runner, workspace_.split());
    if (!result.success()) {
      if (!runner.last().success()) {
        return runner.last();
      }
      return {result.status, result.attention_step == Step::combine ? Stage::reduce : Stage::multiply};
    }
    return arena_.decode(engine.context(), Plan::result, request.output(args));
  }

private:
  Arena arena_;
  paged::Metadata metadata_;
  Workspace workspace_;

  Outcome allocate(Engine& engine, const LatentRequest& request, const uint32_t* pages) {
    Index index;
    Status status = index.bind(request.geometry, pages);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    Outcome outcome = Arena::allocate(engine.context(), request.planes(), arena_);
    if (!outcome.success()) {
      return outcome;
    }
    outcome = index.upload(engine, metadata_);
    if (!outcome.success()) {
      return outcome;
    }
    auto pieces = request.geometry.partitions;
    if (pieces > 1) {
      outcome = Workspace::allocate(engine, request.geometry.grid, false, false, pieces, workspace_);
      if (!outcome.success()) {
        return outcome;
      }
    }
    if (arena_.bytes() != request.sizes.arena_bytes
        || metadata_.bytes() != request.sizes.metadata_bytes
        || workspace_.bytes() != request.sizes.workspace_bytes) {
      return {Status::incomplete, Stage::allocate};
    }
    return {};
  }
};

} // namespace aigpu::flash::native
