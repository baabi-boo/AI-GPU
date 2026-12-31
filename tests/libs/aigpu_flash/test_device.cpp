// SPDX-License-Identifier: Apache-2.0

#include "aigpu_flash/runner.hpp"
#include "reference.hpp"
#include "tensor_vx.hpp"

using namespace reference;

int main() {
  fixture::Device device;
  Engine engine;
  REQUIRE(Engine::create({device.device, device.queue, device.module}, 2, true, engine).success());
  Device runner(engine);
  Geometry grid{1, 1, 2, 2, 1, 2, 2};
  Model model(grid);
  model.bounds[0].query_origin = 1;
  model.angles(0, 2, 2, Pairing::interleaved);
  model.kept[0] = 0;
  model.dropout = 1.25f;
  model.dz = {0.25f, -0.125f};
  model.dh = {-0.375f, 0.25f};

  constexpr Layout rows = Layout::row_major;
  constexpr q::Shape scalar{2, 1, rows, {}};
  constexpr q::Shape line{1, 2, rows, {}};
  constexpr q::Shape plane{2, 2, rows, {}};
  DeviceTensor queries(device, {2, 2, rows, {q::Format::f16}});
  DeviceTensor keys(device, {2, 2, rows, {q::Format::bf16}});
  DeviceTensor vals(device, {2, 2, rows, {q::Format::e4m3fn}});
  DeviceTensor bias(device, plane), y(device, plane), inspect(device, scalar);
  DeviceTensor dy(device, plane), dz(device, scalar), dh(device, scalar);
  DeviceTensor dq(device, plane), dk(device, plane), dv(device, plane), db(device, plane);
  DeviceTensor heads(device, plane), shared(device, line);
  model.q_data = queries.fill(model.q_data);
  model.k_data = keys.fill(model.k_data);
  model.v_data = vals.fill(model.v_data);
  bias.fill(model.bias);
  dy.fill(model.dy);
  dz.fill(model.dz);
  dh.fill(model.dh);
  Result truth = model.compute();

  fixture::Buffer<Sequence> bounds(device, 1);
  bounds.write(model.bounds);
  fixture::Buffer<uint8_t> keep(device, 2);
  keep.write(bitmap(model.kept, 2));
  fixture::Buffer<float> slopes(device, 2), scales(device, 2);
  slopes.write(model.slopes);
  scales.write(model.temperatures);
  fixture::Buffer<Coefficients> angles(device, 2);
  Rotary rotary{angles.location(), 0, 2, 0, 2};
  Metrics stats;
  REQUIRE(runner.run(BuildRotary{rotary, {}}, stats) == Status::ok);
  auto tables = angles.read();
  for (size_t i = 0; i < tables.size(); ++i) {
    NEAR(tables[i].cosine, model.rotations[i].cosine, 1e-6, 0);
    NEAR(tables[i].sine, model.rotations[i].sine, 1e-6, 0);
  }
  Batch batch{grid, bounds.location()};
  Rotate rotate{batch, rotary, queries.tensor(), y.output()};
  REQUIRE(runner.run(rotate, stats) == Status::ok);
  REQUIRE(stats.elements == 4);
  std::vector<float> expected;
  for (size_t i = 0; i < 2; ++i) {
    auto row = model.vector(model.q_data, i, 1);
    expected.insert(expected.end(), row.begin(), row.end());
  }
  y.expect(expected, 1e-6, 1e-6);

  Scoring scoring{bias.tensor(), slopes.location(), scales.location(), model.scale, model.cap};
  Dropout dropout{{{}, keep.location(), 1}, model.dropout};
  Rules rules{batch, {Window::causal(), {}, {}}, dropout, scoring, rotary, 5};
  Dense dense{rules, queries.tensor(), keys.tensor(), vals.tensor()};
  Workspace storage;
  REQUIRE(!storage.matches(engine));
  REQUIRE(!Workspace::allocate(engine, grid, false, true, 0, storage).success());
  REQUIRE(Workspace::allocate(engine, grid, true, true, 2, storage).success());
  REQUIRE(storage.matches(engine) && storage.bytes() > 0 && storage.split());
  Attention direct{dense, y.output(), storage.tape().state};
  auto report = forward(runner, direct);
  REQUIRE(report.success() && report.launches == 1);
  y.expect(truth.output, 2e-6, 2e-6);

  Training train;
  report = train.record(runner, dense, y.output(), storage.tape(), storage.split());
  REQUIRE(report.success() && report.launches == 2);
  REQUIRE(train.ready() && train.generation() == 5);
  y.expect(truth.output, 2e-6, 2e-6);
  Inspect entropy{rules, storage.tape().state, inspect.output(), Statistic::entropy};
  REQUIRE(runner.run(entropy, stats) == Status::ok);
  inspect.expect(truth.entropy, 2e-6, 2e-6);
  Leaves results{dq.output(), dk.output(), dv.output(), db.output(), heads.output(), shared.output()};
  report = train.backward(runner, dy.tensor(), results, dz.tensor(), dh.tensor());
  if (!report.success()) {
    std::fprintf(stderr, "backward step %u failed: %s\n",
                 unsigned(report.step), describe(report.status));
  }
  REQUIRE(report.success() && report.launches == 6);
  REQUIRE(runner.last().success() && engine.resolved() == 12);
  dq.expect(model.derivatives(model.q_data), 2e-5, 2e-4);
  dk.expect(model.derivatives(model.k_data), 2e-5, 2e-4);
  dv.expect(model.derivatives(model.v_data), 2e-5, 2e-4);
  db.expect(model.derivatives(model.bias), 2e-5, 2e-4);
  heads.expect(model.head_gradients(), 2e-5, 2e-4);
  shared.expect(model.shared_gradients(), 2e-5, 2e-4);

  bounds.write({{2, 2}});
  report = forward(runner, direct);
  REQUIRE(!report.success() && report.step == Step::attention);
  REQUIRE(report.status == Status::invalid_shape);
  return check::done("RV64 dense attention");
}
