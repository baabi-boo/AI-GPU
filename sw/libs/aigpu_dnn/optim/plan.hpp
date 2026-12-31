// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "scan.hpp"
#include "../../aigpu_blas/ports/layout.hpp"

namespace aigpu::dnn::optim::native {

namespace ports = blas::ports;

inline constexpr size_t planes = 4;
inline constexpr size_t slots = 2 * planes;

using Storage = ports::Layout<slots>;

/// The uploaded group table, reduction records and raw FP32 gradients
/// share one allocation. Place gradients last so odd element counts
/// never induce misalignment in the binary64 records.
struct Workspace {
  Rules rules;
  Buffer gradient;
  Buffer partials;
  Buffer decision;
};

class Plan {
public:
  static Status build(const Configuration& shape, Span<const Group> groups, Plan& result) {
    LayoutInfo info;
    Status status = inspect(shape, groups, info);
    if (status != Status::ok) {
      return status;
    }
    Plan plan;
    plan.rules_.shape = shape;
    plan.rules_.channels = info.states;
    plan.rules_.active = info.active;
    status = plan.allocate_slots();
    if (status == Status::ok) {
      status = plan.measure();
    }
    if (status == Status::ok) {
      result = plan;
    }
    return status;
  }

  aigpu_opt_sizes sizes() const {
    return sizes_;
  }

  const Storage& storage() const & {
    return storage_;
  }

  const Storage& storage() const && = delete;

  bool has(size_t plane) const {
    return storage_.has(plane) && plane < planes;
  }

  size_t partials() const {
    return tiles(rules_);
  }

  size_t workspace_bytes() const {
    return sizes_.device_bytes - sizes_.arena_bytes;
  }

  size_t decision_offset() const {
    return sizes_.group_bytes + partials() * sizeof(Partial);
  }

  size_t gradient_offset() const {
    return sizes_.group_bytes + sizes_.reduction_bytes;
  }

  /// Rebind the same allocation only after a complete update or skip.
  /// A new generation distinguishes a fresh scan from stale evidence.
  Status bind(Buffer memory, uint64_t generation, Workspace& output) const {
    if (!storage_.ready()) {
      return Status::wrong_order;
    }
    Status status = memory.check(workspace_bytes(), alignof(Decision));
    if (status != Status::ok) {
      return status;
    }
    Workspace work;
    work.rules = rules_;
    work.rules.generation = generation;
    status = memory.subrange(0, sizes_.group_bytes, work.rules.table);
    if (status == Status::ok) {
      status = work.rules.check();
    }
    if (status == Status::ok) {
      status = memory.subrange(sizes_.group_bytes, partials() * sizeof(Partial), work.partials);
    }
    if (status == Status::ok) {
      status = memory.subrange(decision_offset(), sizeof(Decision), work.decision);
    }
    if (status == Status::ok) {
      status = memory.subrange(gradient_offset(), sizes_.gradient_bytes, work.gradient);
    }
    if (status == Status::ok) {
      output = work;
    }
    return status;
  }

  /// Sources are also publication destinations. Validate pairwise
  /// disjointness before beginning a synchronous in-place transaction.
  Status check(Span<const Group> groups, const aigpu_opt_arrays& arrays) const {
    if (!storage_.ready()) {
      return Status::wrong_order;
    }
    LayoutInfo info;
    Status status = inspect(rules_.shape, groups, info);
    if (status != Status::ok) {
      return status;
    }
    if (info.states != rules_.channels || info.active != rules_.active) {
      return Status::wrong_order;
    }
    Span<const float> gradient{arrays.gradient, rules_.cells()};
    Span<Summary> summary{arrays.summary, 1};
    status = gradient.check(gradient.size);
    if (status == Status::ok) {
      status = summary.check(1);
    }
    if (status != Status::ok) {
      return status;
    }
    constexpr size_t side = 3;
    Region regions[side + planes]{groups.region(rules_.shape.groups), gradient.region(gradient.size),
                                  summary.region(1)};
    float* sources[planes] = {arrays.parameter, arrays.first, arrays.second, arrays.third};
    for (size_t i = 0; i < planes; ++i) {
      if (has(i) != bool(sources[i])) {
        return Status::invalid_argument;
      }
      if (has(i)) {
        auto view = storage_.matrix(i, sources[i]);
        status = view.check();
        if (status != Status::ok) {
          return status;
        }
        regions[side + i] = view.region();
      }
    }
    for (size_t i = 1; i < side + planes; ++i) {
      for (size_t j = 0; j < i; ++j) {
        if (regions[i].overlaps(regions[j])) {
          return Status::overlap;
        }
      }
    }
    return Status::ok;
  }

private:
  Storage storage_;
  Rules rules_;
  aigpu_opt_sizes sizes_{};

  Status allocate_slots() {
    for (size_t i = 0; i < slots; ++i) {
      if (!rules_.present(i % planes)) {
        continue;
      }
      auto role = i < planes ? ports::Role::input : ports::Role::temporary;
      Status status = storage_.add(i, role, rules_.shape.rows, rules_.shape.cols);
      if (status != Status::ok) {
        return status;
      }
    }
    return storage_.seal();
  }

  Status measure() {
    size_t group_bytes;
    size_t reduction_bytes;
    size_t gradient_bytes;
    size_t total;
    if (!kernels::checked_mul(rules_.shape.groups, sizeof(Group), group_bytes)
        || !kernels::checked_mul(partials(), sizeof(Partial), reduction_bytes)
        || !kernels::checked_add(reduction_bytes, sizeof(Decision), reduction_bytes)
        || !kernels::checked_mul(rules_.cells(), sizeof(float), gradient_bytes)
        || !kernels::checked_add(storage_.bytes(), group_bytes, total)
        || !kernels::checked_add(total, reduction_bytes, total)
        || !kernels::checked_add(total, gradient_bytes, total) || total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    sizes_ = {rules_.cells(), storage_.bytes(), gradient_bytes, group_bytes,
              reduction_bytes, total, rules_.channels, 0};
    return Status::ok;
  }
};

static_assert(sizeof(aigpu_opt_sizes) == 56 && sizeof(aigpu_opt_arrays) == 6 * sizeof(void*));

} // namespace aigpu::dnn::optim::native
