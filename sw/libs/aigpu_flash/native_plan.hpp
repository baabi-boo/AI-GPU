// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "paged/metadata.hpp"

#include <cstddef>
#include <type_traits>
#include <vector>

namespace aigpu::flash::native {

using blas::device::Arena;

static_assert(sizeof(aigpu_flash_shape) == 52 && offsetof(aigpu_flash_shape, cap) == 48);
static_assert(sizeof(aigpu_flash_sizes) == 72 && offsetof(aigpu_flash_sizes, device_bytes) == 64);
static_assert(sizeof(float) == 4 && std::is_standard_layout<aigpu_flash_shape>::value);

/// Caller-provided arrays stay borrowed for the duration of a synchronous
/// call. Their accessible lengths are a C ABI precondition.
struct Arguments {
  const float* queries;
  const float* keys;
  const float* values;
  const uint32_t* pages;
  float* output;
};

struct GeometryPlan {
  Geometry grid;
  paged::Pool pool;
  Sequence limits;
  Window window;
  uint32_t stride = 0;
  uint32_t first = 0;
  uint32_t partitions = 0;
  float scale = 0;
  float cap = 0;
  paged::MetadataLayout metadata;
  size_t workspace = 0;

  bool paged() const {
    return stride != 0;
  }

  size_t stored_rows() const {
    return paged() ? pool.rows() : grid.kv_rows();
  }

  static Status create(const aigpu_flash_shape& shape, GeometryPlan& output) {
    GeometryPlan next;
    next.grid = {1, shape.queries, shape.keys, shape.heads, shape.kv_heads,
                 shape.width, shape.values};
    Status status = next.grid.check();
    if (status != Status::ok) {
      return status;
    }
    if (shape.keys < shape.queries || !shape.partitions || shape.partitions > shape.keys) {
      return Status::invalid_shape;
    }
    if (!kernels::finite(shape.scale) || !kernels::finite(shape.cap)) {
      return Status::nonfinite;
    }
    if (shape.scale <= 0 || shape.cap < 0) {
      return Status::invalid_argument;
    }
    next.limits = {shape.queries, shape.keys, shape.keys - shape.queries};
    next.window = Window::causal(shape.window ? shape.window - 1 : UINT32_MAX);
    next.partitions = shape.partitions;
    next.scale = shape.scale;
    next.cap = shape.cap;
    if (shape.page_size || shape.page_count || shape.first_offset) {
      next.pool = {shape.page_count, shape.page_size, shape.kv_heads};
      status = next.pool.check(next.grid);
      if (status != Status::ok) {
        return status;
      }
      if (shape.first_offset >= shape.page_size) {
        return Status::invalid_argument;
      }
      next.first = shape.first_offset;
      size_t blocks = next.pool.blocks(shape.keys, next.first);
      if (!blocks || blocks > UINT32_MAX) {
        return Status::overflow;
      }
      next.stride = static_cast<uint32_t>(blocks);
    }
    status = paged::MetadataLayout::describe(next.grid, next.paged() ? &next.pool : nullptr,
                                             next.stride, next.first != 0, next.metadata);
    if (status != Status::ok) {
      return status;
    }
    if (next.partitions > 1) {
      Partitions::Size storage;
      status = Partitions::capacity(next.grid, next.partitions, storage);
      if (status != Status::ok) {
        return status;
      }
      next.workspace = storage.total;
    }
    output = next;
    return Status::ok;
  }

  Rules rules(const paged::Metadata& resident) const {
    Rules result{};
    result.batch = resident.batch();
    result.mask.window = window;
    result.scoring.scale = scale;
    result.scoring.cap = cap;
    return result;
  }
};

/// Device mirrors are built from validated host metadata. Repeated page
/// IDs are allowed for immutable prefixes and are counted separately.
class Index {
public:
  Status bind(const GeometryPlan& plan, const uint32_t* ids) {
    if (plan.paged() != (ids != nullptr)) {
      return Status::invalid_argument;
    }
    if (plan.paged()) {
      Status status = Span<const uint32_t>{ids, plan.stride}.check(plan.stride);
      if (status != Status::ok) {
        return status;
      }
    }
    Index next;
    next.plan_ = plan;
    if (plan.paged()) {
      next.leases_.resize(plan.pool.pages);
      next.entries_.reserve(plan.stride);
      for (size_t i = 0; i < plan.stride; ++i) {
        if (ids[i] >= plan.pool.pages) {
          return Status::malformed;
        }
        auto& lease = next.leases_[ids[i]];
        lease.generation = 1;
        ++lease.owners;
        next.entries_.push_back({1, ids[i]});
      }
    }
    *this = std::move(next);
    return Status::ok;
  }

  Outcome upload(const Engine& engine, paged::Metadata& output) const {
    Batch batch{plan_.grid, address(&plan_.limits, 1)};
    if (!plan_.paged()) {
      return paged::Metadata::upload(engine, batch, nullptr, output);
    }
    paged::Table table;
    table.pool = plan_.pool;
    table.epoch = 1;
    table.stride = plan_.stride;
    table.entries = address(entries_.data(), entries_.size());
    table.leases = address(leases_.data(), leases_.size());
    if (plan_.first) {
      table.offsets = address(&plan_.first, 1);
    }
    return paged::Metadata::upload(engine, batch, &table, output);
  }

private:
  GeometryPlan plan_;
  std::vector<paged::Entry> entries_;
  std::vector<paged::Lease> leases_;

  template <typename T>
  static Buffer address(const T* data, size_t count) {
    return {reinterpret_cast<uintptr_t>(data), sizeof(T) * count};
  }
};

inline quant::Shape matrix(size_t rows, size_t cols) {
  return {rows, cols, Layout::row_major, {}};
}

class Request {
public:
  static Status plan(const aigpu_flash_shape& shape, Request& result) {
    Request next;
    Status status = GeometryPlan::create(shape, next.geometry);
    if (status != Status::ok) {
      return status;
    }
    const auto& grid = next.geometry.grid;
    next.planes_[0] = matrix(grid.query_rows(), grid.width);
    next.planes_[1] = matrix(next.geometry.stored_rows(), grid.width);
    next.planes_[2] = matrix(next.geometry.stored_rows(), grid.values);
    next.planes_[3] = matrix(grid.query_rows(), grid.values);
    size_t arena;
    status = Arena::required(next.planes(), arena);
    if (status != Status::ok) {
      return status;
    }
    size_t total;
    if (!kernels::checked_add(arena, next.geometry.metadata.total, total)
        || !kernels::checked_add(total, next.geometry.workspace, total)
        || total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    next.sizes = {next.count(0), next.count(1), next.count(2), next.count(3),
                  next.geometry.stride, arena, next.geometry.metadata.total,
                  next.geometry.workspace, total};
    result = next;
    return Status::ok;
  }

  Status check(Arguments args) const {
    if (geometry.paged() != (args.pages != nullptr)) {
      return Status::invalid_argument;
    }
    auto y = output(args);
    Status status = y.check();
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < 3; ++i) {
      auto x = input(args, i);
      status = x.check();
      if (status != Status::ok) {
        return status;
      }
      if (y.region().overlaps(x.region())) {
        return Status::overlap;
      }
    }
    if (geometry.paged()) {
      Span<const uint32_t> pages{args.pages, geometry.stride};
      status = pages.check(pages.size);
      if (status != Status::ok) {
        return status;
      }
      if (y.region().overlaps(pages.region(pages.size))) {
        return Status::overlap;
      }
    }
    return Status::ok;
  }

  Span<const quant::Shape> planes() const {
    return {planes_, 4};
  }

  kernels::Matrix<const float> input(Arguments args, size_t index) const {
    if (index >= 3) {
      return {};
    }
    const float* data = index == 0 ? args.queries : index == 1 ? args.keys : args.values;
    return kernels::contiguous<const float>({data, count(index)}, planes_[index].rows,
                                            planes_[index].cols);
  }

  kernels::Matrix<float> output(Arguments args) const {
    return kernels::contiguous<float>({args.output, count(3)}, planes_[3].rows, planes_[3].cols);
  }

  GeometryPlan geometry;
  aigpu_flash_sizes sizes{};

private:
  quant::Shape planes_[4];

  size_t count(size_t index) const {
    return planes_[index].rows * planes_[index].cols;
  }
};

} // namespace aigpu::flash::native
