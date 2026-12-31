// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "table.hpp"

namespace aigpu::dnn::embedding {

inline Status sample(const Request& request, Buffer samples, size_t position, float& result) {
  if (!request.weighted()) {
    result = 1;
    return Status::ok;
  }
  auto weights = samples.as<const float>();
  if (position >= weights.size) {
    return Status::insufficient_storage;
  }
  result = weights[position];
  return kernels::finite(result) ? Status::ok : Status::nonfinite;
}

/// Accumulate an entire encoding strip for each walk through a bag.
/// Equal maxima retain the earlier position, including signed zeros.
class Pool {
  friend struct Gather;

  Status accumulate(const Request& request, const Table& reader,
                    const Token& token, size_t position, float weight, tensor::Chunk chunk) {
    if (request.padding(token.row) && !request.lookup()) {
      return Status::ok;
    }
    for (size_t lane = 0; lane < chunk.count; ++lane) {
      float value;
      Status status = reader.read(token.row, token.slot, chunk.start + lane, value);
      if (status != Status::ok) {
        return status;
      }
      if (request.config.mode == AIGPU_EMB_MAX || request.lookup()) {
        if (!count_ || value > peaks_[lane]) {
          peaks_[lane] = value;
          positions_[lane] = position;
        }
      } else {
        sums_[lane].add(static_cast<double>(weight) * value);
      }
    }
    ++count_;
    return Status::ok;
  }

  Status emit(const Request& request, const Bag& bag, tensor::Chunk chunk,
              Buffer source, tensor::Writer& writer, Metrics& metrics) const {
    if (count_ != (request.lookup() ? 1 : bag.active)) {
      return Status::malformed;
    }
    float values[tensor::chunk_width]{};
    for (size_t lane = 0; lane < chunk.count; ++lane) {
      if (request.needs_source()) {
        size_t output = chunk.line * request.config.width + chunk.start + lane;
        source.as<uint32_t>()[output] = count_ ? positions_[lane] : missing;
      }
      if (request.config.mode == AIGPU_EMB_MAX || request.lookup()) {
        values[lane] = count_ ? peaks_[lane] : 0;
      } else {
        double denominator = count_ && request.config.mode == AIGPU_EMB_MEAN ? count_ : 1;
        Status status = narrow(sums_[lane].value() / denominator, values[lane]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return writer.store(chunk, {values, chunk.count}, metrics);
  }

  Total sums_[tensor::chunk_width];
  float peaks_[tensor::chunk_width];
  uint32_t positions_[tensor::chunk_width];
  size_t count_ = 0;
};

struct alignas(8) Gather {
  Index index;
  Tensor table;
  Buffer samples;
  Tensor output;
  Buffer source;

  size_t elements() const {
    return output.elements();
  }

  size_t tasks() const {
    return output.chunks();
  }

  bool overlaps(Region region) const {
    return index.overlaps(region) || table.overlaps(region) || output.overlaps(region)
        || samples.region().overlaps(region) || source.region().overlaps(region);
  }

  Status check() const {
    const auto& request = index.request;
    Status status = index.check();
    if (status == Status::ok) {
      status = Table::check(request, table, request.clipping());
    }
    if (status == Status::ok) {
      status = storage<float>(samples, request.weighted() ? request.config.tokens : 0);
    }
    if (status == Status::ok) {
      status = matrix(output, request.output_rows(), request.config.width, Access::writable);
    }
    if (status == Status::ok) {
      status = storage<uint32_t>(source, request.needs_source() ? request.output_cells() : 0);
    }
    if (status != Status::ok) {
      return status;
    }
    if (index.overlaps(output) || index.overlaps(source.region()) || table.overlaps(output)
        || table.overlaps(source.region()) || output.overlaps(samples.region())
        || output.overlaps(source.region()) || samples.region().overlaps(source.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval interval;
    Status status = kernels::partition(tasks(), workers, worker, interval);
    if (status != Status::ok || interval.begin == interval.end) {
      return status;
    }
    Cursor cursor;
    status = Cursor::open(index, cursor);
    Table reader;
    if (status == Status::ok) {
      status = Table::open(index.request, table, index.request.clipping(), reader);
    }
    tensor::Writer writer;
    if (status == Status::ok) {
      status = tensor::Writer::open(output, writer);
    }
    if (status != Status::ok) {
      return status;
    }
    for (size_t task = interval.begin; task < interval.end; ++task) {
      tensor::Chunk chunk;
      status = output.chunk(task, chunk);
      Bag bag;
      if (status == Status::ok) {
        status = cursor.bag(chunk.line, bag);
      }
      if (status != Status::ok) {
        return status;
      }
      Pool pool;
      for (size_t position = bag.start; position < bag.end(); ++position) {
        Token token;
        status = cursor.token(position, token);
        if (status != Status::ok || token.bag != chunk.line) {
          return Status::malformed;
        }
        float weight;
        status = sample(index.request, samples, position, weight);
        if (status == Status::ok) {
          status = pool.accumulate(index.request, reader, token, position, weight, chunk);
        }
        if (status != Status::ok) {
          return status;
        }
      }
      status = pool.emit(index.request, bag, chunk, source, writer, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

static_assert(sizeof(Gather) == 288);

} // namespace aigpu::dnn::embedding
