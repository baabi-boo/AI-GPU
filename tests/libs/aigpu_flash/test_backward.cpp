// SPDX-License-Identifier: Apache-2.0

#include "reference_host.hpp"

using namespace reference;

static void numerical(Geometry grid, BiasScope scope, Pairing style, bool auxiliary) {
  Data data(grid, scope, formats[2], formats[3], formats[4], formats[15]);
  data.angles(1, 4, 9, style);
  data.bounds[0] = {2, 5, 4, 1};
  data.bounds[1] = {1, 3, 2, 2};
  data.dropout = 1.25f;
  data.cap = auxiliary ? 1.35f : 0;
  for (size_t i = 0; i < data.kept.size(); ++i) {
    data.kept[i] = i % 5 != 1;
    data.eligible[i] = i % 7 != 6 && i / grid.keys != 2;
  }
  if (auxiliary) {
    data.dz = values(data.q_rows, 33);
    data.dh = values(data.q_rows, 49);
  }
  Attention operation = data.prepare();
  data.combined(operation.input.rules);
  Host runner{7};
  Pitched dq(matrix(data.q_rows, grid.width));
  Pitched dk(matrix(data.k_rows, grid.width));
  Pitched dv(matrix(data.k_rows, grid.values));
  Pitched db(matrix(data.bias_rows(), grid.keys));
  Pitched heads(matrix(grid.heads, 2, Layout::column_major)), shared(matrix(1, 2));
  Leaves leaves{dq.output(), dk.output(), dv.output(), db.output(), heads.output(), shared.output()};
  size_t cells;
  REQUIRE(leaves.count(cells) == Status::ok);
  Training train;
  REQUIRE(train.backward(runner, data.upstream.tensor(), leaves).status == Status::incomplete);
  auto scratch = data.split(3);
  REQUIRE(train.record(runner, operation.input, operation.output, data.tape(), &scratch).success());
  REQUIRE(train.ready() && train.generation() == data.generation);
  auto report = train.backward(runner, data.upstream.tensor(), leaves,
                               auxiliary ? data.partition.tensor() : Tensor{},
                               auxiliary ? data.entropy.tensor() : Tensor{});
  REQUIRE(report.success() && report.launches == 6 && report.metrics.elements == cells);
  constexpr double atol = 3e-6;
  constexpr double rtol = 4e-5;
  dq.expect(data.derivatives(data.q_data), atol, rtol);
  dk.expect(data.derivatives(data.k_data), atol, rtol);
  dv.expect(data.derivatives(data.v_data), atol, rtol);
  db.expect(data.derivatives(data.bias), atol, rtol);
  heads.expect(data.head_gradients(), atol, rtol);
  shared.expect(data.shared_gradients(), atol, rtol);

  auto saved = dv.data;
  Leaves values_only{};
  values_only.values = dv.output();
  Host serial{1};
  report = train.backward(serial, data.upstream.tensor(), values_only);
  REQUIRE(report.success() && report.launches == 2 && report.metrics.elements == data.v_data.size());
  REQUIRE(saved == dv.data && data.corrections[0].pass == 2);
  leaves.values = {};
  leaves.bias = {};
  leaves.shared = {};
  leaves.heads = {};
  report = train.backward(serial, data.upstream.tensor(), leaves);
  REQUIRE(report.success() && report.launches == 3);
  leaves.keys = leaves.queries;
  REQUIRE(train.backward(serial, data.upstream.tensor(), leaves).status == Status::overlap);
  leaves.queries = leaves.keys = {};
  REQUIRE(train.backward(serial, data.upstream.tensor(), leaves).status == Status::invalid_argument);
  train.reset();
  REQUIRE(!train.ready() && train.generation() == 0);
}

static void packed_gradients() {
  Geometry grid{1, 1, 3, 2, 1, 5, 34};
  Data data(grid);
  data.bias.clear();
  data.cap = 0;
  data.temperatures = {1, 1};
  data.slopes = {0, 0};
  auto operation = data.prepare(false);
  operation.input.rules.scoring = {{}, {}, {}, data.scale};
  Pitched dq(matrix(data.q_rows, grid.width, Layout::row_major, formats[15]));
  Pitched dk(matrix(data.k_rows, grid.width, Layout::row_major, formats[2]));
  Pitched dv(matrix(data.k_rows, grid.values, Layout::row_major, formats[11]));
  Pitched heads(matrix(grid.heads, 2)), shared(matrix(1, 2));
  Training train;
  Host runner{9};
  REQUIRE(train.record(runner, operation.input, operation.output, data.tape()).success());
  Leaves output{dq.output(), dk.output(), dv.output(), {}, heads.output(), shared.output()};
  REQUIRE(train.backward(runner, data.upstream.tensor(), output).success());
  heads.expect(std::vector<float>(4));
  shared.expect(data.shared_gradients(), 1e-5, 1e-5);
  auto check = [&](const Pitched& gradient, std::vector<float>& parameter) {
    Encoded packed(gradient.shape);
    packed.fill(data.derivatives(parameter));
    auto actual = gradient.packed();
    REQUIRE(actual.scales == packed.scales && actual.data == packed.data);
  };
  check(dq, data.q_data);
  check(dk, data.k_data);
  check(dv, data.v_data);
  output.bias = data.offsets.output();
  REQUIRE(train.backward(runner, data.upstream.tensor(), output).status == Status::invalid_argument);
}

static void metadata() {
  Data data({1, 2, 2, 1, 1, 3, 2});
  Attention operation = data.prepare();
  Training train;
  Host host{1};
  REQUIRE(train.record(host, operation.input, operation.output, data.tape()).success());
  Pitched dq(matrix(data.q_rows, 3));
  Pitched globals(matrix(1, 2));
  Leaves output{};
  output.queries = dq.output();
  output.shared = globals.output();
  auto good = data.state[0];
  data.state[0].weights.maximum += 1;
  auto report = train.backward(host, data.upstream.tensor(), output);
  REQUIRE(report.status == Status::wrong_order && report.step == Step::prepare);
  data.state[0] = good;
  data.state[0].generation = 0;
  REQUIRE(train.backward(host, data.upstream.tensor(), output).status == Status::incomplete);
  data.state[0] = good;
  data.state[0].weights.tail *= 0.5;
  REQUIRE(train.backward(host, data.upstream.tensor(), output).status == Status::wrong_order);
  data.state[0] = good;
  report = train.backward(host, data.upstream.tensor(), output);
  REQUIRE(report.success());
  Reverse source{operation.input, data.upstream.tensor(), operation.state, {}, {}, 4};
  Prepare prepare{source, location(data.corrections)};
  QueryGradient query{prepare, dq.output()};
  ParameterGradient params{{prepare, location(data.contributions)}, {}, globals.output()};
  Metrics metrics;
  REQUIRE(host.run(query, metrics) == Status::ok);
  data.corrections[0].pass = 3;
  REQUIRE(host.run(query, metrics) == Status::wrong_order);
  data.corrections[0].pass = 4;
  data.corrections[0].centered = INFINITY;
  REQUIRE(host.run(query, metrics) == Status::malformed);
  data.contributions[0].pass = 3;
  REQUIRE(host.run(params, metrics) == Status::wrong_order);
  data.contributions[0].pass = 4;
  data.contributions[0].scale = NAN;
  REQUIRE(host.run(params, metrics) == Status::malformed);
  TrainingStorage invalid = data.tape();
  invalid.corrections = invalid.state;
  report = train.record(host, operation.input, operation.output, invalid);
  REQUIRE(report.status == Status::overlap && !train.ready() && !report.launches);
}

static void peaked() {
  Data data({1, 1, 2, 1, 1, 1, 1});
  data.q_data = {0};
  data.v_data = {1, 0};
  data.bias = {0, -40};
  data.dy = {1e20f};
  data.slopes = {0};
  data.cap = 0;
  Attention operation = data.prepare(false);
  Training train;
  Host host{2};
  REQUIRE(train.record(host, operation.input, operation.output, data.tape()).success());
  Pitched db(matrix(1, 2));
  Leaves output{};
  output.bias = db.output();
  REQUIRE(train.backward(host, data.upstream.tensor(), output).success());
  float size = data.dy[0] * std::exp(-40.);
  db.expect({size, -size}, 0, 1e-6);
}

int main() {
  for (auto style : {Pairing::interleaved, Pairing::split_half}) {
    numerical({2, 2, 5, 4, 2, 5, 3}, BiasScope::entry, style, true);
    numerical({2, 2, 5, 2, 1, 5, 2, Order::head_major}, BiasScope::head, style, true);
    numerical({2, 2, 5, 2, 2, 5, 2}, BiasScope::shared, style, false);
  }
  packed_gradients();
  metadata();
  peaked();
  return check::done("attention derivatives");
}
