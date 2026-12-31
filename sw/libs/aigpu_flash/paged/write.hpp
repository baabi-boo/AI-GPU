// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "read.hpp"

namespace aigpu::flash::paged {

/// With generation zero, source is an ordinal into the incoming token
/// stream. Otherwise it is a physical token slot with a live old lease.
struct alignas(8) Move {
  uint32_t destination = 0;
  uint32_t source = 0;
  uint64_t generation = 0;

  bool cloning() const {
    return generation != 0;
  }
};

/// The staged lease array is the union of old readable leases and new
/// exclusive reservations. Only pages born in epoch can receive writes.
struct alignas(8) Schedule {
  Pool pool;
  Buffer leases;
  Buffer moves;
  uint64_t epoch = 0;
  uint32_t count = 0;
  uint32_t incoming = 0;

  Status check() const {
    Status status = pool.check();
    if (status != Status::ok) {
      return status;
    }
    if (!epoch || !count || count > pool.slots() || incoming > count) {
      return Status::invalid_shape;
    }
    status = records<Lease>(leases, pool.pages);
    if (status != Status::ok) {
      return status;
    }
    status = records<Move>(moves, count);
    if (status != Status::ok) {
      return status;
    }
    return leases.region().overlaps(moves.region()) ? Status::overlap : Status::ok;
  }

  bool overlaps(Region region) const {
    return leases.region().overlaps(region) || moves.region().overlaps(region);
  }

  Status select(size_t i, Move& result) const {
    if (i >= count) {
      return Status::invalid_argument;
    }
    auto commands = moves.as<const Move>();
    auto owners = leases.as<const Lease>();
    const Move& move = commands[i];
    if (move.destination >= pool.slots()
        || (i && commands[i - 1].destination >= move.destination)) {
      return Status::malformed;
    }
    // A bad global ordering can evade an adjacent-pair check on two
    // otherwise valid writers. Require each writer to be the unique
    // index selected by the same deterministic destination lookup.
    size_t lo = 0;
    size_t hi = count;
    while (lo < hi) {
      size_t probe = lo + (hi - lo) / 2;
      if (commands[probe].destination < move.destination) {
        lo = probe + 1;
      } else {
        hi = probe;
      }
    }
    if (lo != i) {
      return Status::malformed;
    }
    const Lease& target = owners[move.destination / pool.tokens];
    Status status = target.require(epoch);
    if (status != Status::ok) {
      return status;
    }
    if (target.owners != 1) {
      return Status::overlap;
    }
    if (move.cloning()) {
      if (move.generation >= epoch || move.source >= pool.slots()) {
        return Status::malformed;
      }
      status = owners[move.source / pool.tokens].require(move.generation);
      if (status != Status::ok) {
        return status;
      }
    } else if (move.source >= incoming) {
      return Status::malformed;
    }
    result = move;
    return Status::ok;
  }

  Status validate() const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < count; ++i) {
      Move entry;
      status = select(i, entry);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Read a complete logical input vector and write it in bounded strips.
/// Copy-on-write uses a different path. Existing rows are copied as raw
/// bytes to avoid changing quantization when regenerating a block scale.
class RowTransfer {
public:
  static Status open(const Tensor& source, const Tensor& destination, RowTransfer& output) {
    Status status = destination.check(Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (destination.layout != Layout::row_major) {
      return Status::invalid_layout;
    }
    RowTransfer transfer;
    transfer.destination_ = &destination;
    status = tensor::Reader::open(destination, transfer.stored_);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Writer::open(destination, transfer.writer_);
    if (status != Status::ok) {
      return status;
    }
    status = quant::storage_for(destination.shape(), transfer.capacity_);
    if (status != Status::ok) {
      return status;
    }
    if (!source.absent()) {
      if (source.cols != destination.cols) {
        return Status::invalid_shape;
      }
      if (source.overlaps(destination)) {
        return Status::overlap;
      }
      status = tensor::Reader::open(source, transfer.incoming_);
      if (status != Status::ok) {
        return status;
      }
    }
    output = transfer;
    return Status::ok;
  }

  static Status open(const Tensor&&, const Tensor&, RowTransfer&) = delete;
  static Status open(const Tensor&, const Tensor&&, RowTransfer&) = delete;

  Status encode(size_t source, size_t destination, Metrics& metrics) const {
    if (!destination_ || destination >= destination_->rows) {
      return Status::invalid_argument;
    }
    size_t column = 0;
    while (column < destination_->cols) {
      size_t count = kernels::minimum(tensor::chunk_width, destination_->cols - column);
      float data[tensor::chunk_width];
      for (size_t i = 0; i < count; ++i) {
        Status status = incoming_.read(source, column + i, data[i]);
        if (status != Status::ok) {
          return status;
        }
      }
      Status status = writer_.store({destination, column, count}, {data, count}, metrics);
      if (status != Status::ok) {
        return status;
      }
      column += count;
    }
    return Status::ok;
  }

  Status clone(size_t source, size_t destination, Metrics& metrics) const {
    if (!destination_ || source >= destination_->rows || destination >= destination_->rows
        || source == destination) {
      return Status::invalid_argument;
    }
    // Validate every stored code and its scale before publishing a copy.
    // Copied rows contribute decoded zeros and peak with no conversion error.
    Metrics cloned;
    for (size_t i = 0; i < destination_->cols; ++i) {
      float value;
      Status status = stored_.physical(source, i, value);
      if (status != Status::ok) {
        return status;
      }
      auto& stats = cloned.conversion;
      stats.zeros += value == 0;
      stats.input_peak = kernels::maximum(stats.input_peak, __builtin_fabsf(value));
      ++cloned.elements;
    }
    copy(destination_->data, destination_->pitch, capacity_.line_bytes, source, destination);
    if (capacity_.scales_per_line) {
      copy(destination_->scales, destination_->scale_pitch, capacity_.scales_per_line,
           source, destination);
    }
    return metrics.add(cloned);
  }

private:
  const Tensor* destination_ = nullptr;
  quant::Capacity capacity_;
  tensor::Reader incoming_;
  tensor::Reader stored_;
  tensor::Writer writer_;

  static void copy(Buffer storage, size_t pitch, size_t bytes, size_t source, size_t destination) {
    uint8_t* data = storage.as<uint8_t>().data;
    const uint8_t* input = data + source * pitch;
    uint8_t* output = data + destination * pitch;
    for (size_t i = 0; i < bytes; ++i) {
      output[i] = input[i];
    }
  }
};

/// Incoming rows are always flattened as [token, kv_head, feature].
/// Each worker owns an entire head row in both destination tensors.
struct alignas(8) Apply {
  Schedule schedule;
  Pair incoming;
  Pair cache;

  Status check() const {
    Status status = schedule.check();
    if (status != Status::ok) {
      return status;
    }
    const Pool& pool = schedule.pool;
    status = cache.check(pool.rows(), cache.keys.cols, cache.values.cols, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (schedule.incoming) {
      size_t rows = static_cast<size_t>(schedule.incoming) * pool.heads;
      status = incoming.check(rows, cache.keys.cols, cache.values.cols, Access::input, false);
      if (status != Status::ok) {
        return status;
      }
    } else if (!incoming.absent()) {
      return Status::invalid_argument;
    }
    if (cache.overlaps(incoming) || intersects(schedule, cache.keys)
        || intersects(schedule, cache.values)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  size_t tasks() const {
    return static_cast<size_t>(schedule.count) * schedule.pool.heads;
  }

  size_t elements() const {
    return tasks() * cache.keys.cols + tasks() * cache.values.cols;
  }

  bool overlaps(Region region) const {
    return schedule.overlaps(region) || incoming.overlaps(region) || cache.overlaps(region);
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Interval assigned;
    Status status = kernels::partition(tasks(), workers, worker, assigned);
    if (status != Status::ok || assigned.begin == assigned.end) {
      return status;
    }
    status = transfer(incoming.keys, cache.keys, assigned, metrics);
    if (status != Status::ok) {
      return status;
    }
    return transfer(incoming.values, cache.values, assigned, metrics);
  }

private:
  Status transfer(const Tensor& source, const Tensor& destination, Interval assigned,
                  Metrics& metrics) const {
    RowTransfer rows;
    Status status = RowTransfer::open(source, destination, rows);
    if (status != Status::ok) {
      return status;
    }
    const Pool& pool = schedule.pool;
    Move move;
    size_t loaded = SIZE_MAX;
    for (size_t index = assigned.begin; index < assigned.end; ++index) {
      size_t ordinal = index / pool.heads;
      size_t head = index % pool.heads;
      if (ordinal != loaded) {
        status = schedule.select(ordinal, move);
        if (status != Status::ok) {
          return status;
        }
        loaded = ordinal;
      }
      size_t row = pool.row(move.destination, head);
      if (move.cloning()) {
        status = rows.clone(pool.row(move.source, head), row, metrics);
      } else {
        size_t input = static_cast<size_t>(move.source) * pool.heads + head;
        status = rows.encode(input, row, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

using ApplyLaunch = tensor::Launch<Apply>;

static_assert(sizeof(Move) == 16 && sizeof(Schedule) == 64 && sizeof(ApplyLaunch) == 360);

} // namespace aigpu::flash::paged
