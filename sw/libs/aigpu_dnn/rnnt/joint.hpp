// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "example.hpp"

namespace aigpu::dnn::rnnt::detail {

struct Activation {
  Total value;
  double slope = 0;

  static Activation evaluate(uint32_t kind, Total argument) {
    double x = argument.value();
    switch (kind) {
    case AIGPU_RNNT_LINEAR:
      return {argument, 1};
    case AIGPU_RNNT_RELU:
      return x > 0 ? Activation{argument, 1} : Activation{};
    case AIGPU_RNNT_TANH: {
      auto pair = ffn::Logistic::evaluate(2*x);
      Total value;
      if (x > 1) {
        value = {1, -2 * pair.low};
      } else if (x < -1) {
        value = {-1, 2 * pair.high};
      } else {
        value = {tanh(x), 0};
      }
      return {value, 4 * pair.high * pair.low};
    }
    case AIGPU_RNNT_SILU: {
      auto pair = ffn::Logistic::evaluate(x);
      Total value;
      if (x > 0) {
        value = argument;
        ffn::multiply(value, -x, pair.low);
      } else {
        ffn::multiply(value, x, pair.high);
      }
      return {value, pair.high * fma(x, pair.low, 1)};
    }
    default:
      return {};
    }
  }
};

/// One frame/prediction pair at a time. The joint network reuses a
/// single hidden vector and vocabulary-sized score slab per sequence.
class Joint {
public:
  explicit Joint(const Example& item)
      : item_(item), values_(item.partials(Activations)), scores_(item.partials(Logits)) {}

  Joint(const Example&&) = delete;

  Status project(size_t time, size_t position, bool save_slopes) {
    const auto& c = item_.config;
    auto encoder = item_.data.source(Encoder);
    auto predictor = item_.data.source(Predictor);
    auto shift = item_.data.source(JointBias);
    double* slopes = save_slopes ? item_.slab(Slopes) : nullptr;
    for (size_t h = 0; h < c.hidden; ++h) {
      Total argument;
      argument.add(encoder[item_.row(time) * c.hidden + h]);
      argument.add(predictor[item_.prediction(position) * c.hidden + h]);
      if (shift.data) {
        argument.add(shift[h]);
      }
      Activation result = Activation::evaluate(c.activation, argument);
      if (!result.value.valid() || !__builtin_isfinite(result.slope)) {
        return Status::overflow;
      }
      values_.set(h, result.value);
      if (slopes) {
        slopes[h] = result.slope;
      }
    }
    auto projection = item_.data.source(Projection);
    auto bias = item_.data.source(Bias);
    for (size_t i = 0; i < c.classes; ++i) {
      Total sum;
      for (size_t h = 0; h < c.hidden; ++h) {
        double weight = projection[i*c.hidden + h];
        auto value = values_.get(h);
        ffn::multiply(sum, weight, value.high);
        ffn::multiply(sum, weight, value.low);
      }
      Total score;
      ffn::multiply(score, c.scale, sum.high);
      ffn::multiply(score, c.scale, sum.low);
      if (bias.data) {
        score.add(bias[i]);
      }
      if (!score.valid()) {
        return Status::overflow;
      }
      scores_.set(i, score);
    }
    return Status::ok;
  }

private:
  const Example& item_;
  Sums values_;
  Sums scores_;
};

} // namespace aigpu::dnn::rnnt::detail
