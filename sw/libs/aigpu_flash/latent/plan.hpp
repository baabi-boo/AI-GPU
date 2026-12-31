// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "training.hpp"
#include "../plan.hpp"

#include <memory>

namespace aigpu::flash::latent {

enum class Mode : uint8_t { absorbed, expanded, automatic };

/// Independent formats for projected query, hidden attention result
/// and logical K/V. Reverse scratch always uses FP32.
struct Encoding {
  quant::Specification queries;
  quant::Specification hidden;
  quant::Specification keys;
  quant::Specification values;
};

enum class Slot : uint8_t {
  absorbed,
  hidden,
  keys,
  values,
  d_absorbed,
  d_hidden,
  d_keys,
  d_values,
  count
};

struct Segment {
  quant::Shape shape;
  size_t first = 0;
  size_t data = 0;
  size_t scales = 0;

  bool enabled() const {
    return data != 0;
  }

  Status bind(Buffer allocation, Tensor& result) const {
    if (!enabled()) {
      result = {};
      return Status::ok;
    }
    Buffer payload;
    Status status = allocation.subrange(first, data, payload);
    if (status != Status::ok) {
      return status;
    }
    Buffer metadata;
    if (scales) {
      size_t offset;
      if (!kernels::checked_add(first, data, offset)) {
        return Status::overflow;
      }
      status = allocation.subrange(offset, scales, metadata);
      if (status != Status::ok) {
        return status;
      }
    }
    return Tensor::bind(shape, payload, metadata, Access::writable, result);
  }
};

struct Storage {
  Tape tape;
  Scratch scratch;

  Inference absorbed(const Input& input, Tensor output, Buffer state = {}) const {
    return {input, tape.memory, output, state};
  }

  Expanded expanded(const Input& input, Tensor output, Buffer state = {}) const {
    return {input, tape.logical, output, state};
  }
};

/// Joint selection of the attention basis and split count. The budget
/// includes forward intermediates, optional training arrays, all reverse
/// scratch and split work. Inputs, final results and a paged reverse
/// index remain caller-owned and are priced separately.
class Plan {
public:
  static Status choose(Contract spec, Budget budget, Mode mode, Encoding encoding, Plan& output) {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    status = budget.check();
    if (status != Status::ok) {
      return status;
    }
    if (mode != Mode::absorbed && mode != Mode::expanded && mode != Mode::automatic) {
      return Status::unsupported;
    }
    if (budget.training && mode == Mode::expanded) {
      return Status::unsupported;
    }
    Plan best;
    if (mode != Mode::expanded) {
      status = best.attempt(spec, budget, Mode::absorbed, encoding);
      if (status != Status::ok && (mode == Mode::absorbed || budget.training
          || (status != Status::insufficient_storage && status != Status::overflow))) {
        return status;
      }
    }
    if (mode != Mode::absorbed && !budget.training) {
      Plan candidate;
      Status alternate = candidate.attempt(spec, budget, Mode::expanded, encoding);
      if (alternate == Status::ok) {
        if (!best.ready() || candidate.better_than(best)) {
          best = candidate;
        }
      } else if (!best.ready() || (alternate != Status::insufficient_storage
                                  && alternate != Status::overflow)) {
        return alternate;
      }
    }
    if (!best.ready()) {
      return status;
    }
    output = best;
    return Status::ok;
  }

  bool ready() const {
    return ready_;
  }

  Mode mode() const {
    return mode_;
  }

  Contract contract() const {
    return spec_;
  }

  bool training() const {
    return ready_ && attention_.budget().training;
  }

  const flash::Plan& attention() const & {
    return attention_;
  }

  const flash::Plan& attention() const && = delete;

  size_t tensor_bytes() const {
    return tensors_;
  }

  size_t bytes() const {
    return tensors_ + attention_.bytes();
  }

  long double projected_work() const {
    return projection_work_;
  }

  long double work() const {
    return projection_work_ + attention_.estimate().total();
  }

  Status segment(Slot slot, Segment& output) const {
    size_t index = static_cast<size_t>(slot);
    if (!ready_ || index >= slots) {
      return Status::invalid_argument;
    }
    output = data_[index];
    return Status::ok;
  }

  Status bind(Buffer allocation, TrainingStorage attention, Storage& output) const {
    if (!ready_) {
      return Status::invalid_argument;
    }
    Status status = allocation.check(tensors_);
    if (status != Status::ok) {
      return status;
    }
    if (!training() && (!attention.state.absent() || !attention.corrections.absent()
                        || !attention.contributions.absent())) {
      return Status::invalid_argument;
    }
    if (attention.overlaps(allocation.region())) {
      return Status::overlap;
    }
    Storage next;
    next.tape.attention = attention;
    Tensor* tensors[] = {
      &next.tape.memory.absorbed, &next.tape.memory.hidden,
      &next.tape.logical.keys, &next.tape.logical.values,
      &next.scratch.memory.absorbed, &next.scratch.memory.hidden,
      &next.scratch.logical.keys, &next.scratch.logical.values
    };
    static_assert(sizeof(tensors) / sizeof(*tensors) == slots);
    for (size_t i = 0; i < slots; ++i) {
      status = data_[i].bind(allocation, *tensors[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    if (training()) {
      status = next.tape.check(spec_);
      if (status != Status::ok) {
        return status;
      }
      if (attention_.budget().parameters != !attention.contributions.absent()) {
        return Status::invalid_argument;
      }
      if (attention.state.region().overlaps(attention.corrections.region())
          || attention.state.region().overlaps(attention.contributions.region())
          || attention.corrections.region().overlaps(attention.contributions.region())) {
        return Status::overlap;
      }
    }
    output = next;
    return Status::ok;
  }

private:
  static constexpr size_t slots = static_cast<size_t>(Slot::count);

  bool ready_ = false;
  Mode mode_ = Mode::absorbed;
  Contract spec_;
  flash::Plan attention_;
  size_t tensors_ = 0;
  Segment data_[slots]{};
  long double projection_work_ = 0;

  bool better_than(const Plan& other) const {
    if (work() == other.work()) {
      return bytes() < other.bytes();
    }
    return work() < other.work();
  }

  Status attempt(Contract spec, Budget budget, Mode mode, Encoding encoding) {
    spec_ = spec;
    mode_ = mode;
    Geometry basis = mode == Mode::absorbed ? spec.compact() : spec.grid;
    Status status = layout(basis, budget.training, encoding);
    if (status != Status::ok) {
      return status;
    }
    size_t limit = kernels::minimum<size_t>(budget.bytes, PTRDIFF_MAX);
    if (tensors_ > limit) {
      return Status::insufficient_storage;
    }
    budget.bytes = limit - tensors_;
    status = flash::Plan::choose(basis, budget, attention_);
    if (status != Status::ok) {
      return status;
    }
    // For a dense workload, count operand visits by the longest
    // projection path. A strip always owns up to 32 result channels.
    auto projection = [&](size_t rows, size_t width, size_t terms) {
      size_t strips = kernels::ceil_div(width, tensor::chunk_width);
      uint64_t tasks = static_cast<uint64_t>(rows) * strips;
      long double waves = tasks / budget.workers + (tasks % budget.workers != 0);
      return waves * kernels::minimum(width, tensor::chunk_width) * (2.0L * terms + 1);
    };
    if (mode == Mode::absorbed) {
      projection_work_ = projection(basis.query_rows(), spec.rank, spec.content())
                       + projection(basis.query_rows(), spec.grid.values, spec.rank);
    } else {
      projection_work_ = projection(basis.kv_rows(), spec.content(), spec.rank)
                       + projection(basis.kv_rows(), basis.values, spec.rank);
    }
    ready_ = true;
    return Status::ok;
  }

  Status layout(Geometry basis, bool training, Encoding encoding) {
    if (mode_ == Mode::absorbed) {
      Status status = assign(Slot::absorbed, basis.query_rows(), basis.width, encoding.queries);
      if (status != Status::ok) {
        return status;
      }
      status = assign(Slot::hidden, basis.query_rows(), basis.values, encoding.hidden);
      if (status != Status::ok) {
        return status;
      }
    }
    if (mode_ == Mode::expanded || training) {
      Status status = assign(Slot::keys, basis.kv_rows(), basis.width, encoding.keys);
      if (status != Status::ok) {
        return status;
      }
      status = assign(Slot::values, basis.kv_rows(), basis.values, encoding.values);
      if (status != Status::ok) {
        return status;
      }
    }
    if (training) {
      for (size_t i = 0; i < slots / 2; ++i) {
        const auto& shape = data_[i].shape;
        Status status = assign(static_cast<Slot>(i + slots / 2), shape.rows, shape.cols, {});
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

  Status assign(Slot slot, size_t rows, size_t cols, quant::Specification encoding) {
    auto& segment = data_[static_cast<size_t>(slot)];
    segment.shape = {rows, cols, Layout::row_major, encoding};
    quant::Capacity size;
    Status status = quant::storage_for(segment.shape, size);
    if (status != Status::ok) {
      return status;
    }
    segment.first = tensors_;
    segment.data = size.data_bytes;
    segment.scales = size.scale_bytes;
    if (!kernels::checked_add(tensors_, segment.data, tensors_)
        || !kernels::checked_add(tensors_, segment.scales, tensors_) || tensors_ > PTRDIFF_MAX) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

class HostMemory {
public:
  HostMemory() = default;
  HostMemory(HostMemory&&) noexcept = default;
  HostMemory& operator=(HostMemory&&) noexcept = default;

  Status allocate(const Plan& plan) {
    if (!plan.ready()) {
      return Status::invalid_argument;
    }
    try {
      HostMemory next;
      next.data_.resize(plan.tensor_bytes());
      next.storage_ = std::make_unique<HostStorage>();
      Status status = next.storage_->allocate(plan.attention());
      if (status != Status::ok) {
        return status;
      }
      Buffer region{reinterpret_cast<uintptr_t>(next.data_.data()), next.data_.size()};
      status = plan.bind(region, next.storage_->tape(), next.views_);
      if (status != Status::ok) {
        return status;
      }
      *this = std::move(next);
      return Status::ok;
    } catch (const std::bad_alloc&) {
      return Status::insufficient_storage;
    } catch (const std::length_error&) {
      return Status::overflow;
    }
  }

  Storage views() const & {
    return storage_ ? views_ : Storage{};
  }

  Storage views() const && = delete;

  const Partitions* split() const & {
    return storage_ ? storage_->split() : nullptr;
  }

  const Partitions* split() const && = delete;

private:
  std::vector<uint8_t> data_;
  std::unique_ptr<HostStorage> storage_;
  Storage views_;
};

} // namespace aigpu::flash::latent
