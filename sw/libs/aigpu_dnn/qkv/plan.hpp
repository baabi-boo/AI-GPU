// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "operations.hpp"

namespace aigpu::dnn::qkv {

struct Section {
  size_t offset = 0;
  size_t bytes = 0;
};

/// One layout for host staging and device execution. All writable FP32
/// results form one contiguous section, allowing a single readback.
class Plan {
public:
  static Status build(const Configuration& config, Plan& output) {
    Plan plan;
    plan.g_.config = config;
    Status status = plan.g_.check();
    if (status == Status::ok) {
      status = plan.describe();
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

  Geometry geometry() const {
    return g_;
  }

  Sizes sizes() const {
    return sizes_;
  }

  Section section(size_t slot) const {
    return slot < Slots ? sections_[slot] : Section{};
  }

  Section destination_region() const {
    return {section(Query).offset, static_cast<size_t>(sizes_.staging_bytes)};
  }

  Status device(Buffer allocation, Storage& output) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    Status status = allocation.check(sizes_.device_bytes, alignof(Normal));
    if (status != Status::ok) {
      return status;
    }
    Storage result{g_};
    for (size_t slot = 0; slot < Slots; ++slot) {
      auto part = sections_[slot];
      if (part.bytes) {
        status = allocation.subrange(part.offset, part.bytes, result.planes[slot]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    status = result.check();
    if (status == Status::ok) {
      output = result;
    }
    return status;
  }

  Status result_slice(size_t slot, Buffer staging, Buffer& output) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    if (!exported(slot) || !sections_[slot].bytes) {
      return Status::invalid_argument;
    }
    Status status = staging.check(sizes_.staging_bytes, alignof(float));
    if (status != Status::ok) {
      return status;
    }
    size_t start = sections_[slot].offset - sections_[Query].offset;
    return staging.subrange(start, sections_[slot].bytes, output);
  }

private:
  Geometry g_;
  Sizes sizes_{};
  Section sections_[Slots]{};
  bool ready_ = false;

  Status describe() {
    sizes_.input = g_.input_cells();
    sizes_.channels = g_.channels();
    sizes_.query = g_.elements(Stream::query);
    sizes_.key = g_.elements(Stream::key);
    sizes_.value = g_.elements(Stream::value);
    sizes_.query_parameters = g_.affine_count(Stream::query);
    sizes_.key_parameters = g_.affine_count(Stream::key);
    sizes_.rotary = g_.rotor_cells();
    sizes_.token_count = g_.tokens();
    size_t next = 0;
    for (size_t slot = 0; slot < Slots; ++slot) {
      size_t bytes;
      Status status = extent(g_, slot, bytes);
      if (status != Status::ok) {
        return status;
      }
      if (next % alignment(slot)) {
        return Status::misaligned;
      }
      sections_[slot] = {next, bytes};
      if (!kernels::checked_add(next, bytes, next) || next > PTRDIFF_MAX) {
        return Status::overflow;
      }
    }
    sizes_.workspace_bytes = sections_[Query].offset;
    sizes_.staging_bytes = sections_[Input].offset - sections_[Query].offset;
    sizes_.device_bytes = next;
    sizes_.planning_bytes = sizes_.workspace_bytes + sections_[Rotary].bytes;
    return Status::ok;
  }
};

/// Caller pointers are copied by value and checked before reading any
/// payload. Contiguous external inputs may be shared. The private
/// results never alias live caller storage during the computation.
class Binding {
public:
  static Status connect(const Plan& plan, const Arrays& arrays, Binding& output) {
    if (!plan.ready()) {
      return Status::wrong_order;
    }
    Binding bound;
    bound.plan_ = plan;
    const void* sources[] = {
      arrays.input, arrays.residual, arrays.bias, arrays.q_gain, arrays.k_gain,
      arrays.q_bias, arrays.k_bias, arrays.rotary, arrays.position_ids,
      arrays.g_query, arrays.g_key, arrays.g_value, arrays.enabled
    };
    float* targets[] = {
      arrays.query, arrays.key, arrays.value, arrays.d_input, arrays.d_residual,
      arrays.d_bias, arrays.d_q_gain, arrays.d_k_gain, arrays.d_q_bias, arrays.d_k_bias,
      arrays.d_rotary
    };
    static_assert(sizeof(sources) / sizeof(*sources) == Slots - Input);
    static_assert(sizeof(targets) / sizeof(*targets) == Input - Query);
    for (size_t slot = Query; slot < Slots; ++slot) {
      const void* ptr = slot >= Input ? sources[slot - Input] : targets[slot - Query];
      Buffer memory{reinterpret_cast<uintptr_t>(ptr), plan.section(slot).bytes};
      Status status = memory.check(memory.bytes, alignment(slot));
      if (status != Status::ok) {
        return status;
      }
      for (size_t earlier = Query; earlier < slot && earlier < Input; ++earlier) {
        if (bound.external_[earlier].region().overlaps(memory.region())) {
          return Status::overlap;
        }
      }
      bound.external_[slot] = memory;
    }
    output = bound;
    return Status::ok;
  }

  const Plan& plan() const & {
    return plan_;
  }

  const Plan& plan() const && = delete;

  Buffer source(size_t slot) const {
    return slot >= Input && slot < Slots ? external_[slot] : Buffer{};
  }

  Status publish(Buffer staging) const {
    if (!plan_.ready()) {
      return Status::wrong_order;
    }
    Status status = staging.check(plan_.sizes().staging_bytes, alignof(float));
    if (status != Status::ok) {
      return status;
    }
    for (size_t slot = Query; slot < Slots; ++slot) {
      if (external_[slot].region().overlaps(staging.region())) {
        return Status::overlap;
      }
    }
    auto data = staging.as<const float>();
    size_t n = plan_.sizes().staging_bytes / sizeof(float);
    for (size_t i = 0; i < n; ++i) {
      if (!kernels::finite(data[i])) {
        return Status::nonfinite;
      }
    }
    size_t offset = 0;
    for (size_t slot = Query; slot < Input; ++slot) {
      auto output = external_[slot].as<float>();
      for (size_t i = 0; i < output.size; ++i) {
        output[i] = data[offset++];
      }
    }
    return Status::ok;
  }

private:
  Plan plan_;
  Buffer external_[Slots]{};
};

} // namespace aigpu::dnn::qkv
