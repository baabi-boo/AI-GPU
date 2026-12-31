// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "training.hpp"

#include <new>
#include <stdexcept>
#include <utility>
#include <vector>

namespace aigpu::flash {

enum class Policy : uint8_t { direct, split, automatic };

/// Split specifies an exact number of ranges. In automatic mode parts
/// is an upper bound and the choice is returned before any allocation.
struct Budget {
  uint32_t workers = 1;
  uint32_t parts = 1;
  size_t bytes = 0;
  Policy policy = Policy::direct;
  bool training = false;
  bool parameters = false;

  Status check() const {
    if (!workers || !parts || (!training && parameters)) {
      return Status::invalid_argument;
    }
    switch (policy) {
    case Policy::direct:
      return parts == 1 ? Status::ok : Status::invalid_argument;
    case Policy::split:
      return parts > 1 ? Status::ok : Status::invalid_argument;
    case Policy::automatic:
      return Status::ok;
    default:
      return Status::unsupported;
    }
  }
};

/// Conservative dense-work score in feature visits on the longest
/// worker path. It does not account for mask sparsity or launch latency.
struct Estimate {
  size_t tasks = 0;
  size_t merge_tasks = 0;
  size_t longest_range = 0;
  long double compute = 0;
  long double combine = 0;

  long double total() const {
    return compute + combine;
  }
};

class Plan {
public:
  static Status choose(const Geometry& grid, Budget budget, Plan& output) {
    Status status = grid.check();
    if (status != Status::ok) {
      return status;
    }
    status = budget.check();
    if (status != Status::ok) {
      return status;
    }
    Plan next;
    next.grid_ = grid;
    next.budget_ = budget;
    if (budget.training) {
      status = TrainingStorage::capacity(grid, budget.parameters, next.tape_);
      if (status != Status::ok) {
        return status;
      }
      if (next.tape_.total > budget.bytes) {
        return Status::insufficient_storage;
      }
    }
    size_t tasks;
    if (!kernels::checked_mul(grid.query_rows(), kernels::ceil_div(grid.values, tensor::chunk_width),
                              tasks)) {
      return Status::overflow;
    }
    if (budget.policy == Policy::split) {
      status = next.consider(tasks, budget.parts);
    } else {
      status = next.consider(tasks, 1);
      if (status == Status::ok && budget.policy == Policy::automatic) {
        status = next.explore(tasks);
      }
    }
    if (status == Status::ok) {
      output = next;
    }
    return status;
  }

  bool ready() const {
    return parts_ != 0;
  }

  const Geometry& grid() const {
    return grid_;
  }

  Budget budget() const {
    return budget_;
  }

  uint32_t parts() const {
    return parts_;
  }

  uint32_t workspace_parts() const {
    return parts_ > 1 ? parts_ : 0;
  }

  TrainingStorage::Size tape() const {
    return tape_;
  }

  Partitions::Size split() const {
    return split_;
  }

  size_t bytes() const {
    return tape_.total + split_.total;
  }

  Estimate estimate() const {
    return estimate_;
  }

private:
  Geometry grid_;
  Budget budget_;
  uint32_t parts_ = 0;
  TrainingStorage::Size tape_{};
  Partitions::Size split_{};
  Estimate estimate_;

  Status explore(size_t tasks) {
    size_t cap = kernels::minimum<size_t>(budget_.parts, grid_.keys);
    // Stop at one wave. More ranges may accelerate unusual masks, but
    // require the caller to request this trade-off explicitly.
    cap = kernels::minimum(cap, static_cast<size_t>(budget_.workers) / tasks);
    if (cap < 2) {
      return Status::ok;
    }
    Partitions::Size one;
    Status status = Partitions::capacity(grid_, 1, one);
    if (status == Status::overflow) {
      return Status::ok;
    }
    if (status != Status::ok) {
      return status;
    }
    size_t available = kernels::minimum<size_t>(budget_.bytes, PTRDIFF_MAX) - tape_.total;
    cap = kernels::minimum(cap, available / one.total);
    if (cap < 2) {
      return Status::ok;
    }
    // Include a non-power-of-two endpoint. The wider induction variable
    // keeps the iteration finite at the largest 32-bit worker count.
    for (uint64_t pieces = 2; pieces < cap; pieces *= 2) {
      status = consider(tasks, static_cast<uint32_t>(pieces));
      if (status != Status::ok) {
        return status;
      }
    }
    return consider(tasks, static_cast<uint32_t>(cap));
  }

  Status consider(size_t tasks, uint32_t pieces) {
    Partitions::Size scratch{};
    if (pieces > 1) {
      Status status = Partitions::capacity(grid_, pieces, scratch);
      if (status != Status::ok) {
        return status;
      }
      if (scratch.total > PTRDIFF_MAX - tape_.total) {
        return Status::overflow;
      }
      if (scratch.total > budget_.bytes - tape_.total) {
        return Status::insufficient_storage;
      }
    }
    Estimate score;
    if (!kernels::checked_mul(tasks, pieces, score.tasks)) {
      return Status::overflow;
    }
    score.longest_range = kernels::ceil_div(grid_.keys, pieces);
    long double strip = kernels::minimum<size_t>(grid_.values, tensor::chunk_width);
    long double dot = 2.0L * grid_.width;
    long double visits = kernels::ceil_div(score.tasks, budget_.workers);
    score.compute = visits * (score.longest_range * (dot + strip) + strip);
    if (pieces > 1) {
      score.merge_tasks = tasks;
      long double merges = kernels::ceil_div(tasks, budget_.workers);
      score.combine = merges * (pieces * (strip + sizeof(Record) / sizeof(double)) + strip);
    }
    if (!parts_ || score.total() < estimate_.total()) {
      parts_ = pieces;
      estimate_ = score;
      split_ = scratch;
    }
    return Status::ok;
  }
};

/// Own typed host objects for the exact plan. Device clients can use
/// Workspace::allocate with the same plan fields and workspace_parts().
class HostStorage {
public:
  HostStorage() = default;
  HostStorage(const HostStorage&) = delete;
  HostStorage& operator=(const HostStorage&) = delete;

  Status allocate(const Plan& plan) {
    if (!plan.ready()) {
      return Status::invalid_argument;
    }
    HostStorage next;
    try {
      next.state_.resize(plan.tape().state / sizeof(Record));
      next.corrections_.resize(plan.tape().corrections / sizeof(Correction));
      next.contributions_.resize(plan.tape().contributions / sizeof(Contribution));
      next.records_.resize(plan.split().records / sizeof(Record));
      next.numerators_.resize(plan.split().numerators / sizeof(double));
    } catch (const std::bad_alloc&) {
      return Status::insufficient_storage;
    } catch (const std::length_error&) {
      return Status::insufficient_storage;
    }
    state_.swap(next.state_);
    corrections_.swap(next.corrections_);
    contributions_.swap(next.contributions_);
    records_.swap(next.records_);
    numerators_.swap(next.numerators_);
    plan_ = plan;
    split_ = {address(records_), address(numerators_), plan.workspace_parts()};
    return Status::ok;
  }

  const Plan& plan() const {
    return plan_;
  }

  TrainingStorage tape() & {
    return {address(state_), address(corrections_), address(contributions_)};
  }

  const Partitions* split() const & {
    return split_.parts ? &split_ : nullptr;
  }

  const Partitions* split() const && = delete;

private:
  Plan plan_;
  std::vector<Record> state_;
  std::vector<Correction> corrections_;
  std::vector<Contribution> contributions_;
  std::vector<Record> records_;
  std::vector<double> numerators_;
  Partitions split_;

  template <typename T>
  static Buffer address(std::vector<T>& values) {
    if (values.empty()) {
      return {};
    }
    return {reinterpret_cast<uintptr_t>(values.data()), values.size() * sizeof(T)};
  }
};

} // namespace aigpu::flash
