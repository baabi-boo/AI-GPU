// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tape.hpp"

#include <memory>
#include <new>
#include <utility>

namespace aigpu::moe {

/// Consecutive storage sections have independent lifetimes. Inference
/// can retain only the compact prefix. Training keeps the next section
/// as well. The last section can be recycled after routing.
struct Size {
  size_t map = 0;
  size_t tape = 0;
  size_t scratch = 0;
  size_t total = 0;
};

class Plan {
public:
  const Spec& spec() const & {
    return spec_;
  }

  const Spec& spec() const && = delete;

  Size size() const {
    return size_;
  }

  bool ready() const {
    return size_.total != 0;
  }

  static Status build(Spec spec, size_t budget, Plan& output) {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    Plan plan;
    plan.spec_ = spec;
    size_t bytes = 0;
    if (!plan.summary_.reserve<Summary>(1, bytes)
        || !plan.ranges_.reserve<Range>(spec.experts, bytes)
        || !plan.assignments_.reserve<Assignment>(spec.assignments(), bytes)
        || !plan.rows_.reserve<Row>(spec.rows(), bytes)) {
      return Status::overflow;
    }
    plan.size_.map = bytes;
    if (!plan.states_.reserve<Token>(spec.tokens, bytes)
        || !plan.bids_.reserve<Bid>(spec.scores(), bytes)
        || !plan.loads_.reserve<Load>(spec.experts, bytes)) {
      return Status::overflow;
    }
    plan.size_.tape = bytes - plan.size_.map;
    if (!plan.candidates_.reserve<Candidate>(spec.candidates(), bytes)
        || !plan.orders_.reserve<uint32_t>(spec.scores(), bytes)
        || !kernels::checked_align(bytes, 8, bytes) || bytes > PTRDIFF_MAX) {
      return Status::overflow;
    }
    plan.size_.total = bytes;
    plan.size_.scratch = bytes - plan.size_.map - plan.size_.tape;
    if (bytes > budget) {
      return Status::insufficient_storage;
    }
    output = plan;
    return Status::ok;
  }

  Status bind(Buffer allocation, Map& output) const {
    if (!ready()) {
      return Status::invalid_argument;
    }
    Status status = allocation.check(size_.map, 8);
    if (status != Status::ok) {
      return status;
    }
    Map map{spec_, summary_.slice(allocation), ranges_.slice(allocation),
            assignments_.slice(allocation), rows_.slice(allocation)};
    status = map.check();
    if (status == Status::ok) {
      output = map;
    }
    return status;
  }

  Status bind(Buffer allocation, Tape& output) const {
    Tape tape;
    Status status = bind(allocation, tape.map);
    if (status != Status::ok) {
      return status;
    }
    if (allocation.bytes < size_.map + size_.tape) {
      return Status::insufficient_storage;
    }
    tape.states = states_.slice(allocation);
    tape.bids = bids_.slice(allocation);
    tape.loads = loads_.slice(allocation);
    status = tape.check();
    if (status == Status::ok) {
      output = tape;
    }
    return status;
  }

  Status bind(Buffer allocation, Workspace& output) const {
    Workspace workspace;
    Status status = bind(allocation, workspace.tape);
    if (status != Status::ok) {
      return status;
    }
    if (allocation.bytes < size_.total) {
      return Status::insufficient_storage;
    }
    workspace.candidates = candidates_.slice(allocation);
    workspace.orders = orders_.slice(allocation);
    status = workspace.check();
    if (status == Status::ok) {
      output = workspace;
    }
    return status;
  }

private:
  struct Section {
    size_t first = 0;
    size_t bytes = 0;

    template <typename Item>
    bool reserve(size_t count, size_t& offset) {
      return kernels::checked_align(offset, alignof(Item), first)
          && kernels::checked_mul(sizeof(Item), count, bytes)
          && kernels::checked_add(first, bytes, offset);
    }

    Buffer slice(Buffer whole) const {
      return {whole.address + first, bytes};
    }
  };

  Spec spec_;
  Size size_;
  Section summary_;
  Section ranges_;
  Section assignments_;
  Section rows_;
  Section states_;
  Section bids_;
  Section loads_;
  Section candidates_;
  Section orders_;
};

class HostStorage {
public:
  HostStorage() = default;
  HostStorage(HostStorage&&) noexcept = default;
  HostStorage& operator=(HostStorage&&) noexcept = default;

  Status allocate(const Plan& plan) {
    if (!plan.ready()) {
      return Status::invalid_argument;
    }
    HostStorage next;
    next.data_.reset(new (std::nothrow) unsigned char[plan.size().total]());
    if (!next.data_) {
      return Status::insufficient_storage;
    }
    next.size_ = plan.size();
    Status status = plan.bind(next.allocation(), next.workspace_);
    if (status == Status::ok) {
      *this = std::move(next);
    }
    return status;
  }

  Buffer allocation() const & {
    return data_ ? Buffer{reinterpret_cast<uintptr_t>(data_.get()), size_.total} : Buffer{};
  }

  Buffer allocation() const && = delete;

  Workspace workspace() const & {
    return data_ ? workspace_ : Workspace{};
  }

  Workspace workspace() const && = delete;

  Size size() const {
    return data_ ? size_ : Size{};
  }

private:
  std::unique_ptr<unsigned char[]> data_;
  Size size_;
  Workspace workspace_;
};

} // namespace aigpu::moe
