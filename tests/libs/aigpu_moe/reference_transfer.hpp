// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reference.hpp"
#include "aigpu_moe/transfer.hpp"

namespace moe_test {

template <typename Runner, typename Factory>
void check_movement(Runner& runner, Factory make, const Problem& sample, m::Map map,
                    size_t width, q::Specification encoding, Layout layout) {
  auto spec = sample.spec;
  auto reference = sample.reference();
  auto packed = q::Shape{spec.rows(), width, layout, encoding};
  auto external = q::Shape{spec.tokens, width, layout, {}};
  auto dy = make(external);
  auto x = make(external);
  auto ex = make(packed);
  auto ey = make(packed);
  auto dex = make(packed);
  auto y = make(external);
  auto residual = make(external);
  auto dweights = make(q::Shape{spec.tokens, spec.top, columns, {}});
  auto collection = x.fill(signal(spec.tokens * width, 5));
  auto upstream = dy.fill(signal(spec.tokens * width, 6));
  auto experts = ey.fill(signal(spec.rows() * width, 8));
  auto skip = residual.fill(signal(spec.tokens * width, 9));

  m::Scatter send{map, {x.tensor(), ex.output(), {}}};
  m::Combine receive{map, {ey.tensor(), y.output(), residual.tensor(), .5f, -.25f, m::Weighting::route}};
  m::Scatter reverse{map, {dy.tensor(), dex.output(), {}, .5f, 0, m::Weighting::route}};
  m::WeightGradient weight{map, ey.tensor(), dy.tensor(), dweights.output(), .5f};
  Metrics metrics;
  REQUIRE(runner.run(send, metrics) == Status::ok);
  REQUIRE(metrics.elements == spec.rows() * width);
  REQUIRE(runner.run(receive, metrics) == Status::ok);
  REQUIRE(metrics.elements == spec.tokens * width);
  REQUIRE(runner.run(reverse, metrics) == Status::ok);
  REQUIRE(runner.run(weight, metrics) == Status::ok);

  std::vector<float> scattered(spec.rows() * width);
  std::vector<float> backward(spec.rows() * width);
  std::vector<float> grad(spec.assignments());
  std::vector<float> combined;
  for (size_t token = 0; token < spec.tokens; ++token) {
    for (size_t i = 0; i < width; ++i) {
      size_t cell = token * width + i;
      double value = -.25 * skip[cell];
      for (size_t k = 0; k < spec.top; ++k) {
        size_t slot = token * spec.top + k;
        size_t row = reference.positions[slot];
        if (row == m::none) {
          continue;
        }
        size_t offset = row * width + i;
        double factor = .5 * float(reference.weights[slot]);
        value += experts[offset] * factor;
        scattered[offset] = collection[cell];
        backward[offset] = upstream[cell] * factor;
      }
      combined.push_back(value);
    }
  }
  for (size_t slot = 0; slot < spec.assignments(); ++slot) {
    size_t row = reference.positions[slot];
    if (row == m::none) {
      continue;
    }
    double sum = 0;
    for (size_t i = 0; i < width; ++i) {
      sum += double(upstream[(slot / spec.top) * width + i]) * experts[row * width + i];
    }
    grad[slot] = .5 * sum;
  }
  dweights.expect(grad, 1e-6, 1e-6);
  y.expect(combined, 2e-6, 1e-6);
  Encoded encoded(packed);
  encoded.fill(scattered);
  ex.expect(encoded.values());
  encoded.fill(backward);
  dex.expect(encoded.values(), 1e-6, 1e-6);
}

} // namespace moe_test
