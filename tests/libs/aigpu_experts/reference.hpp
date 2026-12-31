// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "aigpu_moe/experts/backward.hpp"
#include "aigpu_moe/reference.hpp"

namespace expert_test {

using namespace moe_test;
namespace e = aigpu::moe::experts;
using aigpu::dnn::Activation;

struct Field {
  Pitched table;
  std::vector<double> values;

  Field(size_t height, size_t width, unsigned seed, q::Specification spec = {}, Layout layout = rows)
      : table({height, width, layout, spec}) {
    auto source = signal(height * width, seed);
    for (float& x : source) {
      x *= .03125f;
    }
    auto packed = table.fill(source);
    values.assign(packed.begin(), packed.end());
  }

  Tensor tensor() {
    return table.tensor();
  }

  double at(size_t row, size_t col) const {
    return values.at(row * table.shape.cols + col);
  }
};

struct Coefficients {
  Field matrix;
  Field bias;
  bool enabled;

  Coefficients(size_t experts, size_t out, size_t in, unsigned seed,
               bool enabled, q::Specification spec = {})
      : matrix(experts * out, in, seed, spec, columns)
      , bias(experts, out, seed + 1)
      , enabled(enabled) {}

  e::Parameter parameter() {
    return {matrix.tensor(), enabled ? bias.tensor() : Tensor{}};
  }

  template <typename Feature>
  double linear(size_t expert, size_t channel, Feature value) const {
    double sum = enabled ? bias.at(expert, channel) : 0;
    size_t row = expert * bias.table.shape.cols + channel;
    for (size_t i = 0; i < matrix.table.shape.cols; ++i) {
      sum += matrix.at(row, i) * value(i);
    }
    return sum;
  }
};

inline std::vector<float> as_float(const std::vector<double>& values) {
  return {values.begin(), values.end()};
}

inline double activate(double x, Activation kind) {
  switch (kind) {
  case Activation::silu:
    return x / (1 + std::exp(-x));
  case Activation::gelu:
    return x * .5 * std::erfc(-x / std::sqrt(2.0));
  case Activation::gelu_tanh:
    return x * .5 * (1 + std::tanh(std::sqrt(2 / std::acos(-1.0)) * (x + .044715 * x * x * x)));
  case Activation::relu:
    return std::max(0.0, x);
  case Activation::identity:
    return x;
  default:
    REQUIRE(false);
    return 0;
  }
}

struct Prediction {
  std::vector<double> gate;
  std::vector<double> up;
  std::vector<double> product;
  std::vector<double> projected;
  std::vector<double> result;
  double loss = 0;

  Prediction(Spec spec, e::Widths channels)
      : gate(spec.rows() * channels.hidden)
      , up(gate.size())
      , product(gate.size())
      , projected(spec.rows() * channels.output)
      , result(size_t(spec.tokens) * channels.output) {}
};

struct Model {
  Problem route;
  std::vector<double> logits;
  e::Widths shape;
  e::Nonlinearity activation;
  e::Source source = e::Source::tokens;
  Field x;
  Field skip;
  Field incoming;
  Coefficients gate;
  Coefficients up;
  Coefficients down;
  double alpha = -.75;
  double beta = .25;
  bool tied = false;
  m::Regularization penalty{.0625f, .03125f};

  Model(Problem routing, e::Widths widths, bool biases, e::Source order = e::Source::tokens,
        q::Specification spec = {})
      : route(std::move(routing))
      , logits(route.logits.begin(), route.logits.end())
      , shape(widths)
      , source(order)
      , x(order == e::Source::tokens ? route.spec.tokens : route.spec.rows(), widths.input,
          5, spec, columns)
      , skip(route.spec.tokens, widths.output, 8)
      , incoming(route.spec.tokens, widths.output, 11, {}, columns)
      , gate(route.spec.experts, widths.hidden, widths.input, 13, biases, spec)
      , up(route.spec.experts, widths.hidden, widths.input, 15, biases, spec)
      , down(route.spec.experts, widths.output, widths.hidden, 17, biases, spec) {}

  e::Geometry geometry() const {
    return {shape, activation};
  }

  e::Network network(m::Map map) {
    e::Parameters weights{gate.parameter(), up.parameter(), down.parameter()};
    return {map, geometry(), weights, x.tensor(), source};
  }

  e::Forward setup(m::Map map, e::Memory memory, Tensor output) {
    Tensor residual = beta ? (tied ? x.tensor() : skip.tensor()) : Tensor{};
    return {network(map), {output, residual, float(alpha), float(beta)}, memory.forward};
  }

  e::Plan plan(e::Mode mode, e::Encoding types = {}) const {
    e::Plan result;
    REQUIRE(e::Plan::build(route.spec, geometry(), mode, types, SIZE_MAX, result) == Status::ok);
    return result;
  }

  Prediction predict() const {
    const auto& spec = route.spec;
    Reference dispatch(spec);
    dispatch.compute(logits, route.correction, route.enabled);
    Prediction out(spec, shape);
    auto clip = [&](double value) {
      double bound = activation.clip;
      return bound ? std::clamp(value, -bound, bound) : value;
    };
    for (size_t token = 0; token < spec.tokens; ++token) {
      for (size_t col = 0; col < shape.output; ++col) {
        out.result[token * shape.output + col] = beta * (tied ? x : skip).at(token, col);
      }
      for (size_t rank = 0; rank < spec.top; ++rank) {
        size_t index = token * spec.top + rank;
        size_t row = dispatch.positions[index];
        if (row == m::none) {
          continue;
        }
        auto id = dispatch.choices[index];
        auto read = [&](size_t lane) {
          return x.at(source == e::Source::tokens ? token : row, lane);
        };
        for (size_t col = 0; col < shape.hidden; ++col) {
          size_t offset = row * shape.hidden + col;
          double a = out.gate[offset] = gate.linear(id, col, read);
          double b = out.up[offset] = up.linear(id, col, read);
          out.product[offset] = activate(clip(a), activation.function.kind) * clip(b);
        }
        for (size_t col = 0; col < shape.output; ++col) {
          double y = down.linear(id, col, [&](size_t h) { return out.product[row * shape.hidden + h]; });
          out.projected[row * shape.output + col] = y;
          out.result[token * shape.output + col] += alpha * dispatch.weights[index] * y;
        }
      }
    }
    out.loss = dispatch.balance * penalty.balance + dispatch.z * penalty.z;
    for (size_t i = 0; i < out.result.size(); ++i) {
      out.loss += out.result[i] * incoming.values[i];
    }
    return out;
  }

  std::vector<float> differentiate(std::vector<double>& parameter) const {
    constexpr double step = 1e-6;
    std::vector<float> result;
    for (auto& value : parameter) {
      const auto old = value;
      value = old + step;
      double positive = predict().loss;
      value = old - step;
      double negative = predict().loss;
      result.push_back(float((positive - negative) / (2 * step)));
      value = old;
    }
    return result;
  }
};

inline std::vector<float> read(const Tensor& tensor) {
  t::Reader reader;
  REQUIRE(t::Reader::open(tensor, reader) == Status::ok);
  std::vector<float> result(tensor.elements());
  for (size_t y = 0; y < tensor.rows; ++y) {
    for (size_t x = 0; x < tensor.cols; ++x) {
      REQUIRE(reader.read(y, x, result.at(y * tensor.cols + x)) == Status::ok);
    }
  }
  return result;
}

inline void compare(const Tensor& actual, const std::vector<double>& expected) {
  auto values = read(actual);
  REQUIRE(values.size() == expected.size());
  for (size_t i = 0; i < values.size(); ++i) {
    NEAR(values[i], expected[i], 4e-6, 5e-6);
  }
}

inline void check_report(const e::Report& report, size_t launches) {
  if (!report.success()) {
    std::fprintf(stderr, "step %u failed: %s\n", unsigned(report.step), describe(report.status));
  }
  REQUIRE(report.success() && report.launches == launches);
}

} // namespace expert_test
