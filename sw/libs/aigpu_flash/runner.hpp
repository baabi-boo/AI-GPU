// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "training.hpp"
#include "../aigpu_blas/engine.hpp"

#include <utility>

namespace aigpu::flash {

using blas::device::Engine;
using blas::device::Invocation;
using blas::device::Outcome;
using blas::device::Stage;

inline Invocation invocation(const BuildRotary& op) {
  return {"aigpu_flash_angles", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Rotate& op) {
  return {"aigpu_flash_rotate", op.output.chunks(), Stage::multiply};
}

inline Invocation invocation(const Attention& op) {
  return {"aigpu_flash_dense", op.output.chunks(), Stage::multiply};
}

inline Invocation invocation(const Inspect& op) {
  return {"aigpu_flash_inspect", op.output.chunks(), Stage::reduce};
}

inline Invocation invocation(const DensePartial& op) {
  return {"aigpu_flash_partial", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Combine& op) {
  return {"aigpu_flash_combine", op.output.chunks(), Stage::reduce};
}

inline Invocation invocation(const Prepare& op) {
  return {"aigpu_flash_prepare", op.source.grid().query_rows(), Stage::reduce};
}

inline Invocation invocation(const QueryGradient& op) {
  return {"aigpu_flash_dq", op.output.chunks(), Stage::multiply};
}

inline Invocation invocation(const KeyValueGradient& op) {
  return {"aigpu_flash_dkv", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const BiasGradient& op) {
  return {"aigpu_flash_dbias", op.output.chunks(), Stage::reduce};
}

inline Invocation invocation(const ParameterSums& op) {
  return {"aigpu_flash_head_sums", op.input.source.grid().heads, Stage::reduce};
}

inline Invocation invocation(const ParameterGradient& op) {
  return {"aigpu_flash_parameters", op.tasks(), Stage::reduce};
}

class Device {
public:
  explicit Device(Engine& engine)
      : engine_(engine) {}

  const Outcome& last() const {
    return last_;
  }

  template <typename Operation>
  Status run(const Operation& operation, Metrics& metrics) {
    last_ = engine_.run(operation, &metrics);
    if (!last_.success() && last_.status == Status::ok) {
      return Status::rejected;
    }
    return last_.status;
  }

private:
  Engine& engine_;
  Outcome last_;
};

/// One host owner for a device allocation containing the training tape,
/// optional parameter reduction and optional split-forward workspace.
class Workspace {
public:
  Workspace() = default;
  Workspace(Workspace&&) noexcept = default;
  Workspace& operator=(Workspace&&) noexcept = default;

  static Outcome allocate(const Engine& engine, const Geometry& grid, bool training,
                          bool parameters, uint32_t pieces, Workspace& output) {
    if (!engine.context().device || (!training && parameters) || (!training && !pieces)) {
      return {Status::invalid_argument, Stage::validate};
    }
    Status status = grid.check();
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    TrainingStorage::Size tape{};
    Partitions::Size scratch{};
    if (training) {
      status = TrainingStorage::capacity(grid, parameters, tape);
      if (status != Status::ok) {
        return {status, Stage::validate};
      }
    }
    if (pieces) {
      status = Partitions::capacity(grid, pieces, scratch);
      if (status != Status::ok) {
        return {status, Stage::validate};
      }
    }
    size_t bytes;
    if (!kernels::checked_add(tape.total, scratch.total, bytes) || bytes > PTRDIFF_MAX) {
      return {Status::overflow, Stage::validate};
    }
    Workspace next;
    next.device_ = engine.context().device;
    next.storage_ = std::make_unique<blas::wmma::detail::Allocation>();
    Outcome allocated = next.storage_->allocate(engine.context(), bytes);
    if (!allocated.success()) {
      return allocated;
    }
    Buffer allocation = next.storage_->buffer();
    if (training) {
      Buffer segment;
      status = allocation.subrange(0, tape.total, segment);
      if (status == Status::ok) {
        status = TrainingStorage::bind(segment, grid, parameters, next.tape_);
      }
      if (status != Status::ok) {
        return {status, Stage::allocate};
      }
    }
    if (pieces) {
      Buffer segment;
      status = allocation.subrange(tape.total, scratch.total, segment);
      if (status == Status::ok) {
        status = Partitions::bind(segment, grid, pieces, next.split_);
      }
      if (status != Status::ok) {
        return {status, Stage::allocate};
      }
    }
    output = std::move(next);
    return {};
  }

  bool matches(const Engine& engine) const {
    return storage_ && engine.context().device == device_;
  }

  TrainingStorage tape() const {
    return storage_ ? tape_ : TrainingStorage{};
  }

  const Partitions* split() const & {
    return storage_ && split_.parts ? &split_ : nullptr;
  }

  const Partitions* split() const && = delete;

  size_t bytes() const {
    return storage_ ? storage_->buffer().bytes : 0;
  }

private:
  vx_device_h device_ = nullptr;
  std::unique_ptr<blas::wmma::detail::Allocation> storage_;
  TrainingStorage tape_;
  Partitions split_;
};

} // namespace aigpu::flash
