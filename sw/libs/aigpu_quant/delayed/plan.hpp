// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "cast.hpp"

namespace aigpu::quant::delayed {

enum class Segment : uint8_t {
  maxima,
  decision,
  history,
  peers,
  input,
  restored,
  restored_columns,
  rows,
  row_scales,
  columns,
  column_scales,
  count
};

inline constexpr size_t segments = static_cast<size_t>(Segment::count);

struct Extent {
  size_t offset = 0;
  size_t bytes = 0;
};

class Workspace {
public:
  Buffer get(Segment segment) const {
    size_t i = static_cast<size_t>(segment);
    return i < segments ? buffers_[i] : Buffer{};
  }

  Status set(Segment segment, Buffer buffer) {
    size_t index = static_cast<size_t>(segment);
    if (index >= segments) {
      return Status::invalid_argument;
    }
    buffers_[index] = buffer;
    return Status::ok;
  }

private:
  Buffer buffers_[segments];
};

/// Compute every segment before allocating. The records use the highest
/// alignment, followed by floating-point arrays and packed byte planes.
class Plan {
public:
  static Status build(const Configuration& config, Plan& output) {
    Plan plan;
    Status status = Recipe::build(config, plan.recipe_);
    if (status == Status::ok) {
      status = plan.storage();
    }
    if (status == Status::ok) {
      output = plan;
    }
    return status;
  }

  Recipe recipe() const {
    return recipe_;
  }

  Configuration config() const {
    return recipe_.config();
  }

  aigpu_q_sizes sizes() const {
    return sizes_;
  }

  Extent extent(Segment segment) const {
    size_t i = static_cast<size_t>(segment);
    return i < segments ? parts_[i] : Extent{};
  }

  Status bind(Buffer allocation, Workspace& output) const {
    if (!sizes_.device_bytes) {
      return Status::wrong_order;
    }
    Status status = allocation.check(sizes_.device_bytes, alignof(Maximum));
    if (status != Status::ok) {
      return status;
    }
    Workspace storage;
    for (size_t i = 0; i < segments; ++i) {
      const auto& part = parts_[i];
      if (part.bytes) {
        Buffer region;
        status = allocation.subrange(part.offset, part.bytes, region);
        if (status != Status::ok) {
          return status;
        }
        storage.set(static_cast<Segment>(i), region);
      }
    }
    output = storage;
    return Status::ok;
  }

  /// The same checks cover caller-owned host arrays and slices of a
  /// single Vortex allocation. No address is dereferenced here.
  Status check(const Workspace& storage) const {
    if (!sizes_.device_bytes) {
      return Status::wrong_order;
    }
    for (size_t i = 0; i < segments; ++i) {
      Segment slot = static_cast<Segment>(i);
      size_t alignment = slot <= Segment::decision ? alignof(Maximum)
                       : slot <= Segment::restored_columns ? alignof(float) : 1;
      auto buffer = storage.get(slot);
      Status status = buffer.check(parts_[i].bytes, alignment);
      if (status != Status::ok) {
        return status;
      }
      for (size_t j = 0; j < i; ++j) {
        if (buffer.region().overlaps(storage.get(static_cast<Segment>(j)).region())) {
          return Status::overlap;
        }
      }
    }
    return Status::ok;
  }

  Status check(const aigpu_q_arrays& arrays) const {
    if (!sizes_.device_bytes) {
      return Status::wrong_order;
    }
    Status status = Status::ok;
    Region regions[11]{};
    size_t count = 0;
    auto add = [&](auto* pointer, size_t elements) {
      if (status != Status::ok) {
        return;
      }
      if (bool(pointer) != bool(elements)) {
        status = Status::invalid_argument;
        return;
      }
      Region region;
      status = describe_region(pointer, elements, region);
      if (status != Status::ok) {
        return;
      }
      for (size_t i = 0; i < count; ++i) {
        if (regions[i].overlaps(region)) {
          status = Status::overlap;
          return;
        }
      }
      regions[count++] = region;
    };
    add(arrays.input, sizes_.elements);
    add(arrays.peers, config().peers);
    add(arrays.history, config().history);
    add(arrays.state, 1);
    add(arrays.rows, sizes_.row_bytes);
    add(arrays.row_scales, sizes_.row_scales);
    add(arrays.columns, sizes_.column_bytes);
    add(arrays.column_scales, sizes_.column_scales);
    add(arrays.restored, recipe_.restore(Layout::row_major) ? sizes_.elements : 0);
    add(arrays.restored_columns, recipe_.restore(Layout::column_major) ? sizes_.elements : 0);
    add(arrays.summary, 1);
    if (status == Status::ok) {
      Decision unused;
      status = History::evaluate(recipe_, *arrays.state, {arrays.history, config().history},
                                 {arrays.peers, config().peers}, 0, unused);
    }
    return status;
  }

  Status calibration(const Workspace& work, State state, Observe& scan, Calibrate& aggregate) const {
    Status status = check(work);
    if (status != Status::ok) {
      return status;
    }
    Tensor input;
    status = source(work, input);
    if (status != Status::ok) {
      return status;
    }
    auto maxima = work.get(Segment::maxima);
    Observe observation{input, maxima, state.steps};
    Calibrate reduction{config(), state, maxima, work.get(Segment::history),
                        work.get(Segment::peers), work.get(Segment::decision)};
    status = observation.check();
    if (status == Status::ok) {
      status = reduction.check();
    }
    if (status == Status::ok) {
      scan = observation;
      aggregate = reduction;
    }
    return status;
  }

  Status operation(const Workspace& work, float scale, Layout order, Cast& output) const {
    Status status = check(work);
    if (status != Status::ok) {
      return status;
    }
    if (!kernels::valid_layout(order) || (order == Layout::column_major && !recipe_.columns())) {
      return Status::invalid_layout;
    }
    if (!recipe_.permits(scale)) {
      return Status::invalid_argument;
    }
    bool rows = order == Layout::row_major;
    Cast cast;
    cast.restored = work.get(rows ? Segment::restored : Segment::restored_columns);
    status = source(work, cast.input);
    if (status == Status::ok) {
      status = Tensor::bind(recipe_.shape(order, scale), work.get(rows ? Segment::rows : Segment::columns),
                            work.get(rows ? Segment::row_scales : Segment::column_scales),
                            Access::writable, cast.output);
    }
    if (status == Status::ok) {
      status = cast.check();
    }
    if (status == Status::ok) {
      output = cast;
    }
    return status;
  }

private:
  Recipe recipe_;
  Extent parts_[segments]{};
  aigpu_q_sizes sizes_{};

  template <typename T>
  static Status describe_region(T* pointer, size_t count, Region& output) {
    Span<T> array{pointer, count};
    Status status = array.check(count);
    if (status == Status::ok) {
      output = array.region(count);
    }
    return status;
  }

  Status source(const Workspace& work, Tensor& input) const {
    return Tensor::bind({config().rows, config().cols, Layout::row_major, {}},
                        work.get(Segment::input), {}, Access::input, input);
  }

  Status storage() {
    Capacity rows{};
    Capacity columns{};
    Status status = storage_for(recipe_.shape(Layout::row_major), rows);
    if (status == Status::ok && recipe_.columns()) {
      status = storage_for(recipe_.shape(Layout::column_major), columns);
    }
    if (status != Status::ok) {
      return status;
    }
    size_t offset = 0;
    auto reserve = [&](Segment segment, size_t count, size_t size) {
      if (status != Status::ok || !count) {
        return;
      }
      auto& part = parts_[static_cast<size_t>(segment)];
      part.offset = offset;
      if (!kernels::checked_mul(count, size, part.bytes)
          || !kernels::checked_add(offset, part.bytes, offset) || offset > PTRDIFF_MAX) {
        status = Status::overflow;
      }
    };
    size_t n = cells(config());
    reserve(Segment::maxima, tiles(config()), sizeof(Maximum));
    reserve(Segment::decision, 1, sizeof(Decision));
    reserve(Segment::history, config().history, sizeof(float));
    reserve(Segment::peers, config().peers, sizeof(float));
    size_t workspace = offset;
    reserve(Segment::input, n, sizeof(float));
    if (recipe_.restore(Layout::row_major)) {
      reserve(Segment::restored, n, sizeof(float));
    }
    if (recipe_.restore(Layout::column_major)) {
      reserve(Segment::restored_columns, n, sizeof(float));
    }
    reserve(Segment::rows, rows.data_bytes, 1);
    reserve(Segment::row_scales, rows.scale_bytes, 1);
    reserve(Segment::columns, columns.data_bytes, 1);
    reserve(Segment::column_scales, columns.scale_bytes, 1);
    if (status == Status::ok) {
      auto spec = recipe_.spec();
      auto limits = recipe_.bounds();
      sizes_ = {n, rows.data_bytes, rows.scale_bytes, columns.data_bytes, columns.scale_bytes,
                workspace, offset, encoding(spec.format).bits, static_cast<uint32_t>(spec.group_size()),
                limits.minimum, limits.maximum};
    }
    return status;
  }
};

static_assert(sizeof(aigpu_q_sizes) == 72 && sizeof(aigpu_q_arrays) == 11 * sizeof(void*));

} // namespace aigpu::quant::delayed
