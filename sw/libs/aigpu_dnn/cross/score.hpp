// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "project.hpp"

namespace aigpu::dnn::cross::detail {

/// Byte masks are canonical before upload. Disabled queries suppress
/// the entire residual path. Keys are selected for the caller batch,
/// even if the memory projection itself broadcasts across batches.
struct Masks {
  Span<const uint8_t> queries;
  Span<const uint8_t> keys;
  Span<const uint8_t> visible;
  Span<const uint8_t> keep;
  size_t query_length;
  size_t key_length;
  uint32_t left;
  uint32_t right;
  int32_t offset;
  double multiplier;

  static Masks bind(const Data& data) {
    const auto& c = data.model.config;
    return {data.planes[Model::Queries].as<const uint8_t>(),
            data.planes[Model::Keys].as<const uint8_t>(),
            data.planes[Model::Visible].as<const uint8_t>(),
            data.planes[Model::Keep].as<const uint8_t>(),
            c.queries, c.keys, c.left, c.right, c.offset, c.multiplier};
  }

  bool active(size_t token) const {
    return !queries.data || queries[token];
  }

  int64_t distance(Query query, size_t key) const {
    return int64_t(key) - int64_t(query.position) - int64_t(offset);
  }

  Interval window(Query query) const {
    int64_t center = int64_t(query.position) + int64_t(offset);
    size_t begin = left == UINT32_MAX ? 0 : clamp(center - left);
    size_t end = right == UINT32_MAX ? key_length : clamp(center + right + 1);
    return {begin, end};
  }

  bool include(Query query, size_t key) const {
    if (keys.data && !keys[query.batch * key_length + key]) {
      return false;
    }
    size_t token = query.batch * query_length + query.position;
    return !visible.data || visible[token * key_length + key];
  }

  double dropout(size_t row, size_t key) const {
    return !keep.data ? 1 : (keep[row * key_length + key] ? multiplier : 0);
  }

private:
  size_t clamp(int64_t position) const {
    if (position <= 0) {
      return 0;
    }
    return position >= int64_t(key_length) ? key_length : size_t(position);
  }
};

struct Score {
  double dot = 0;
  double value = 0;
  double slope = 1;

  void soften(double cap) {
    if (cap) {
      double t = value / cap;
      value = cap * tanh(t);
      // The small logistic complement remains representable after
      // tanh(t) itself has rounded to a signed unit.
      auto logistic = ffn::Logistic::evaluate(2 * t);
      slope = 4 * logistic.high * logistic.low;
    }
  }
};

/// Query and memory gradients are consumed by different output
/// owners. Both regenerate a score from the same projection records.
struct Attention {
  Geometry g;
  Masks masks;
  Projected q;
  Projected k;
  Projected v;
  Span<const float> scales;
  Span<const float> slopes;
  double scale;
  double cap;
  Pairs context;

  static Attention bind(const Data& data) {
    Geometry g = data.model.geometry();
    return {g, Masks::bind(data), Projected::bind(data, g, Projection::query),
            Projected::bind(data, g, Projection::key), Projected::bind(data, g, Projection::value),
            data.source(Model::source(AIGPU_CROSS_HEAD_SCALE)),
            data.source(Model::source(AIGPU_CROSS_SLOPE)),
            data.model.config.scale, data.model.config.cap, {data.temporary(Context)}};
  }

  double factor(size_t head) const {
    return scales.data ? scale * scales[head] : scale;
  }

  double position(Query query, size_t key) const {
    // Without the nonlinear cap the translated query position is
    // a common additive shift. Removing it before multiplication
    // keeps both logits and slope gradients independent of origin.
    return cap ? double(masks.distance(query, key)) : double(key);
  }

  Status score(Query query, size_t key, Score& result) const {
    size_t row = g.row(query);
    size_t kv = g.kv_row(query, key);
    Total sum;
    for (size_t i = 0; i < g.q.depth; ++i) {
      ffn::multiply(sum, q.at(row, i), k.at(kv, i));
    }
    Score score;
    score.dot = sum.value();
    double factor = this->factor(query.head);
    Total value;
    ffn::multiply(value, sum.high, factor);
    ffn::multiply(value, sum.low, factor);
    if (slopes.data) {
      ffn::multiply(value, slopes[query.head], position(query, key));
    }
    if (!sum.valid() || !value.valid()) {
      return Status::overflow;
    }
    score.value = value.value();
    score.soften(cap);
    result = score;
    return Status::ok;
  }

  /// Compute the derivative of an individual probability before
  /// applying the softmax transpose. Context now holds dContext.
  Total importance(size_t row, size_t kv_row, double dropout) const {
    Total value;
    if (dropout) {
      for (size_t i = 0; i < g.v.depth; ++i) {
        Total slope = context.get(g.context(row, i));
        double x = v.at(kv_row, i);
        ffn::multiply(value, slope.high, x);
        ffn::multiply(value, slope.low, x);
      }
      if (dropout != 1) {
        Total adjusted;
        ffn::multiply(adjusted, value.high, dropout);
        ffn::multiply(adjusted, value.low, dropout);
        return adjusted;
      }
    }
    return value;
  }
};

struct Row {
  double peak = 0;
  Total mass;

  Status write(Span<double> storage, size_t row) const {
    if (!storage.data || row >= storage.size / 3) {
      return Status::insufficient_storage;
    }
    if (!__builtin_isfinite(peak) || !mass.valid() || (mass.value() && mass.value() < 1)) {
      return Status::overflow;
    }
    storage[3 * row] = peak;
    storage[3 * row + 1] = mass.high;
    storage[3 * row + 2] = mass.low;
    return Status::ok;
  }

  static Status read(Span<double> storage, size_t row, Row& result) {
    if (!storage.data || row >= storage.size / 3) {
      return Status::insufficient_storage;
    }
    Row record{storage[3 * row], {storage[3 * row + 1], storage[3 * row + 2]}};
    if (!__builtin_isfinite(record.peak) || !record.mass.valid()
        || (record.mass.value() && record.mass.value() < 1)) {
      return Status::malformed;
    }
    result = record;
    return Status::ok;
  }

  double weight(Score score) const {
    return exp(score.value - peak);
  }

  double probability(Score score) const {
    return mass.value() ? weight(score) / mass.value() : 0;
  }

  /// The unnormalized denominator and weighted upstream both keep
  /// a low part. A single dominant term may be indistinguishable from
  /// one in binary64 yet still have a measurable FP32 pullback.
  double derivative(Score score, double probability, Total upstream, Total weighted) const {
    Total difference{-weighted.high, -weighted.low};
    ffn::multiply(difference, upstream.high, mass.high);
    ffn::multiply(difference, upstream.high, mass.low);
    ffn::multiply(difference, upstream.low, mass.high);
    ffn::multiply(difference, upstream.low, mass.low);
    return probability * (difference.value() / mass.value()) * score.slope;
  }
};

} // namespace aigpu::dnn::cross::detail
