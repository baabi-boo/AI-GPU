// SPDX-License-Identifier: Apache-2.0
#include "reference.hpp"

namespace {

using namespace expert_test;

struct Weight {
  Pitched matrix;
  Pitched bias;
  bool enabled;

  explicit Weight(const Coefficients& item)
      : matrix(item.matrix.table.shape)
      , bias(item.bias.table.shape)
      , enabled(item.enabled) {}

  e::Parameter output() {
    return {matrix.output(), enabled ? bias.output() : Tensor{}};
  }

  void check(Model& model, Coefficients& item) const {
    matrix.expect(model.differentiate(item.matrix.values), 3e-6, 2e-5);
    if (enabled) {
      bias.expect(model.differentiate(item.bias.values), 3e-6, 2e-5);
    }
  }
};

void finite_difference(Model& model) {
  m::HostStorage routes;
  auto tape = model.route.solve(routes).tape;
  const auto spec = tape.map.spec;
  e::HostMemory workspace;
  REQUIRE(workspace.allocate(model.plan(e::Mode::training)) == Status::ok);
  auto memory = workspace.views();
  m::Host runner{7};
  Pitched result({spec.tokens, model.shape.output, rows, {}});
  auto job = model.setup(tape.map, memory, result.output());
  check_report(job.run(runner), 3);
  Pitched dinput(model.x.table.shape);
  Pitched dskip(model.skip.table.shape);
  Pitched dlogits({spec.tokens, spec.experts, rows, {}});
  Weight dgate(model.gate);
  Weight dup(model.up);
  Weight ddown(model.down);
  e::Parameters parameters{dgate.output(), dup.output(), ddown.output()};
  bool residual = model.beta && !model.tied;
  e::Gradients leaves{dinput.output(), residual ? dskip.output() : Tensor{}, dlogits.output(),
                      parameters, model.tied};
  e::Backward gradient{job, memory.reverse, model.incoming.tensor(), leaves,
                       {tape, model.penalty, {}}};
  check_report(gradient.run(runner), residual ? 9 : 8);
  dinput.expect(model.differentiate(model.x.values), 3e-6, 2e-5);
  dlogits.expect(model.differentiate(model.logits), 3e-6, 2e-5);
  if (residual) {
    dskip.expect(model.differentiate(model.skip.values), 3e-6, 2e-5);
  }
  dgate.check(model, model.gate);
  dup.check(model, model.up);
  ddown.check(model, model.down);
  auto expected = model.predict();
  result.expect(as_float(expected.result), 4e-6, 5e-6);

  // Requesting a single branch must not cause hidden work on another
  // branch. The reverse workspace and forward record remain reusable.
  gradient.output = {};
  gradient.output.logits = leaves.logits;
  check_report(gradient.run(runner), 2);
  gradient.output = {};
  gradient.router = {};
  gradient.output.parameters.gate = leaves.parameters.gate;
  check_report(gradient.run(runner), 3);
  gradient.output = {};
  gradient.output.parameters.down = leaves.parameters.down;
  check_report(gradient.run(runner), 2);
  if (residual) {
    gradient.output = {};
    gradient.output.residual = leaves.residual;
    check_report(gradient.run(runner), 1);
  }

  gradient.output = leaves;
  gradient.router = {tape, model.penalty, {}};
  auto stale = gradient;
  ++stale.router.tape.map.spec.epoch;
  REQUIRE(stale.check() == Status::wrong_order);
  auto invalid = gradient;
  invalid.output.tied = !model.tied;
  if (model.tied) {
    invalid.output.tied = true;
    invalid.output.residual = dskip.output();
  }
  REQUIRE(invalid.check() == Status::invalid_argument);
  invalid = gradient;
  invalid.output = {};
  REQUIRE(invalid.check() == Status::invalid_argument);
  invalid = gradient;
  invalid.forward.storage.hidden.up = {};
  REQUIRE(invalid.check() == Status::invalid_argument);
  invalid = gradient;
  invalid.output.parameters.gate = leaves.parameters.up;
  REQUIRE(invalid.check() == Status::overlap);
  invalid = gradient;
  invalid.storage.gate = memory.reverse.up;
  REQUIRE(invalid.check() == Status::overlap);
  invalid = gradient;
  invalid.storage.up = memory.forward.hidden.up;
  REQUIRE(invalid.check() == Status::overlap);
  invalid = gradient;
  invalid.output.input = model.x.table.output();
  auto report = invalid.run(runner);
  REQUIRE(report.status == Status::overlap && !report.launches);
  invalid = gradient;
  invalid.storage.down.format = q::Format::f16;
  REQUIRE(invalid.check() != Status::ok);
  invalid = gradient;
  invalid.output.parameters.gate.matrix = {};
  REQUIRE(invalid.check() == (model.gate.enabled ? Status::invalid_shape : Status::ok));
  if (!model.gate.enabled) {
    invalid = gradient;
    invalid.output.parameters.gate.bias = dgate.bias.output();
    REQUIRE(invalid.check() == Status::invalid_argument);
  }
}

void derivatives() {
  auto basic = Problem({4, 4, 2, 1, 1, 1, 4});
  basic.enabled = {1, 1, 0, 1};
  for (auto normalize : {Normalize::off, Normalize::selected, Normalize::accepted}) {
    basic.spec.normalize = normalize;
    Model first(basic, {4, 3, 2}, true);
    first.activation.clip = .294f;
    finite_difference(first);
    Model second(basic, {2, 4, 3}, false, e::Source::packed);
    second.beta = 0;
    second.activation.function.kind = Activation::gelu;
    finite_difference(second);
  }
  Model grouped(example(), {3, 4, 3}, true);
  grouped.tied = true;
  grouped.activation.function.kind = Activation::gelu_tanh;
  finite_difference(grouped);
  basic.enabled.assign(basic.spec.tokens, 0);
  Model disabled(basic, {3, 2, 3}, false);
  finite_difference(disabled);
}

} // namespace

int main() {
  derivatives();
  return check::done("gated experts derivatives");
}
