// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../ffn/arithmetic.hpp"
#include "../qkv/statistics.hpp"

namespace aigpu::dnn::cross::detail {

/// Each span belongs to an already validated frame. The lower
/// component remains live until the last consumer, including through
/// the output projection and both transposed matrix products.
struct Pairs {
  Span<double> storage;

  size_t size() const {
    return storage.size / 2;
  }

  Total get(size_t i) const {
    return {storage[2 * i], storage[2 * i + 1]};
  }

  void set(size_t i, Total value) const {
    storage[2 * i] = value.high;
    storage[2 * i + 1] = value.low;
  }

  void clear(size_t base, size_t count) const {
    for (size_t i = 0; i < count; ++i) {
      set(base + i, {});
    }
  }

  void add(size_t index, double a, double b) const {
    Total sum = get(index);
    ffn::multiply(sum, a, b);
    set(index, sum);
  }
};

/// Use the pivot-relative RMS transpose from packed QKV on a
/// single token. Addressing stays in the outer size_t token domain,
/// independent of the 32-bit row identity in the head operator.
struct Input {
  Span<const float> x;
  Span<const float> gain;
  Span<double> records;
  size_t width;
  float epsilon;

  static Input bind(const Data& data, bool query) {
    const auto& c = data.model.config;
    size_t slot = Model::source(query ? AIGPU_CROSS_X : AIGPU_CROSS_MEMORY);
    size_t scales = Model::source(query ? AIGPU_CROSS_X_GAIN : AIGPU_CROSS_MEMORY_GAIN);
    return {data.source(slot), data.source(scales), data.temporary(query ? XStats : MemoryStats),
            query ? c.input : c.memory, c.epsilon};
  }

  qkv::Geometry geometry() const {
    qkv::Geometry geometry;
    auto& config = geometry.config;
    config.batches = config.tokens = config.heads = config.kv_heads = config.values = 1;
    config.width = static_cast<uint32_t>(width);
    config.normalization = AIGPU_QKV_RMS;
    config.epsilon = epsilon;
    return geometry;
  }

  Status prepare(size_t token) const {
    if (!records.data) {
      return Status::ok;
    }
    if (!width || token >= x.size / width || token >= records.size / 4) {
      return Status::insufficient_storage;
    }
    qkv::Normal norm;
    auto source = [&](size_t i, double& result) {
      result = x[token * width + i];
      return Status::ok;
    };
    Status status = qkv::Normal::compute(geometry(), {}, true, source, norm);
    if (status == Status::ok) {
      size_t i = 4 * token;
      records[i] = norm.inverse;
      records[i + 1] = norm.squares;
      records[i + 2] = norm.pivot;
      records[i + 3] = norm.anchor;
    }
    return status;
  }

  Status statistics(size_t token, qkv::Normal& result) const {
    if (!records.data || token >= records.size / 4) {
      return Status::insufficient_storage;
    }
    size_t i = 4 * token;
    double anchor = records[i + 3];
    if (!(anchor >= 0 && anchor < width) || uint32_t(anchor) != anchor) {
      return Status::malformed;
    }
    auto g = geometry();
    qkv::Normal norm;
    norm.active = 1;
    norm.identity = g.record({});
    norm.inverse = records[i];
    norm.squares = records[i + 1];
    norm.pivot = records[i + 2];
    norm.anchor = static_cast<uint32_t>(anchor);
    Status status = norm.check(g, {}, true);
    if (status == Status::ok) {
      result = norm;
    }
    return status;
  }

  double base(size_t token, size_t column) const {
    double value = x[token * width + column];
    return records.data ? value * records[4 * token] : value;
  }

  double scale(size_t column) const {
    return gain.data ? gain[column] : 1;
  }

  double value(size_t token, size_t column) const {
    return base(token, column) * scale(column);
  }
};

/// A projected column is either resident or recomputed with exactly
/// the same input order. At no point are projected features rounded
/// to a public transfer format just to feed the next stage.
struct Projected {
  Bank bank;
  Input input;
  Span<const float> weights;
  Span<const float> bias;
  Span<double> values;
  Pairs derivatives;

  static Projected bind(const Data& data, const Geometry& g, Projection which) {
    Bank bank = g.bank(which);
    size_t position = static_cast<size_t>(which);
    // An uncapped key bias shifts every visible logit by the same
    // constant. Eliminate it before adding it to smaller key features.
    bool constant = which == Projection::key && !data.model.config.cap;
    auto bias = constant ? Span<const float>{} : data.source(Model::source(bank.bias));
    return {bank, Input::bind(data, which == Projection::query),
            data.source(Model::source(bank.matrix)), bias,
            data.temporary(QueryProjection + position), {data.temporary(QuerySlope + position)}};
  }

  double compute(size_t token, size_t feature) const {
    Total sum;
    if (bias.data) {
      sum.add(bias[feature]);
    }
    size_t row = feature * bank.input;
    for (size_t i = 0; i < bank.input; ++i) {
      ffn::multiply(sum, weights[row + i], input.value(token, i));
    }
    return sum.value();
  }

  double at(size_t row, size_t column) const {
    if (values.data) {
      return values[row * bank.depth + column];
    }
    return compute(row / bank.heads, bank.feature(row % bank.heads, column));
  }

  Status fill(size_t token) const {
    if (!values.data) {
      return Status::ok;
    }
    size_t features = bank.features();
    if (!features || token >= values.size / features) {
      return Status::insufficient_storage;
    }
    for (size_t i = 0; i < features; ++i) {
      double value = compute(token, i);
      if (!__builtin_isfinite(value)) {
        return Status::overflow;
      }
      values[token * features + i] = value;
    }
    return Status::ok;
  }

  void transpose(size_t token, size_t column, Total& sum) const {
    for (size_t f = 0; f < bank.features(); ++f) {
      Total dy = derivatives.get(token * bank.features() + f);
      double w = weights[f * bank.input + column];
      ffn::multiply(sum, dy.high, w);
      ffn::multiply(sum, dy.low, w);
    }
  }

  double parameter(bool intercept, size_t index) const {
    if (intercept && !bias.data) {
      return 0;
    }
    size_t feature = intercept ? index : index / bank.input;
    size_t column = index % bank.input;
    Total sum;
    for (size_t t = 0; t < bank.tokens; ++t) {
      Total gradient = derivatives.get(t * bank.features() + feature);
      if (intercept) {
        sum.merge(gradient);
      } else {
        double x = input.value(t, column);
        ffn::multiply(sum, gradient.high, x);
        ffn::multiply(sum, gradient.low, x);
      }
    }
    return sum.value();
  }
};

struct Encode {
  static bool required(const Model& m) {
    return m.cache() || m.norm(true) || m.norm(false);
  }

  static size_t query_tasks(const Model& m, const Geometry& g) {
    return m.cache() || m.norm(true) ? g.q.tokens : 0;
  }

  static size_t tasks(const Model& m) {
    auto g = m.geometry();
    return query_tasks(m, g) + (m.cache() || m.norm(false) ? g.k.tokens : 0);
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    Geometry g = data.model.geometry();
    Projected q = Projected::bind(data, g, Projection::query);
    Projected k = Projected::bind(data, g, Projection::key);
    Projected v = Projected::bind(data, g, Projection::value);
    size_t split = query_tasks(data.model, g);
    for (size_t i = range.begin; i < range.end; ++i) {
      bool query = i < split;
      const auto& source = query ? q : k;
      size_t token = query ? i : i - split;
      Status status = source.input.prepare(token);
      if (status == Status::ok) {
        status = source.fill(token);
      }
      if (!query && status == Status::ok) {
        status = v.fill(token);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::cross::detail
