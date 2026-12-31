// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arithmetic.hpp"
#include "../qkv/statistics.hpp"

namespace aigpu::dnn::ffn {

/// A token uses one full-width normalization group. Reuse the same
/// row statistics as the Q/K heads, including the pivot-relative
/// transpose for upstream vectors parallel to the centered input.
class Normalization {
public:
  static Status prepare(const Data& data, size_t token, bool enabled, Normalization& output) {
    const auto& c = data.model.config;
    if (token >= c.rows || token >= UINT32_MAX || !c.input) {
      return Status::invalid_argument;
    }
    auto x = data.source(source(AIGPU_FFN_X));
    Status status = data.model.check();
    if (status == Status::ok) {
      status = x.check(data.model.input_count());
    }
    if (status != Status::ok) {
      return status;
    }
    Normalization row;
    auto& g = row.geometry_.config;
    g.batches = 1;
    g.tokens = c.rows;
    g.heads = g.kv_heads = g.values = 1;
    g.width = c.input;
    g.epsilon = c.epsilon;
    g.normalization = c.normalization;
    row.head_.token = token;
    row.x_ = x.slice(token * c.input, c.input);
    status = qkv::Normal::compute(row.geometry_, row.head_, enabled,
                                  [&](size_t j, double& value) {
      value = row.x_[j];
      return kernels::finite(row.x_[j]) ? Status::ok : Status::nonfinite;
    }, row.normal_);
    if (status == Status::ok) {
      row.ready_ = true;
      output = row;
    }
    return status;
  }

  Status apply(size_t column, double& value) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    if (column >= x_.size) {
      return Status::invalid_argument;
    }
    value = normal_.active ? normal_.apply(x_[column]) : 0;
    return __builtin_isfinite(value) ? Status::ok : Status::overflow;
  }

  Status transpose(const Data& data, Metrics& metrics) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    const auto& c = data.model.config;
    const auto& g = geometry_.config;
    if (c.input != g.width || c.rows != g.tokens || c.normalization != g.normalization
        || c.epsilon != g.epsilon || !data.model.normalized() || !data.model.wants(AIGPU_FFN_X)) {
      return Status::wrong_order;
    }
    size_t first = size_t(head_.token) * c.input;
    auto derivatives = data.temporary(FeatureGradient);
    Status status = derivatives.check(first + c.input);
    auto gains = data.source(source(AIGPU_FFN_GAIN));
    if (status == Status::ok && data.model.has(AIGPU_FFN_GAIN)) {
      status = gains.check(c.input);
    }
    if (status != Status::ok) {
      return status;
    }
    auto input = [&](size_t j, double& value) {
      value = x_[j];
      return Status::ok;
    };
    auto upstream = [&](size_t j, double& value) {
      value = derivatives[first + j] * detail::gain(data, j);
      return __builtin_isfinite(value) ? Status::ok : Status::overflow;
    };
    qkv::Delta delta;
    status = qkv::Delta::compute(geometry_, head_, normal_, input, upstream, delta);
    if (status != Status::ok) {
      return status;
    }
    for (size_t j = 0; j < c.input; ++j) {
      double value = 0;
      if (normal_.active) {
        double dy;
        status = upstream(j, dy);
        if (status != Status::ok) {
          return status;
        }
        value = delta.apply(normal_, x_[j], dy);
      }
      status = data.write(derivative(AIGPU_FFN_X), first + j, value, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  qkv::Geometry geometry_{};
  qkv::Head head_{};
  qkv::Normal normal_{};
  Span<const float> x_{};
  bool ready_ = false;
};

static_assert(uint32_t(AIGPU_FFN_LINEAR) == uint32_t(AIGPU_QKV_LINEAR));
static_assert(uint32_t(AIGPU_FFN_RMS) == uint32_t(AIGPU_QKV_RMS));
static_assert(uint32_t(AIGPU_FFN_LAYER) == uint32_t(AIGPU_QKV_LAYER));

/// Tokens own independent statistics. Recompute each token's moments
/// on the reverse traversal instead of preserving a separate record.
template <bool Reverse>
struct Normalize {
  static bool required(const Model& model) {
    return Reverse ? model.normalized() && model.wants(AIGPU_FFN_X) : model.transform();
  }

  static size_t tasks(const Model& model) {
    return model.config.rows;
  }

  static size_t elements(const Model& model) {
    return Reverse ? model.input_count() : 0;
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t token = range.begin; token < range.end; ++token) {
      Normalization row;
      bool enabled;
      Status status = data.enabled(Enabled, token, enabled);
      if (status == Status::ok) {
        status = Normalization::prepare(data, token, enabled, row);
      }
      if (status != Status::ok) {
        return status;
      }
      if constexpr (Reverse) {
        status = row.transpose(data, metrics);
      } else {
        status = transform(data, row, token, enabled);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status transform(const Data& data, const Normalization& row, size_t token, bool active) {
    auto features = data.temporary(Features);
    auto norm = data.temporary(Standardized);
    auto offset = data.source(source(AIGPU_FFN_OFFSET));
    size_t width = data.model.config.input;
    for (size_t j = 0; j < width; ++j) {
      size_t index = token * width + j;
      double value;
      Status status = row.apply(j, value);
      if (status != Status::ok) {
        return status;
      }
      if (norm.data) {
        norm[index] = value;
      }
      double shift = offset.data ? offset[j] : 0;
      double transformed = active ? fma(value, detail::gain(data, j), shift) : 0;
      if (!__builtin_isfinite(transformed)) {
        return Status::overflow;
      }
      features[index] = transformed;
    }
    return Status::ok;
  }
};

/// One reduction per feature shared by all tokens. Standardized
/// values are saved only when a gain derivative needs them.
struct Affine {
  static bool required(const Model& model) {
    return model.affine_gradient();
  }

  static size_t tasks(const Model& model) {
    return model.config.input;
  }

  static size_t elements(const Model& model) {
    return model.count(derivative(AIGPU_FFN_GAIN)) + model.count(derivative(AIGPU_FFN_OFFSET));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    auto x = data.source(source(AIGPU_FFN_X));
    auto norm = data.temporary(Standardized);
    auto dz = data.temporary(FeatureGradient);
    const auto& c = data.model.config;
    for (size_t j = range.begin; j < range.end; ++j) {
      Total gain;
      Total shift;
      for (size_t t = 0; t < c.rows; ++t) {
        size_t index = t * c.input + j;
        if (data.model.wants(AIGPU_FFN_GAIN)) {
          double value = norm.data ? norm[index] : x[index];
          multiply(gain, value, dz[index]);
        }
        shift.add(dz[index]);
      }
      Status status = Status::ok;
      if (data.model.wants(AIGPU_FFN_GAIN)) {
        status = data.write(derivative(AIGPU_FFN_GAIN), j, gain.value(), metrics);
      }
      if (status == Status::ok && data.model.wants(AIGPU_FFN_OFFSET)) {
        status = data.write(derivative(AIGPU_FFN_OFFSET), j, shift.value(), metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

using Prepare = batch::Pass<Model, Normalize<false>>;
using Restore = batch::Pass<Model, Normalize<true>>;
using AffineGradient = batch::Pass<Model, Affine>;

} // namespace aigpu::dnn::ffn
