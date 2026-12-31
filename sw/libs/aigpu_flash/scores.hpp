// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "mask.hpp"
#include "rotary.hpp"

namespace aigpu::flash {

enum class BiasScope : uint8_t { entry, head, shared };

/// Scores include a head-specific temperature, optional linear relative
/// position bias and additive offsets, followed by an optional soft cap.
struct alignas(8) Scoring {
  Tensor bias;
  Buffer slopes;
  Buffer head_scales;
  float scale = 1;
  float cap = 0;
  BiasScope scope = BiasScope::entry;
  uint8_t reserved[7]{};

  bool overlaps(Region region) const {
    return bias.overlaps(region) || slopes.region().overlaps(region)
        || head_scales.region().overlaps(region);
  }

  size_t bias_rows(const Geometry& grid) const {
    switch (scope) {
    case BiasScope::entry:
      return grid.query_rows();
    case BiasScope::head:
      return grid.heads;
    case BiasScope::shared:
      return 1;
    default:
      return 0;
    }
  }

  size_t bias_row(const Query& query) const {
    if (scope == BiasScope::entry) {
      return query.row;
    }
    return scope == BiasScope::head ? query.index.head : 0;
  }

  Status check(const Geometry& grid) const {
    if (!kernels::finite(scale) || !kernels::finite(cap)) {
      return Status::nonfinite;
    }
    if (scale <= 0 || cap < 0 || !bias_rows(grid)
        || (bias.absent() && scope != BiasScope::entry)) {
      return Status::invalid_argument;
    }
    for (uint8_t byte : reserved) {
      if (byte) {
        return Status::invalid_argument;
      }
    }
    Status status = records<float>(slopes, grid.heads, true);
    if (status != Status::ok) {
      return status;
    }
    status = records<float>(head_scales, grid.heads, true);
    if (status != Status::ok) {
      return status;
    }
    return bias.absent() ? Status::ok : require_shape(bias, bias_rows(grid), grid.keys);
  }

  Status parameters(size_t head, double& factor, double& slope) const {
    float multiplier = head_scales.absent() ? 1 : head_scales.as<const float>()[head];
    float offset = slopes.absent() ? 0 : slopes.as<const float>()[head];
    if (!kernels::finite(multiplier) || !kernels::finite(offset)) {
      return Status::nonfinite;
    }
    if (multiplier <= 0) {
      return Status::invalid_argument;
    }
    factor = static_cast<double>(scale) * multiplier;
    slope = offset;
    return Status::ok;
  }
};

struct Row {
  Query query;
  Visibility visible;
  dnn::Selection keep;
  double scale = 0;
  double slope = 0;
  double dropout = 1;

  double factor(size_t key) const {
    return keep.includes(key) ? dropout : 0;
  }
};

struct alignas(8) Rules {
  Batch batch;
  Mask mask;
  Dropout dropout;
  Scoring scoring;
  Rotary rotary;
  uint64_t generation = 1;

  const Geometry& grid() const {
    return batch.grid;
  }

  bool overlaps(Region region) const {
    return batch.overlaps(region) || mask.overlaps(region) || dropout.keep.overlaps(region)
        || scoring.overlaps(region) || rotary.table.region().overlaps(region);
  }

  Status check() const {
    if (!generation) {
      return Status::invalid_argument;
    }
    Status status = batch.check();
    if (status != Status::ok) {
      return status;
    }
    status = mask.check(grid());
    if (status != Status::ok) {
      return status;
    }
    status = dropout.check(grid());
    if (status != Status::ok) {
      return status;
    }
    status = scoring.check(grid());
    return status == Status::ok ? rotary.check(grid().width) : status;
  }

  /// Evaluate metadata for one query head after descriptor validation.
  Status select(size_t index, Row& result) const {
    Row row;
    Status status = batch.query(index, row.query);
    if (status != Status::ok) {
      return status;
    }
    const auto& sequence = row.query.sequence;
    if ((sequence.queries && (!rotary.covers(sequence.query_origin)
        || !rotary.covers(sequence.query_position(sequence.queries - 1))))
        || (sequence.keys && (!rotary.covers(sequence.key_origin)
        || !rotary.covers(sequence.key_position(sequence.keys - 1))))) {
      return Status::invalid_shape;
    }
    status = mask.select(grid(), row.query, row.visible);
    if (status != Status::ok) {
      return status;
    }
    status = dropout.keep.select(index, grid().keys, row.keep);
    if (status != Status::ok) {
      return status;
    }
    row.dropout = dropout.multiplier;
    status = scoring.parameters(row.query.index.head, row.scale, row.slope);
    if (status == Status::ok) {
      result = row;
    }
    return status;
  }

  /// Full host or device-side scan of accessible selection metadata.
  Status validate() const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    for (size_t row = 0; row < grid().query_rows(); ++row) {
      Row selection;
      status = select(row, selection);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Score {
  double dot = 0;
  double value = 0;
  double derivative = 0;
  double raw = 0;
};

class Transform {
public:
  static Status open(const Rules& spec, Transform& result) {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    Transform transform;
    transform.spec_ = &spec.scoring;
    if (!spec.scoring.bias.absent()) {
      status = tensor::Reader::open(spec.scoring.bias, transform.bias_);
      if (status != Status::ok) {
        return status;
      }
    }
    result = transform;
    return Status::ok;
  }

  static Status open(const Rules&&, Transform&) = delete;

  Status apply(const Row& row, size_t key, double dot, Score& result) const {
    if (!spec_ || key >= row.query.sequence.keys) {
      return Status::invalid_argument;
    }
    double raw = dot * row.scale + row.slope * row.query.offset(key);
    if (!spec_->bias.absent()) {
      float bias;
      Status status = bias_.read(spec_->bias_row(row.query), key, bias);
      if (status != Status::ok) {
        return status;
      }
      raw += bias;
    }
    if (!__builtin_isfinite(raw)) {
      return Status::overflow;
    }
    dnn::Score score;
    dnn::softcap(raw, spec_->cap, score);
    if (!__builtin_isfinite(score.value) || !__builtin_isfinite(score.derivative)) {
      return Status::overflow;
    }
    result = {dot, score.value, score.derivative, raw};
    return Status::ok;
  }

private:
  const Scoring* spec_ = nullptr;
  tensor::Reader bias_;
};

/// Features are never expanded into a query-by-key matrix. The compensated
/// product is shared by all contiguous or paged row address mappings.
class Features {
public:
  static Status open(const Rules& rules, const Tensor& queries, const Tensor& keys,
                     const Tensor& values, Features& result) {
    const auto& grid = rules.grid();
    if (queries.cols != grid.width || keys.cols != grid.width || values.cols != grid.values
        || keys.rows != values.rows || queries.rows != grid.query_rows()) {
      return Status::invalid_shape;
    }
    Features reader;
    Status status = Transform::open(rules, reader.transform_);
    if (status != Status::ok) {
      return status;
    }
    status = HeadReader::open(queries, rules.rotary, reader.queries_);
    if (status != Status::ok) {
      return status;
    }
    status = HeadReader::open(keys, rules.rotary, reader.keys_);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Reader::open(values, reader.values_);
    if (status != Status::ok) {
      return status;
    }
    reader.width_ = grid.width;
    result = reader;
    return Status::ok;
  }

  static Status open(const Rules&&, const Tensor&, const Tensor&, const Tensor&, Features&) = delete;
  static Status open(const Rules&, const Tensor&&, const Tensor&, const Tensor&, Features&) = delete;
  static Status open(const Rules&, const Tensor&, const Tensor&&, const Tensor&, Features&) = delete;
  static Status open(const Rules&, const Tensor&, const Tensor&, const Tensor&&, Features&) = delete;

  Status score(const Row& row, size_t key, size_t physical, Score& result) const {
    if (key >= row.query.sequence.keys) {
      return Status::invalid_argument;
    }
    uint32_t position = row.query.sequence.key_position(key);
    dnn::Total sum;
    for (size_t channel = 0; channel < width_; ++channel) {
      double q;
      Status status = queries_.read(row.query.row, row.query.position, channel, q);
      if (status != Status::ok) {
        return status;
      }
      double k;
      status = keys_.read(physical, position, channel, k);
      if (status != Status::ok) {
        return status;
      }
      sum.add(q * k);
    }
    return transform_.apply(row, key, sum.value(), result);
  }

  Status value(size_t physical, size_t channel, double& result) const {
    float value;
    Status status = values_.read(physical, channel, value);
    if (status == Status::ok) {
      result = value;
    }
    return status;
  }

  Status query_derivative(const Query& query, size_t key, size_t physical, size_t channel,
                          double& result) const {
    return keys_.pullback(physical, query.sequence.key_position(key), query.position, channel, result);
  }

  Status key_derivative(const Query& query, size_t key, size_t channel, double& result) const {
    return queries_.pullback(query.row, query.position, query.sequence.key_position(key),
                             channel, result);
  }

private:
  HeadReader queries_;
  HeadReader keys_;
  tensor::Reader values_;
  Transform transform_;
  size_t width_ = 0;
};

struct alignas(8) Dense {
  Rules rules;
  Tensor queries;
  Tensor keys;
  Tensor values;

  Status check() const {
    Status status = rules.check();
    if (status != Status::ok) {
      return status;
    }
    status = rules.grid().check_query(queries);
    if (status != Status::ok) {
      return status;
    }
    status = rules.grid().check_key(keys);
    return status == Status::ok ? rules.grid().check_value(values) : status;
  }

  bool overlaps(Region region) const {
    return rules.overlaps(region) || queries.overlaps(region) || keys.overlaps(region)
        || values.overlaps(region);
  }

  class Reader {
  public:
    static Status open(const Dense& source, Reader& result) {
      Status status = source.check();
      if (status != Status::ok) {
        return status;
      }
      Reader reader;
      status = Features::open(source.rules, source.queries, source.keys, source.values, reader.data_);
      if (status == Status::ok) {
        reader.grid_ = &source.rules.grid();
        result = reader;
      }
      return status;
    }

    static Status open(const Dense&&, Reader&) = delete;

    Status score(const Row& row, size_t key, Score& result) const {
      if (!grid_) {
        return Status::invalid_argument;
      }
      return data_.score(row, key, row.query.kv_row(*grid_, key), result);
    }

    Status value(const Query& query, size_t key, size_t channel, double& result) const {
      if (!grid_ || key >= query.sequence.keys) {
        return Status::invalid_argument;
      }
      return data_.value(query.kv_row(*grid_, key), channel, result);
    }

    Status query_derivative(const Query& query, size_t key, size_t channel, double& result) const {
      if (!grid_ || key >= query.sequence.keys) {
        return Status::invalid_argument;
      }
      return data_.query_derivative(query, key, query.kv_row(*grid_, key), channel, result);
    }

    Status key_derivative(const Query& query, size_t key, size_t channel, double& result) const {
      if (!grid_ || key >= query.sequence.keys) {
        return Status::invalid_argument;
      }
      return data_.key_derivative(query, key, channel, result);
    }

  private:
    Features data_;
    const Geometry* grid_ = nullptr;
  };
};

static_assert(sizeof(Scoring) == 112 && sizeof(Rules) == 360 && sizeof(Dense) == 552);

} // namespace aigpu::flash
