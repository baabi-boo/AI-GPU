// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

namespace parallel {
namespace {

using Values = std::vector<double>;

double activation(const Config& shape, double x) {
  switch (shape.activation) {
  case AIGPU_FFN_IDENTITY:
    return x;
  case AIGPU_FFN_RELU:
    return std::max(x, 0.);
  case AIGPU_FFN_SILU:
    return x / (1 + std::exp(-(shape.silu_scale ? shape.silu_scale : 1.f) * x));
  case AIGPU_FFN_GELU:
    return .5 * x * (1 + std::erf(x / std::sqrt(2.)));
  case AIGPU_FFN_GELU_TANH:
    return .5 * x * (1 + std::tanh(.7978845608028654 * (x + .044715 * x * x * x)));
  case AIGPU_FFN_SIGMOID:
    return 1 / (1 + std::exp(-x));
  default:
    CHECK(shape.activation == AIGPU_FFN_SQUARED_RELU);
    return x > 0 ? x * x : 0;
  }
}

/// Dense FP64 scalar expression, with neither rank-local staging nor
/// FFN library calls. Perturb in FP64 to avoid differencing FP32 stores.
class Oracle {
public:
  Oracle(Config shape, const Inputs& full)
      : shape_(shape)
      , input_(full) {
    for (std::size_t i = 0; i < AIGPU_FFN_COUNT; ++i) {
      values_[i].assign(full.operands[i].begin(), full.operands[i].end());
    }
  }

  Values run() const {
    Values results(shape_.rows * shape_.output, 0);
    for (std::size_t t = 0; t < shape_.rows; ++t) {
      if (!input_.enabled.empty() && !input_.enabled[t]) {
        continue;
      }
      auto features = normalize(t);
      Values hidden(shape_.hidden);
      for (std::size_t h = 0; h < shape_.hidden; ++h) {
        hidden[h] = project(features, t, h);
      }
      for (std::size_t o = 0; o < shape_.output; ++o) {
        const auto index = t * shape_.output + o;
        double down = value(AIGPU_FFN_DOWN_BIAS, o);
        for (std::size_t h = 0; h < shape_.hidden; ++h) {
          down += hidden[h] * value(AIGPU_FFN_DOWN, o * shape_.hidden + h);
        }
        down *= shape_.alpha * value(AIGPU_FFN_CHANNEL, o, 1);
        if (!input_.output_keep.empty()) {
          down *= input_.output_keep[index] * shape_.output_multiplier;
        }
        results[index] = down + shape_.beta * value(AIGPU_FFN_RESIDUAL, index);
      }
    }
    return results;
  }

  void differentiate(const Outputs& outputs) {
    constexpr auto delta = 1e-5;
    for (std::size_t i = 0; i < values_.size(); ++i) {
      auto& parameter = values_[i];
      if (shape_.gradients & bit(i)) {
        CHECK(outputs.gradients[i].size() == parameter.size());
        for (std::size_t j = 0; j < parameter.size(); ++j) {
          const auto original = parameter[j];
          parameter[j] = original + delta;
          const auto plus = objective();
          parameter[j] = original - delta;
          const auto minus = objective();
          parameter[j] = original;
          close(outputs.gradients[i][j], (plus - minus) / (2 * delta));
        }
      } else {
        CHECK(outputs.gradients[i].empty());
      }
    }
  }

private:
  Config shape_;
  const Inputs& input_;
  std::array<Values, AIGPU_FFN_COUNT> values_;

  double value(std::size_t index, std::size_t i, double fallback = 0) const {
    return values_[index].empty() ? fallback : values_[index][i];
  }

  Values normalize(std::size_t token) const {
    Values features(shape_.input);
    double mean = 0;
    for (std::size_t i = 0; i < features.size(); ++i) {
      features[i] = value(AIGPU_FFN_X, token * features.size() + i);
      mean += features[i];
    }
    if (shape_.normalization != AIGPU_FFN_LINEAR) {
      double squares = 0;
      for (auto& feature : features) {
        if (shape_.normalization == AIGPU_FFN_LAYER) {
          feature -= mean / features.size();
        }
        squares += feature * feature;
      }
      for (auto& feature : features) {
        feature /= std::sqrt(squares / features.size() + shape_.epsilon);
      }
    }
    for (std::size_t i = 0; i < features.size(); ++i) {
      auto gain = value(AIGPU_FFN_GAIN, i, 1) + bool(shape_.controls & AIGPU_FFN_UNIT_OFFSET);
      features[i] = features[i] * gain + value(AIGPU_FFN_OFFSET, i);
    }
    return features;
  }

  double project(const Values& features, std::size_t token, std::size_t h) const {
    double gate = value(AIGPU_FFN_GATE_BIAS, h);
    double up = value(AIGPU_FFN_UP_BIAS, h);
    for (std::size_t d = 0; d < features.size(); ++d) {
      gate += value(AIGPU_FFN_GATE, h * features.size() + d) * features[d];
      up += value(AIGPU_FFN_UP, h * features.size() + d) * features[d];
    }
    if (shape_.gate_limit) {
      const double limit = shape_.gate_limit;
      gate = std::min(gate, limit);
      if (!(shape_.controls & AIGPU_FFN_GATE_MAX_ONLY)) {
        gate = std::max(gate, -limit);
      }
    }
    if (shape_.up_limit) {
      const double limit = shape_.up_limit;
      up = std::clamp(up, -limit, limit);
    }
    auto hidden = activation(shape_, gate);
    if (shape_.optional & bit(AIGPU_FFN_UP)) {
      hidden *= up + shape_.up_shift;
    }
    if (!input_.hidden_keep.empty()) {
      hidden *= input_.hidden_keep[token * shape_.hidden + h] * shape_.hidden_multiplier;
    }
    return hidden;
  }

  double objective() const {
    auto results = run();
    double total = 0;
    for (std::size_t i = 0; i < results.size(); ++i) {
      total += results[i] * input_.upstream[i];
    }
    return total;
  }
};

void verify(Model model, std::uint32_t seed, bool gradients) {
  auto full = generate(model.config(), seed);
  auto expected = model.reference(full);
  auto parallel = model.combine(evaluate(model, full));
  close(parallel, expected);
  Oracle oracle(model.config(), full);
  auto outputs = oracle.run();
  CHECK(outputs.size() == parallel.result.size());
  for (std::size_t i = 0; i < outputs.size(); ++i) {
    close(parallel.result[i], outputs[i]);
  }
  if (gradients) {
    oracle.differentiate(parallel);
  }
}

void cases() {
  for (std::uint32_t activation = 0; activation <= AIGPU_FFN_SQUARED_RELU; ++activation) {
    auto shape = training();
    shape.activation = activation;
    shape.silu_scale = activation == AIGPU_FFN_SILU ? .75f : 0;
    shape.normalization = activation % 3;
    shape.epsilon = shape.normalization ? .125f : 0;
    shape.gate_limit = .211f;
    shape.up_limit = .345f;
    if (activation % 2) {
      shape.controls |= AIGPU_FFN_GATE_MAX_ONLY;
      shape.controls &= ~AIGPU_FFN_CHECKPOINT;
    }
    Strategy strategy;
    strategy.widths = {2, 1, 2};
    strategy.owner = activation % 3;
    strategy.collective.algorithm = suite::algorithms[activation % suite::algorithms.size()];
    strategy.collective.packet_bytes = 24;
    verify(Model::compile(network(3), shape, strategy), 7783 + activation, true);
  }
  auto topology = network(4);
  for (std::uint32_t mask : {0u, owner_only, mandatory, bit(AIGPU_FFN_UP), bit(AIGPU_FFN_X),
                              bit(AIGPU_FFN_CHANNEL), bit(AIGPU_FFN_DOWN_BIAS), all}) {
    auto shape = training();
    shape.gradients = mask;
    shape.controls &= ~AIGPU_FFN_CHECKPOINT;
    Strategy split;
    split.owner = 3;
    verify(Model::compile(topology, shape, split), 53478 + mask, true);
  }
  auto linear = minimal();
  linear.gradients = mandatory;
  verify(Model::compile(topology, linear), 7744, true);
  verify(Model::compile(network(1), training()), 3725, true);
  auto unbatched = training();
  unbatched.rows = unbatched.input = unbatched.output = 1;
  verify(Model::compile(topology, unbatched), 9898, true);
}

void partition_rounding() {
  auto shape = minimal();
  shape.rows = shape.input = shape.output = 1;
  shape.hidden = 2;
  shape.optional = bit(AIGPU_FFN_DOWN_BIAS);
  auto model = Model::compile(network(2), shape);
  auto x = generate(shape);
  x.operands[AIGPU_FFN_X] = {1};
  x.operands[AIGPU_FFN_GATE] = {1, 1};
  x.operands[AIGPU_FFN_DOWN] = {16777216.f, -16777216.f};
  x.operands[AIGPU_FFN_DOWN_BIAS] = {1};
  CHECK(model.reference(x).result[0] == 1.f);
  CHECK(model.combine(evaluate(model, x)).result[0] == 0.f);
}

} // namespace
} // namespace parallel

int main() {
  parallel::cases();
  parallel::partition_rounding();
  return suite::done("MLP scalar forward and finite differences");
}
