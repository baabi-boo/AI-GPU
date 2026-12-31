// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "online.hpp"

namespace aigpu::flash {

template <typename Operation>
inline bool intersects(const Operation& operation, const Tensor& tensor) {
  return operation.overlaps(tensor.data.region()) || operation.overlaps(tensor.scales.region());
}

template <typename Source>
struct alignas(8) Forward {
  Source input;
  Tensor output;
  Buffer state;

  size_t elements() const {
    return output.elements();
  }

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    const Geometry& grid = input.rules.grid();
    status = row_output(output, grid.query_rows(), grid.values);
    if (status != Status::ok) {
      return status;
    }
    status = records<Record>(state, grid.query_rows(), true);
    if (status != Status::ok) {
      return status;
    }
    if (intersects(input, output) || input.overlaps(state.region()) || output.overlaps(state.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || output.overlaps(region) || state.region().overlaps(region);
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Interval chunks;
    Status status = kernels::partition(output.chunks(), workers, worker, chunks);
    if (status != Status::ok || chunks.begin == chunks.end) {
      return status;
    }
    typename Source::Reader source;
    status = Source::Reader::open(input, source);
    if (status != Status::ok) {
      return status;
    }
    tensor::Writer destination;
    status = tensor::Writer::open(output, destination);
    if (status != Status::ok) {
      return status;
    }
    size_t loaded = SIZE_MAX;
    Row row;
    Interval keys{0, input.rules.grid().keys};
    for (size_t task = chunks.begin; task < chunks.end; ++task) {
      Chunk chunk;
      status = output.chunk(task, chunk);
      if (status != Status::ok) {
        return status;
      }
      if (chunk.line != loaded) {
        status = input.rules.select(chunk.line, row);
        if (status != Status::ok) {
          return status;
        }
        loaded = chunk.line;
      }
      Accumulator accumulator;
      status = accumulator.accumulate(source, row, keys, {chunk.start, chunk.count});
      if (status != Status::ok) {
        return status;
      }
      float values[tensor::chunk_width];
      status = accumulator.normalize(chunk.count, values);
      if (status != Status::ok) {
        return status;
      }
      status = destination.store(chunk, {values, chunk.count}, metrics);
      if (status != Status::ok) {
        return status;
      }
      // All chunks recompute the same normalizer. Only the first one
      // publishes it, so the tape is independent of the launch grid.
      if (!state.absent() && chunk.start == 0) {
        Record record = Record::begin(input.rules, row, keys);
        record.weights = accumulator.weights();
        state.template as<Record>()[chunk.line] = record;
      }
    }
    return Status::ok;
  }
};

/// Publish log partitions or entropy to a tensor. An empty or padded
/// query yields a zero placeholder. Its tape count distinguishes it
/// from a nonempty row that has exactly zero entropy.
enum class Statistic : uint8_t { log_partition, entropy, peak, peak_probability };

struct alignas(8) Inspect {
  Rules rules;
  Buffer state;
  Tensor output;
  Statistic statistic = Statistic::log_partition;
  uint8_t reserved[7]{};

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return rules.overlaps(region) || state.region().overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = rules.check();
    if (status != Status::ok) {
      return status;
    }
    if (static_cast<uint8_t>(statistic) > static_cast<uint8_t>(Statistic::peak_probability)) {
      return Status::unsupported;
    }
    for (uint8_t byte : reserved) {
      if (byte) {
        return Status::invalid_argument;
      }
    }
    size_t rows = rules.grid().query_rows();
    status = records<Record>(state, rows);
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(output, rows, 1, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (rules.overlaps(state.region()) || intersects(rules, output) || output.overlaps(state.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    tensor::Destinations<1> target{{&output}};
    return target.assign(workers, worker, metrics, [&](size_t index, size_t, float* result) {
      Row row;
      Status status = rules.select(index, row);
      if (status != Status::ok) {
        return status;
      }
      const auto& record = state.as<const Record>()[index];
      status = record.check(rules, row, {0, rules.grid().keys});
      if (status != Status::ok) {
        return status;
      }
      const auto& weights = record.weights;
      if (!weights.count) {
        result[0] = 0;
        return Status::ok;
      }
      switch (statistic) {
      case Statistic::log_partition:
        return narrow(weights.log_partition(), result[0]);
      case Statistic::entropy:
        return narrow(weights.entropy(), result[0]);
      case Statistic::peak:
        return narrow(weights.maximum, result[0]);
      case Statistic::peak_probability:
        return narrow(1 / weights.mass(), result[0]);
      default:
        return Status::unsupported;
      }
    });
  }
};

using Attention = Forward<Dense>;
using ForwardLaunch = tensor::Launch<Attention>;
using InspectLaunch = tensor::Launch<Inspect>;

static_assert(sizeof(ForwardLaunch) == 672 && sizeof(InspectLaunch) == 488);

} // namespace aigpu::flash
