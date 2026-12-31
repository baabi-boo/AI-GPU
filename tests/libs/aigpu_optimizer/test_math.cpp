// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/optim/launch.hpp"
#include "aigpu_dnn/optim/plan.hpp"
#include "aigpu_dnn/optim/update.hpp"
#include "tensor_fixture.hpp"

#include <cmath>
#include <limits>

namespace {

using namespace tensor_fixture;
namespace opt = aigpu::dnn::optim;
namespace api = opt::native;

opt::Group sgd(size_t end) {
  opt::Group group{};
  group.end = end;
  group.algorithm = AIGPU_OPT_SGD;
  group.learning_rate = .125;
  group.step = 1;
  return group;
}

opt::Group adam(size_t end) {
  auto group = sgd(end);
  group.algorithm = AIGPU_OPT_ADAMW;
  group.flags = AIGPU_OPT_AMSGRAD;
  group.beta1 = .9;
  group.beta2 = .999;
  group.epsilon = 1e-8;
  return group;
}

void coefficients() {
  const uint64_t steps[] = {1, 2, 3, 31, 129, 1023, 10000, UINT32_MAX, UINT64_MAX};
  for (double beta : {0., .1, .5, .8, .9, .999, .999999, std::nextafter(1., 0.)}) {
    for (uint64_t step : steps) {
      long double expected = beta ? -std::expm1(step * std::log((long double)beta)) : 1;
      NEAR(opt::bias_correction(beta, step), expected, 0, 5e-15);
    }
  }
  opt::Step step;
  opt::Point result;
  REQUIRE(step.evaluate({}, 0, result) == Status::wrong_order);
  auto group = adam(1);
  group.step = 17;
  group.beta1 = group.beta2 = std::nextafter(1., 0.);
  REQUIRE(step.prepare(group) == Status::ok);
  REQUIRE(step.evaluate({0, 0, 0, 0}, 10, result) == Status::ok);
  NEAR(result.parameter, -.125 / std::sqrt(17.), 1e-8, 1e-6);
  REQUIRE(result.second > 0 && result.second == result.third && result.first > 0);
  REQUIRE(step.evaluate({1, 0, -1, 0}, 1, result) == Status::malformed);
  REQUIRE(step.evaluate({1, 0, 0, -1}, 1, result) == Status::malformed);
  REQUIRE(step.evaluate({1, 0, 0, 0}, NAN, result) == Status::nonfinite);
  auto old = result;
  REQUIRE(step.evaluate({}, 0x1p127, result) == Status::overflow);
  REQUIRE(result.parameter == old.parameter && result.first == old.first);
  group = sgd(1);
  group.beta1 = .5;
  group.dampening = .25;
  REQUIRE(step.prepare(group) == Status::ok);
  REQUIRE(step.evaluate({1, 12}, 2, result) == Status::ok);
  REQUIRE(result.first == 2 && result.parameter == .75);
  group.step = 2;
  REQUIRE(step.prepare(group) == Status::ok);
  REQUIRE(step.evaluate(result, 4, result) == Status::ok);
  REQUIRE(result.first == 4 && result.parameter == .25);

  // The incoming second moment and squared mean are exactly equal.
  // A tiny change has nonzero centered variance below one ULP of either.
  group = sgd(1);
  group.algorithm = AIGPU_OPT_RMSPROP;
  group.flags = AIGPU_OPT_CENTERED;
  group.epsilon = 1e-12;
  group.beta2 = .5;
  REQUIRE(step.prepare(group) == Status::ok);
  REQUIRE(step.evaluate({0, 0, 1, 1}, 1. + 0x1p-32, result) == Status::ok);
  NEAR(result.parameter, -.125 * (1. + 0x1p-32) / (1e-12 + 0x1p-33), 0, 1e-7);
}

void plans() {
  opt::Configuration shape{3, 183, 3, AIGPU_OPT_L1, 0, 0, 4, 1, 1e-6f, 0};
  opt::Group held{};
  held.end = 257;
  opt::Group groups[]{sgd(23), held, adam(549)};
  auto table = view(groups).read_only();
  opt::Rules rules;
  REQUIRE(opt::Rules::bind(shape, table, rules) == Status::ok);
  REQUIRE(rules.verify() == Status::ok && rules.active == 315 && rules.channels == 7);
  opt::Cursor cursor;
  REQUIRE(cursor.locate(1) == Status::invalid_argument);
  REQUIRE(cursor.open(rules) == Status::ok);
  for (size_t i = 0; i < rules.cells(); ++i) {
    size_t index = (i * 17) % rules.cells();
    REQUIRE(cursor.locate(index) == Status::ok);
    REQUIRE(cursor.selected().end == (index < 23 ? 23 : index < 257 ? 257 : 549));
  }
  REQUIRE(cursor.locate(549) == Status::invalid_argument);
  opt::Rules reduced = rules;
  reduced.channels = 3;
  REQUIRE(reduced.verify() == Status::wrong_order);
  REQUIRE(cursor.open(reduced) == Status::ok);
  REQUIRE(cursor.locate(501) == Status::wrong_order);
  api::Plan plan;
  api::Workspace bound;
  REQUIRE(plan.bind({}, 1, bound) == Status::wrong_order);
  REQUIRE(plan.check(table, {}) == Status::wrong_order);
  REQUIRE(api::Plan::build(shape, table, plan) == Status::ok);
  auto sizes = plan.sizes();
  REQUIRE(sizes.states == 7 && sizes.elements == 549);
  REQUIRE(sizes.group_bytes == 240 && sizes.reduction_bytes == 160 + 3*88);
  REQUIRE(sizes.gradient_bytes == 549 * 4);
  REQUIRE(sizes.device_bytes == sizes.arena_bytes + plan.workspace_bytes());
  REQUIRE(plan.bind({32, plan.workspace_bytes()}, 0, bound) == Status::invalid_argument);
  REQUIRE(plan.bind({33, plan.workspace_bytes()}, 1, bound) == Status::misaligned);
  REQUIRE(plan.bind({32, plan.workspace_bytes() - 1}, 1, bound) == Status::insufficient_storage);
  REQUIRE(plan.bind({32, plan.workspace_bytes()}, 9, bound) == Status::ok);
  REQUIRE(bound.rules.generation == 9 && bound.rules.table.address == 32);
  REQUIRE(bound.gradient.address + sizes.gradient_bytes == 32 + plan.workspace_bytes());
  REQUIRE(bound.gradient.address == bound.decision.address + sizeof(opt::Decision));
  REQUIRE(bound.decision.address == bound.partials.address + 3*sizeof(opt::Partial));
  api::Engine empty;
  auto error = api::run(empty, sizes.device_bytes - 1, shape, table, {});
  REQUIRE(error.status == Status::insufficient_storage && error.stage == aigpu::blas::device::Stage::allocate);
  groups[2].flags = 0;
  REQUIRE(plan.check(table, {}) == Status::wrong_order);
  groups[2].end = 548;
  REQUIRE(api::Plan::build(shape, table, plan) == Status::invalid_shape);
  REQUIRE(plan.sizes().states == 7);
  shape.rows = shape.cols = UINT32_MAX;
  REQUIRE(api::Plan::build(shape, table, plan) == Status::overflow);
}

void measurements() {
  constexpr size_t cells = 777;
  opt::Configuration shape{3, 259, 3, AIGPU_OPT_L2, AIGPU_OPT_ALLOW_SKIP, 0, 2, 5, 0, 4};
  opt::Group held{};
  held.end = 258;
  opt::Group groups[]{sgd(251), held, sgd(cells)};
  opt::Rules rules;
  REQUIRE(opt::Rules::bind(shape, view(groups).read_only(), rules) == Status::ok);
  std::vector<float> values(cells, 0);
  values[0] = 6;
  values[254] = INFINITY;
  values[256] = NAN;
  values[520] = -300;
  std::vector<opt::Partial> partials(opt::tiles(rules));
  std::vector<opt::Decision> results(1);
  opt::Scan scan{rules, {location(values), {}}, location(partials)};
  opt::Reduce reduce{rules, location(partials), location(results)};
  t::Metrics metrics;
  REQUIRE(t::run_host(scan, 9, metrics) == Status::ok && metrics.elements == cells);
  REQUIRE(t::run_host(reduce, 4, metrics) == Status::ok && metrics.elements == 4);
  auto& result = results[0];
  REQUIRE(result.check(rules) == Status::ok);
  REQUIRE(result.summary.active == 770 && result.summary.nonfinite == 0);
  REQUIRE(result.summary.clamped == 1 && result.summary.maximum == 4);
  REQUIRE(result.summary.l1 == 7 && result.summary.l2 == 5);
  REQUIRE(result.summary.norm == 5 && result.summary.coefficient == 1);
  auto changed = rules;
  changed.shape.max_value = 3;
  REQUIRE(result.check(changed) == Status::wrong_order);
  changed = rules;
  ++changed.generation;
  REQUIRE(result.check(changed) == Status::wrong_order);
  result.summary.coefficient = .5;
  REQUIRE(result.check(rules) == Status::malformed);
  result.summary.coefficient = 1;
  partials[3].generation = 7;
  REQUIRE(t::run_host(reduce, 1, metrics) == Status::wrong_order);
  partials[3].generation = rules.generation;
  partials[2].l1.high = INFINITY;
  REQUIRE(t::run_host(reduce, 1, metrics) == Status::malformed);
  values[271] = NAN;
  values[710] = -INFINITY;
  REQUIRE(t::run_host(scan, 2, metrics) == Status::ok);
  REQUIRE(t::run_host(reduce, 1, metrics) == Status::ok);
  REQUIRE(result.summary.skipped && !result.summary.coefficient);
  REQUIRE(result.summary.nonfinite == 2 && result.summary.first_nonfinite == 271);
  REQUIRE(result.summary.l1 == 7 && result.summary.l2 == 5);
  reduce.rules.shape.flags = 0;
  REQUIRE(t::run_host(reduce, 1, metrics) == Status::nonfinite);
  reduce.rules = rules;
  reduce.decision = reduce.partials;
  REQUIRE(reduce.check() == Status::overlap);
  scan.partials = scan.gradient.raw;
  REQUIRE(scan.check() == Status::overlap);
  scan.partials = location(partials);
  --scan.partials.bytes;
  REQUIRE(scan.check() == Status::insufficient_storage);
}

void formats_and_pitch(q::Specification format, Layout output_layout) {
  constexpr size_t m = 9;
  constexpr size_t n = 35;
  constexpr size_t cells = m * n;
  opt::Group held{};
  held.end = 113;
  opt::Group groups[]{sgd(31), held, sgd(cells)};
  groups[0].beta1 = .5;
  groups[2].learning_rate = .25;
  groups[2].flags = AIGPU_OPT_MAXIMIZE;
  opt::Configuration shape{m, n, 3, AIGPU_OPT_INFINITY, 0, 0, 2, 2, 0, 0};
  opt::Rules rules;
  REQUIRE(opt::Rules::bind(shape, view(groups).read_only(), rules) == Status::ok);
  Pitched parameter({m, n, Layout::row_major, {q::Format::bf16}});
  Pitched state({m, n, Layout::column_major, {}});
  Pitched gradients({m, n, Layout::column_major, format});
  Pitched next({m, n, output_layout, {}});
  Pitched momentum({m, n, output_layout, {}});
  Pitched model({m, n, output_layout, format});
  auto x = parameter.fill(signal(cells));
  auto v = state.fill(signal(cells, 2));
  auto g = gradients.fill(signal(cells, 3));
  std::vector<opt::Partial> partials(opt::tiles(rules));
  std::vector<opt::Decision> decisions(1);
  opt::Scan scan{rules, {{}, gradients.tensor()}, location(partials)};
  opt::Reduce reduce{rules, location(partials), location(decisions)};
  opt::Update update;
  update.rules = rules;
  update.decision = location(decisions);
  update.gradient = scan.gradient;
  update.current.fields[0] = parameter.tensor();
  update.current.fields[1] = state.tensor();
  update.next.fields[0] = next.output();
  update.next.fields[1] = momentum.output();
  update.model = model.output();
  t::Metrics metrics;
  REQUIRE(t::run_host(scan, 5, metrics) == Status::ok);
  REQUIRE(t::run_host(reduce, 5, metrics) == Status::ok);
  REQUIRE(t::run_host(update, 5, metrics) == Status::ok);
  REQUIRE(metrics.elements == 3*cells);
  double peak = 0;
  for (size_t i = 0; i < cells; ++i) {
    if (i < 31 || i >= 113) {
      peak = std::max(peak, std::abs(g[i] * .5));
    }
  }
  REQUIRE(decisions[0].summary.norm == peak);
  double coefficient = peak > 2 ? 2 / peak : 1;
  for (size_t i = 0; i < cells; ++i) {
    double gradient = g[i] * .5 * coefficient;
    if (i < 31) {
      v[i] = gradient;
      x[i] -= .125 * gradient;
    }
    if (i >= 113) {
      x[i] += .25 * gradient;
    }
  }
  next.expect(x);
  momentum.expect(v);
  Encoded expected(model.shape);
  expected.fill(x);
  auto actual = model.packed();
  REQUIRE(actual.data == expected.data && actual.scales == expected.scales);
  ++update.rules.generation;
  REQUIRE(t::run_host(update, 1, metrics) == Status::wrong_order);
  update.rules = rules;
  update.model = next.output();
  REQUIRE(update.check() == Status::overlap);
  update.model = {};
  update.next.fields[1] = {};
  REQUIRE(update.check() == Status::invalid_shape);
  update.next.fields[1] = momentum.output();
  update.gradient.raw = location(x);
  REQUIRE(update.check() == Status::invalid_argument);
}

} // namespace

int main() {
  coefficients();
  plans();
  measurements();
  for (auto format : formats) {
    for (auto order : {Layout::row_major, Layout::column_major}) {
      formats_and_pitch(format, order);
    }
  }
  return check::done("optimizer plans, reductions, quantized gradients and mixed-precision model updates");
}
