// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "gradient.hpp"

namespace aigpu::dnn::embedding {

/// Sections are ordered by alignment. Keep the two raw table planes
/// last because their lengths need not be multiples of four bytes.
enum Section : size_t {
  norm_records,
  destinations,
  table_gradient,
  sample_gradient,
  replacements,
  winners,
  token_records,
  positions,
  row_groups,
  bag_records,
  weights,
  derivatives,
  payload,
  metadata,
  sections
};

struct Address {
  size_t start = 0;
  size_t bytes = 0;
};

struct Views {
  Buffer records[sections]{};

  Buffer& operator[](Section slot) {
    return records[slot];
  }

  Buffer operator[](Section slot) const {
    return records[slot];
  }
};

/// The device layout is independent of the actual token distribution.
/// No table-dependent host pass is needed to enforce an allocation
/// budget or reserve compact adjoints in an external framework.
class Plan {
public:
  static Status build(const Configuration& config, Plan& output) {
    Plan plan;
    plan.request_.config = config;
    Status status = plan.request_.check();
    if (status == Status::ok) {
      status = plan.describe_table();
    }
    if (status == Status::ok) {
      status = plan.arrange();
    }
    if (status == Status::ok) {
      plan.ready_ = true;
      output = plan;
    }
    return status;
  }

  bool ready() const {
    return ready_;
  }

  Request request() const {
    return request_;
  }

  Sizes sizes() const {
    return sizes_;
  }

  quant::Capacity resident() const {
    return resident_;
  }

  Address address(size_t slot) const {
    return slot < sections ? addresses_[slot] : Address{};
  }

  bool upload(size_t slot) const {
    return slot >= token_records && slot < sections;
  }

  bool readback(size_t slot) const {
    return slot < token_records && (slot != winners || request_.has(AIGPU_EMB_SOURCE));
  }

  Status device_views(Buffer allocation, Views& output) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    Status status = allocation.check(sizes_.device_bytes, alignof(Norm));
    if (status != Status::ok) {
      return status;
    }
    Views result;
    for (size_t i = 0; i < sections; ++i) {
      auto part = addresses_[i];
      if (part.bytes) {
        status = allocation.subrange(part.start, part.bytes, result.records[i]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    output = result;
    return Status::ok;
  }

  Status check(const Arrays& arrays) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    const auto& config = request_.config;
    size_t table_alignment = request_.has(AIGPU_EMB_PACKED) ? 1 : alignof(float);
    Range ranges[] = {
      {arrays.table, sizes_.table_bytes, table_alignment},
      {arrays.scales, sizes_.scale_bytes, 1},
      {arrays.indices, config.tokens * sizeof(uint32_t), alignof(uint32_t)},
      {arrays.offsets, request_.offset_count() * sizeof(uint32_t), alignof(uint32_t)},
      {arrays.samples, address(weights).bytes, alignof(float)},
      {arrays.upstream, address(derivatives).bytes, alignof(float)},
      {arrays.output, address(destinations).bytes, alignof(float)},
      {arrays.d_table, address(table_gradient).bytes, alignof(float)},
      {arrays.d_samples, address(sample_gradient).bytes, alignof(float)},
      {arrays.updated, address(replacements).bytes, alignof(float)},
      {arrays.row_ids, sizes_.row_ids * sizeof(uint32_t), alignof(uint32_t)},
      {arrays.source, sizes_.source * sizeof(uint32_t), alignof(uint32_t)},
      {arrays.summary, sizeof(Counts), alignof(Counts)}
    };
    constexpr size_t first_output = 6;
    for (size_t i = 0; i < sizeof(ranges) / sizeof(Range); ++i) {
      auto current = ranges[i].view();
      Status status = current.check(current.bytes, ranges[i].alignment);
      if (status != Status::ok) {
        return status;
      }
      for (size_t j = 0; i >= first_output && j < i; ++j) {
        if (current.region().overlaps(ranges[j].view().region())) {
          return Status::overlap;
        }
      }
    }
    return Status::ok;
  }

private:
  struct Range {
    const void* pointer;
    uint64_t bytes;
    size_t alignment;

    Buffer view() const {
      return {reinterpret_cast<uintptr_t>(pointer), bytes};
    }
  };

  Request request_;
  Sizes sizes_{};
  Address addresses_[sections]{};
  quant::Capacity resident_;
  bool ready_ = false;

  Status describe_table() {
    quant::Shape shape;
    Status status = request_.table_shape(false, shape);
    quant::Capacity full;
    if (status == Status::ok) {
      status = quant::storage_for(shape, full);
    }
    if (status != Status::ok) {
      return status;
    }
    sizes_.table_bytes = full.data_bytes;
    sizes_.scale_bytes = full.scale_bytes;
    if (request_.physical_rows()) {
      shape.rows = request_.physical_rows();
      status = quant::storage_for(shape, resident_);
    }
    return status;
  }

  static bool grow(uint64_t& total, size_t count) {
    if (count > PTRDIFF_MAX || total > PTRDIFF_MAX - count) {
      return false;
    }
    total += count;
    return true;
  }

  bool append(Section slot, size_t count, size_t item_bytes) {
    size_t bytes;
    if (!kernels::checked_mul(count, item_bytes, bytes)) {
      return false;
    }
    addresses_[slot] = {static_cast<size_t>(sizes_.device_bytes), bytes};
    return grow(sizes_.device_bytes, bytes);
  }

  Status arrange() {
    const Request& r = request_;
    const auto& shape = r.config;
    Sizes& sizes = sizes_;
    sizes.output = r.output_cells();
    sizes.d_table = r.has(AIGPU_EMB_TABLE_GRAD) ? r.derivative_cells() : 0;
    sizes.d_samples = r.has(AIGPU_EMB_SAMPLE_GRAD) ? shape.tokens : 0;
    sizes.row_ids = r.compact_gradient() || r.clipping() ? r.capacity() : 0;
    sizes.updated = r.clipping() ? r.update_cells() : 0;
    sizes.source = r.has(AIGPU_EMB_SOURCE) ? r.output_cells() : 0;
    if (!append(norm_records, r.clipping() ? r.capacity() : 0, sizeof(Norm))
        || !append(destinations, sizes.output, sizeof(float))
        || !append(table_gradient, sizes.d_table, sizeof(float))
        || !append(sample_gradient, sizes.d_samples, sizeof(float))
        || !append(replacements, sizes.updated, sizeof(float))
        || !append(winners, r.needs_source() ? r.output_cells() : 0, sizeof(uint32_t))
        || !append(token_records, shape.tokens, sizeof(Token))
        || !append(positions, shape.tokens, sizeof(uint32_t))
        || !append(row_groups, r.capacity(), sizeof(Group))
        || !append(bag_records, shape.bags, sizeof(Bag))
        || !append(weights, r.weighted() ? shape.tokens : 0, sizeof(float))
        || !append(derivatives, r.needs_upstream() ? r.output_cells() : 0, sizeof(float))
        || !append(payload, resident_.data_bytes, 1)
        || !append(metadata, resident_.scale_bytes, 1)) {
      return Status::overflow;
    }
    sizes.staging_bytes = sizeof(Counts);
    if (!grow(sizes.staging_bytes, sizes.row_ids * sizeof(uint32_t))) {
      return Status::overflow;
    }
    for (size_t slot = 0; slot < sections; ++slot) {
      size_t bytes = address(slot).bytes;
      bool compact_copy = slot >= payload && r.compact_table();
      bool internal = slot == norm_records || (slot == winners && !r.has(AIGPU_EMB_SOURCE))
                   || (slot >= token_records && slot <= bag_records);
      if ((internal && !grow(sizes.workspace_bytes, bytes))
          || ((internal || compact_copy) && !grow(sizes.planning_bytes, bytes))
          || (!internal && !upload(slot) && !grow(sizes.staging_bytes, bytes))) {
        return Status::overflow;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::embedding
