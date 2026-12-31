// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "gather.hpp"

namespace aigpu::dnn::embedding {

/// One owner for each physical output strip. Duplicates share that
/// owner even if they belong to different bags or have different weights.
struct alignas(8) TableGradient {
  Index index;
  Tensor upstream;
  Buffer samples;
  Buffer source;
  Tensor output;

  size_t elements() const {
    return output.elements();
  }

  size_t tasks() const {
    return output.chunks();
  }

  bool overlaps(Region region) const {
    return index.overlaps(region) || upstream.overlaps(region) || output.overlaps(region)
        || samples.region().overlaps(region) || source.region().overlaps(region);
  }

  Status check() const {
    const auto& request = index.request;
    if (!request.has(AIGPU_EMB_TABLE_GRAD)) {
      return Status::wrong_order;
    }
    Status status = index.check();
    if (status == Status::ok) {
      status = matrix(upstream, request.output_rows(), request.config.width, Access::input);
    }
    if (status == Status::ok) {
      status = storage<float>(samples, request.weighted() ? request.config.tokens : 0);
    }
    if (status == Status::ok) {
      status = storage<uint32_t>(source, request.needs_source() ? request.output_cells() : 0);
    }
    if (status == Status::ok) {
      status = matrix(output, request.gradient_rows(), request.config.width, Access::writable);
    }
    if (status != Status::ok) {
      return status;
    }
    if (index.overlaps(output) || output.overlaps(upstream) || output.overlaps(samples.region())
        || output.overlaps(source.region())) {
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
    tensor::Reader reader;
    if (status == Status::ok && !upstream.absent()) {
      status = tensor::Reader::open(upstream, reader);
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
      if (status != Status::ok) {
        return status;
      }
      Group group;
      if (!index.request.compact_gradient()) {
        status = cursor.range(chunk.line, group);
      } else if (chunk.line < index.count.unique) {
        status = cursor.group(chunk.line, group);
      }
      if (status != Status::ok) {
        return status;
      }
      status = reduce(cursor, group, reader, chunk, writer, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status contribution(const Cursor& cursor, const Token& token, size_t position,
                      const tensor::Reader& reader, tensor::Chunk chunk, Total* sums) const {
    const auto& request = index.request;
    Bag bag;
    Status status = cursor.bag(token.bag, bag);
    if (status != Status::ok || !bag.active || request.padding(token.row)) {
      return Status::malformed;
    }
    float weight;
    status = sample(request, samples, position, weight);
    if (status != Status::ok) {
      return status;
    }
    double divisor = request.config.mode == AIGPU_EMB_MEAN ? bag.active : 1;
    for (size_t lane = 0; lane < chunk.count; ++lane) {
      size_t col = chunk.start + lane;
      if (request.needs_source()) {
        size_t offset = size_t(token.bag) * request.config.width + col;
        auto winner = source.as<const uint32_t>()[offset];
        if (!bag.includes(winner)) {
          return Status::malformed;
        }
        if (winner != position) {
          Token other;
          status = cursor.token(winner, other);
          if (status != Status::ok || other.bag != token.bag || request.padding(other.row)) {
            return Status::malformed;
          }
          continue;
        }
      }
      float value;
      status = reader.read(token.bag, col, value);
      if (status != Status::ok) {
        return status;
      }
      sums[lane].add(static_cast<double>(value) * weight / divisor);
    }
    return Status::ok;
  }

  Status reduce(const Cursor& cursor, Group group, const tensor::Reader& reader,
                tensor::Chunk chunk, tensor::Writer& writer, Metrics& metrics) const {
    Total sums[tensor::chunk_width];
    for (size_t i = 0; i < group.count; ++i) {
      size_t position;
      Token token;
      Status status = cursor.occurrence(size_t(group.start) + i, position, token);
      if (status != Status::ok || token.row != group.row) {
        return Status::malformed;
      }
      status = contribution(cursor, token, position, reader, chunk, sums);
      if (status != Status::ok) {
        return status;
      }
    }
    double divisor = group.count && index.request.has(AIGPU_EMB_FREQUENCY) ? group.count : 1;
    float values[tensor::chunk_width];
    for (size_t lane = 0; lane < chunk.count; ++lane) {
      Status status = narrow(sums[lane].value() / divisor, values[lane]);
      if (status != Status::ok) {
        return status;
      }
    }
    return writer.store(chunk, {values, chunk.count}, metrics);
  }
};

/// For weighted sum, the derivative with respect to the sample
/// weight does not depend on that weight. A zero-weight occurrence
/// can therefore receive a nonzero derivative.
struct alignas(8) SampleGradient {
  Index index;
  Tensor table;
  Tensor upstream;
  Tensor output;

  size_t elements() const {
    return output.elements();
  }

  size_t tasks() const {
    return output.rows;
  }

  bool overlaps(Region region) const {
    return index.overlaps(region) || table.overlaps(region) || upstream.overlaps(region)
        || output.overlaps(region);
  }

  Status check() const {
    const auto& request = index.request;
    if (!request.has(AIGPU_EMB_SAMPLE_GRAD)) {
      return Status::wrong_order;
    }
    Status status = index.check();
    if (status == Status::ok) {
      status = Table::check(request, table, request.clipping());
    }
    if (status == Status::ok) {
      status = matrix(upstream, request.output_rows(), request.config.width, Access::input);
    }
    if (status == Status::ok) {
      status = fp32_matrix(output, request.config.tokens, 1, Access::writable);
    }
    if (status != Status::ok) {
      return status;
    }
    if (index.overlaps(output) || output.overlaps(table) || output.overlaps(upstream)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    if (!elements()) {
      return Status::ok;
    }
    const auto& request = index.request;
    Cursor cursor;
    Status status = Cursor::open(index, cursor);
    Table values;
    if (status == Status::ok) {
      status = Table::open(request, table, request.clipping(), values);
    }
    tensor::Reader dy;
    if (status == Status::ok) {
      status = tensor::Reader::open(upstream, dy);
    }
    if (status != Status::ok) {
      return status;
    }
    tensor::Destinations<1> destinations{{&output}};
    return destinations.assign(workers, worker, metrics, [&](size_t position, size_t, float* cell) {
      Token token;
      Status result = cursor.token(position, token);
      if (result != Status::ok) {
        return result;
      }
      if (request.padding(token.row)) {
        cell[0] = 0;
        return Status::ok;
      }
      Total dot;
      for (size_t col = 0; col < request.config.width; ++col) {
        float left;
        float right;
        result = values.read(token.row, token.slot, col, left);
        if (result == Status::ok) {
          result = dy.read(token.bag, col, right);
        }
        if (result != Status::ok) {
          return result;
        }
        dot.add(static_cast<double>(left) * right);
      }
      return narrow(dot.value(), cell[0]);
    });
  }
};

static_assert(sizeof(TableGradient) == 288 && sizeof(SampleGradient) == 320);

} // namespace aigpu::dnn::embedding
