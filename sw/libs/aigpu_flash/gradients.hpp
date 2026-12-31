// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "adjoint.hpp"

namespace aigpu::flash {

namespace detail {

inline Status store_gradient(const tensor::Writer& destination, Chunk chunk,
                             const dnn::Total* sums, Metrics& metrics) {
  float values[tensor::chunk_width];
  for (size_t i = 0; i < chunk.count; ++i) {
    Status status = narrow(sums[i].value(), values[i]);
    if (status != Status::ok) {
      return status;
    }
  }
  return destination.store(chunk, {values, chunk.count}, metrics);
}

} // namespace detail

/// A worker owns an entire gradient strip. It visits only visible keys,
/// so the backward pass never materializes a score or probability matrix.
struct alignas(8) QueryGradient {
  Prepare input;
  Tensor output;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    const auto& grid = input.source.grid();
    status = row_output(output, grid.query_rows(), grid.width);
    if (status != Status::ok) {
      return status;
    }
    return intersects(input, output) ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Interval chunks;
    Status status = kernels::partition(output.chunks(), workers, worker, chunks);
    if (status != Status::ok || chunks.begin == chunks.end) {
      return status;
    }
    ReverseReader reader;
    status = ReverseReader::open(input.source, reader);
    if (status != Status::ok) {
      return status;
    }
    tensor::Writer writer;
    status = tensor::Writer::open(output, writer);
    if (status != Status::ok) {
      return status;
    }
    Pullback data;
    size_t loaded = SIZE_MAX;
    for (size_t task = chunks.begin; task < chunks.end; ++task) {
      Chunk chunk;
      status = output.chunk(task, chunk);
      if (status != Status::ok) {
        return status;
      }
      if (loaded != chunk.line) {
        status = reader.select(chunk.line, input.saved(), data);
        if (status != Status::ok) {
          return status;
        }
        loaded = chunk.line;
      }
      status = emit(reader, data, chunk, writer, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status emit(const ReverseReader& reader, const Pullback& data, Chunk chunk,
              const tensor::Writer& writer, Metrics& metrics) const {
    dnn::Total sums[tensor::chunk_width];
    Status status = data.row.visible.visit({0, input.source.grid().keys}, [&](size_t key) {
      Derivative derivative;
      Status step = reader.evaluate(data, key, derivative);
      if (step != Status::ok) {
        return step;
      }
      for (size_t lane = 0; lane < chunk.count; ++lane) {
        double feature;
        step = reader.source().query_derivative(data.row.query, key, chunk.start + lane, feature);
        if (step != Status::ok) {
          return step;
        }
        sums[lane].add(feature * derivative.d_dot);
      }
      return Status::ok;
    });
    if (status != Status::ok) {
      return status;
    }
    return detail::store_gradient(writer, chunk, sums, metrics);
  }
};

/// Accumulate dK and dV together whenever their channel strips overlap.
/// Sharing a key head across query heads changes the local reduction,
/// without adding an inter-worker dependency or atomic floating-point sum.
struct alignas(8) KeyValueGradient {
  Prepare input;
  Tensor d_keys;
  Tensor d_values;

  size_t elements() const {
    return d_keys.elements() + d_values.elements();
  }

  size_t strips() const {
    return kernels::maximum(d_keys.chunks_per_line(), d_values.chunks_per_line());
  }

  size_t tasks() const {
    return strips() * input.source.grid().kv_rows();
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || d_keys.overlaps(region) || d_values.overlaps(region);
  }

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    if (d_keys.absent() && d_values.absent()) {
      return Status::invalid_argument;
    }
    const auto& grid = input.source.grid();
    if (!d_keys.absent()) {
      status = row_output(d_keys, grid.kv_rows(), grid.width);
      if (status != Status::ok) {
        return status;
      }
    }
    if (!d_values.absent()) {
      status = row_output(d_values, grid.kv_rows(), grid.values);
      if (status != Status::ok) {
        return status;
      }
    }
    if (d_keys.elements() > SIZE_MAX - d_values.elements()) {
      return Status::overflow;
    }
    if (intersects(input, d_keys) || intersects(input, d_values) || d_keys.overlaps(d_values)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Interval work;
    Status status = kernels::partition(tasks(), workers, worker, work);
    if (status != Status::ok || work.begin == work.end) {
      return status;
    }
    ReverseReader reader;
    status = ReverseReader::open(input.source, reader);
    if (status != Status::ok) {
      return status;
    }
    tensor::Writer dk;
    tensor::Writer dv;
    if (!d_keys.absent()) {
      status = tensor::Writer::open(d_keys, dk);
      if (status != Status::ok) {
        return status;
      }
    }
    if (!d_values.absent()) {
      status = tensor::Writer::open(d_values, dv);
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t index = work.begin; index < work.end; ++index) {
      size_t line = index / strips();
      size_t start = index % strips() * tensor::chunk_width;
      Pair pair;
      pair.keys = {line, start, length(start, d_keys.cols)};
      pair.values = {line, start, length(start, d_values.cols)};
      status = accumulate(reader, input.source.grid().kv(line), pair);
      if (status != Status::ok) {
        return status;
      }
      if (pair.keys.count) {
        status = detail::store_gradient(dk, pair.keys, pair.dk, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
      if (pair.values.count) {
        status = detail::store_gradient(dv, pair.values, pair.dv, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  struct Pair {
    Chunk keys;
    Chunk values;
    dnn::Total dk[tensor::chunk_width];
    dnn::Total dv[tensor::chunk_width];
  };

  static size_t length(size_t start, size_t width) {
    return start >= width ? 0 : kernels::minimum(tensor::chunk_width, width - start);
  }

  Status accumulate(const ReverseReader& reader, Coordinate key, Pair& pair) const {
    Sequence sequence;
    Status status = input.source.input.rules.batch.get(key.batch, sequence);
    if (status != Status::ok || key.token >= sequence.keys) {
      return status;
    }
    const auto& grid = input.source.grid();
    size_t first = key.head * grid.group_size();
    for (size_t time = 0; time < sequence.queries; ++time) {
      for (size_t head = first; head < first + grid.group_size(); ++head) {
        size_t index = grid.query_row({key.batch, time, head});
        Pullback data;
        status = reader.select(index, input.saved(), data);
        if (status != Status::ok) {
          return status;
        }
        if (!data.row.visible.includes(key.token)) {
          continue;
        }
        status = contribute(reader, data, key.token, pair);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

  Status contribute(const ReverseReader& reader, const Pullback& data,
                    size_t key, Pair& pair) const {
    double weight;
    if (pair.keys.count) {
      Derivative derivative;
      Status status = reader.evaluate(data, key, derivative);
      if (status != Status::ok) {
        return status;
      }
      weight = derivative.d_value;
      for (size_t lane = 0; lane < pair.keys.count; ++lane) {
        double feature;
        status = reader.source().key_derivative(data.row.query, key, pair.keys.start + lane, feature);
        if (status != Status::ok) {
          return status;
        }
        pair.dk[lane].add(derivative.d_dot * feature);
      }
    } else {
      Score score;
      Status status = reader.source().score(data.row, key, score);
      if (status != Status::ok) {
        return status;
      }
      weight = data.record.weights.probability(score.value) * data.row.factor(key);
    }
    if (weight != 0) {
      for (size_t lane = 0; lane < pair.values.count; ++lane) {
        double upstream;
        Status status = reader.upstream(data.row.query.row, pair.values.start + lane, upstream);
        if (status != Status::ok) {
          return status;
        }
        pair.dv[lane].add(upstream * weight);
      }
    }
    return Status::ok;
  }
};

/// Match the forward broadcast policy when accumulating additive bias
/// gradients. Every physical chunk has one owner even for a shared bias.
struct alignas(8) BiasGradient {
  Prepare input;
  Tensor output;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    const auto& bias = input.source.input.rules.scoring.bias;
    if (bias.absent()) {
      return Status::invalid_argument;
    }
    status = row_output(output, bias.rows, bias.cols);
    if (status != Status::ok) {
      return status;
    }
    return intersects(input, output) ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Interval chunks;
    Status status = kernels::partition(output.chunks(), workers, worker, chunks);
    if (status != Status::ok || chunks.begin == chunks.end) {
      return status;
    }
    tensor::Writer writer;
    status = tensor::Writer::open(output, writer);
    if (status != Status::ok) {
      return status;
    }
    ReverseReader reader;
    status = ReverseReader::open(input.source, reader);
    if (status != Status::ok) {
      return status;
    }
    for (size_t index = chunks.begin; index < chunks.end; ++index) {
      Chunk chunk;
      status = output.chunk(index, chunk);
      if (status != Status::ok) {
        return status;
      }
      dnn::Total sums[tensor::chunk_width];
      status = accumulate(reader, chunk, sums);
      if (status != Status::ok) {
        return status;
      }
      status = detail::store_gradient(writer, chunk, sums, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status accumulate(const ReverseReader& reader, Chunk chunk, dnn::Total* sums) const {
    const auto& rules = input.source.input.rules;
    const auto& grid = rules.grid();
    auto contribute = [&](size_t index) {
      Pullback data;
      Status status = reader.select(index, input.saved(), data);
      if (status != Status::ok) {
        return status;
      }
      Interval keys{chunk.start, chunk.start + chunk.count};
      return data.row.visible.visit(keys, [&](size_t key) {
        Derivative derivative;
        Status step = reader.evaluate(data, key, derivative);
        if (step == Status::ok) {
          sums[key - chunk.start].add(derivative.d_raw);
        }
        return step;
      });
    };
    if (rules.scoring.scope == BiasScope::entry) {
      return contribute(chunk.line);
    }
    bool shared = rules.scoring.scope == BiasScope::shared;
    size_t first = shared ? 0 : chunk.line;
    size_t count = shared ? grid.heads : 1;
    for (size_t batch = 0; batch < grid.batches; ++batch) {
      for (size_t token = 0; token < grid.queries; ++token) {
        for (size_t head = first; head < first + count; ++head) {
          Status status = contribute(grid.query_row({batch, token, head}));
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return Status::ok;
  }
};

using QueryLaunch = tensor::Launch<QueryGradient>;
using KeyValueLaunch = tensor::Launch<KeyValueGradient>;
using BiasLaunch = tensor::Launch<BiasGradient>;

static_assert(sizeof(QueryLaunch) == 888 && sizeof(KeyValueLaunch) == 952 && sizeof(BiasLaunch) == 888);

} // namespace aigpu::flash
