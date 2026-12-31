// SPDX-License-Identifier: Apache-2.0

#include "reference_transfer.hpp"

using namespace moe_test;

static void movements() {
  auto sample = example();
  m::Host runner{7};
  m::HostStorage storage;
  auto map = sample.solve(storage).tape.map;
  auto make = [](q::Shape shape) { return Pitched(shape); };
  for (Layout layout : {rows, columns}) {
    for (auto format : formats) {
      check_movement(runner, make, sample, map, 37, format, layout);
    }
  }
}

static void transpose() {
  auto sample = example();
  auto spec = sample.spec;
  m::Host runner{17};
  m::HostStorage storage;
  auto map = sample.solve(storage).tape.map;
  Pitched x({spec.tokens, 5, rows, {}});
  Pitched y({spec.tokens, 5, columns, {}});
  Pitched u({spec.rows(), 5, rows, {}});
  Pitched v({spec.rows(), 5, columns, {}});
  Pitched residual({spec.rows(), 5, columns, {}});
  auto a = x.fill(signal(spec.tokens * 5, 31));
  auto b = u.fill(signal(spec.rows() * 5, 12));
  for (auto kind : {m::Weighting::identity, m::Weighting::route}) {
    m::Scatter forward{map, {x.tensor(), v.output(), {}, -1.25f, 0, kind}};
    m::Combine backward{map, {u.tensor(), y.output(), {}, -1.25f, 0, kind}};
    Metrics metrics;
    REQUIRE(runner.run(forward, metrics) == Status::ok);
    REQUIRE(runner.run(backward, metrics) == Status::ok);
    auto left = v.packed().values();
    auto right = y.packed().values();
    auto dot = [](const auto& p, const auto& q) {
      double sum = 0;
      for (size_t i = 0; i < q.size(); ++i) {
        sum += double(p[i]) * q[i];
      }
      return sum;
    };
    NEAR(dot(left, b), dot(right, a), 1e-4, 1e-6);
    residual.fill(std::vector<float>(b.size(), 1));
    forward.data.residual = residual.tensor();
    REQUIRE(forward.check() == Status::invalid_argument);
    forward.data.beta = 2;
    REQUIRE(runner.run(forward, metrics) == Status::ok);
    auto owners = sample.reference().owners;
    for (size_t i = 0; i < left.size(); ++i) {
      left[i] += owners[i / 5] != m::none ? 2 : 0;
    }
    v.expect(left, 2e-6, 1e-6);
    forward.data.residual = v.tensor();
    REQUIRE(forward.check() == Status::overlap);
    backward.data.weighting = static_cast<m::Weighting>(7);
    REQUIRE(backward.check() == Status::unsupported);
  }
}

int main() {
  movements();
  transpose();
  return check::done("packed transfers, coefficient pullbacks and transposes");
}
