// SPDX-License-Identifier: Apache-2.0
#include "reference.hpp"

namespace {

using namespace expert_test;

void run(Model& model, size_t workers) {
  m::HostStorage routing;
  auto map = model.route.solve(routing).tape.map;
  auto expected = model.predict();
  m::Host runner{workers};
  std::vector<float> results;
  for (auto mode : {e::Mode::training, e::Mode::packed, e::Mode::fused}) {
    e::HostMemory storage;
    REQUIRE(storage.allocate(model.plan(mode)) == Status::ok);
    Pitched out({map.spec.tokens, model.shape.output, columns, {}});
    auto job = model.setup(map, storage.views(), out.output());
    REQUIRE(job.fused() == (mode == e::Mode::fused));
    REQUIRE(job.storage.recorded() == (mode == e::Mode::training));
    auto result = job.run(runner);
    check_report(result, job.fused() ? 2 : 3);
    size_t cells = job.expand().elements() + job.project().elements();
    if (!job.fused()) {
      cells += job.combine().elements();
    }
    REQUIRE(result.metrics.elements == cells);
    auto saved = job.storage;
    compare(saved.hidden.product, expected.product);
    if (saved.recorded()) {
      compare(saved.hidden.gate, expected.gate);
      compare(saved.hidden.up, expected.up);
    }
    if (!job.fused()) {
      compare(saved.packed, expected.projected);
    }
    out.expect(as_float(expected.result), 5e-6, 8e-6);
    auto observed = out.packed().values();
    if (!results.empty()) {
      REQUIRE(observed == results);
    }
    results = std::move(observed);
  }
}

void formats_and_activation() {
  for (auto type : formats) {
    Model model(example(), {13, 35, 11}, true, e::Source::tokens, type);
    run(model, 7);
    Model packed(example(), {5, 6, 3}, false, e::Source::packed, type);
    packed.beta = 0;
    packed.activation.clip = .5f;
    run(packed, 31);
  }
  for (auto kind : {Activation::gelu, Activation::gelu_tanh, Activation::relu, Activation::identity}) {
    Model model(Problem({5, 7, 2}), {4, 5, 6}, true);
    model.activation.function.kind = kind;
    run(model, 3);
  }
  Model empty(example(), {2, 3, 4}, false);
  empty.route.enabled.assign(empty.route.spec.tokens, 0);
  run(empty, 11);
}

void rounded_intermediates() {
  // ReLU and dyadic inputs keep this case exact before each conversion.
  Model model(Problem({4, 3, 2}), {3, 33, 2}, true);
  model.activation.function.kind = Activation::relu;
  auto expected = model.predict();
  m::HostStorage routing;
  auto map = model.route.solve(routing).tape.map;
  e::HostMemory storage;
  REQUIRE(storage.allocate(model.plan(e::Mode::training,
      {formats[16], formats[11], formats[3]})) == Status::ok);
  const auto spec = map.spec;
  Pitched out({spec.tokens, 2, columns, formats[2]});
  auto job = model.setup(map, storage.views(), out.output());
  m::Host runner{9};
  check_report(job.run(runner), 3);
  Encoded product(job.storage.hidden.product.shape());
  product.fill(as_float(expected.product));
  auto hidden = product.values();
  REQUIRE(read(job.storage.hidden.product) == hidden);
  Encoded packed(job.storage.packed.shape());
  auto route = model.route.reference();
  std::vector<float> y(spec.rows() * 2);
  for (size_t row = 0; row < spec.rows(); ++row) {
    auto slot = route.owners[row];
    if (slot == m::none) {
      continue;
    }
    for (size_t outcol = 0; outcol < 2; ++outcol) {
      size_t expert = route.choices[slot];
      float acc = model.down.bias.at(expert, outcol);
      for (size_t i = 0; i < 33; ++i) {
        float weight = model.down.matrix.at(expert * 2 + outcol, i);
        acc = std::fma(weight, hidden[row * 33 + i], acc);
      }
      y[row * 2 + outcol] = acc;
    }
  }
  packed.fill(y);
  y = packed.values();
  REQUIRE(read(job.storage.packed) == y);
  auto values = as_float(model.skip.values);
  for (size_t i = 0; i < values.size(); ++i) {
    double sum = 0;
    for (size_t k = 0; k < spec.top; ++k) {
      size_t slot = i / 2 * spec.top + k;
      sum += double(float(route.weights[slot])) * y.at(2 * route.positions[slot] + i % 2);
    }
    values[i] = float(model.alpha * sum + model.beta * values[i]);
  }
  Encoded final(out.shape);
  final.fill(values);
  out.expect(final.values());
}

void boundaries() {
  e::Nonlinearity clip{{Activation::identity}, 1};
  e::GatedValue point;
  REQUIRE(clip.evaluate<true>(-1, .5f, point) == Status::ok);
  REQUIRE(point.product == -.5f && point.gate_slope == 0 && point.up_slope == -1);
  REQUIRE(clip.evaluate<true>(.5f, 1.5f, point) == Status::ok);
  REQUIRE(point.product == .5f && point.up_slope == 0 && point.gate_slope == 1);
  REQUIRE(clip.evaluate<true>(NAN, .5f, point) == Status::nonfinite);
  clip.clip = -1;
  REQUIRE(clip.check() == Status::invalid_argument);
  clip.clip = INFINITY;
  REQUIRE(clip.check() == Status::nonfinite);
  clip.clip = 0;
  REQUIRE(clip.evaluate<false>(1e30f, 1e30f, point) == Status::overflow);
}

} // namespace

int main() {
  formats_and_activation();
  rounded_intermediates();
  boundaries();
  return check::done("gated experts forward");
}
