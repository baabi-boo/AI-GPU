// SPDX-License-Identifier: Apache-2.0

#include "aigpu_flash/latent/device_memory.hpp"
#include "aigpu_flash/paged/metadata.hpp"
#include "reference_fold.hpp"
#include "tensor_vx.hpp"

using namespace latent_test;

int main() {
  fixture::Device device;
  Engine engine;
  REQUIRE(Engine::create({device.device, device.queue, device.module}, 2, true, engine).success());
  Device runner(engine);

  Example example({{1, 1, 3, 2, 1, 4, 2}, 2, 2});
  auto& reference = example.reference;
  reference.bounds = {{1, 3, 2, 0}};
  example.pages(2, 2, {1}, {{1, 1}});
  example.configure_mask();
  reference.angles(2, 2, 3, Pairing::split_half);
  reference.bias.clear();
  reference.temperatures.assign(2, 1);
  reference.slopes.assign(2, 0);
  auto spec = example.spec;
  p::Table table = example.table();
  Batch batch{spec.storage(), location(reference.bounds)};
  p::Metadata metadata;
  REQUIRE(p::Metadata::upload(engine, batch, &table, metadata).success());
  l::ReversePlan reverse;
  REQUIRE(l::ReversePlan::build(batch, table, SIZE_MAX, reverse) == Status::ok);
  l::DeviceReverse device_reverse;
  REQUIRE(!device_reverse.matches(engine));
  REQUIRE(l::DeviceReverse::upload(engine, reverse, device_reverse).success());
  REQUIRE(device_reverse.matches(engine) && device_reverse.bytes() == reverse.size().total);

  DeviceTensor q_tensor(device, {2, 4, rows, {q::Format::f16}});
  DeviceTensor latent(device, {4, 2, rows, {q::Format::e4m3fn, q::Scaling::mx}});
  DeviceTensor positions(device, {4, 2, rows, {q::Format::bf16}});
  DeviceTensor weight(device, {4, 2, Layout::column_major, {q::Format::f16}});
  reference.q_data = q_tensor.fill(reference.q_data);
  example.latent = latent.fill(example.latent);
  example.positions = positions.fill(example.positions);
  example.weights = weight.fill(example.weights);
  auto oracle = example.compute();
  fixture::Buffer<Coefficients> angles(device, 3);
  angles.write(reference.rotations);
  fixture::Buffer<uint8_t> decisions(device, 2);
  decisions.write(bitmap(reference.kept, 3));
  Rotary rotary{angles.location(), 0, 3, 2, 2, Pairing::split_half};
  Dropout dropout{{{}, decisions.location(), 1}, reference.dropout};
  Scoring scoring;
  scoring.scale = reference.scale;
  scoring.cap = reference.cap;
  Rules rules{{spec.grid, metadata.batch().limits}, {Window::causal(), {}, {}},
              dropout, scoring, rotary, 8};
  l::Input input{rules, q_tensor.tensor(), weight.tensor(),
                 {latent.tensor(), positions.tensor(), metadata.table()}};
  DeviceTensor y(device, {2, 2, rows, {}});
  l::Plan plan;
  l::DeviceMemory memory;
  REQUIRE(!l::DeviceMemory::allocate(engine, plan, memory).success());
  REQUIRE(l::Plan::choose(spec, {8, 1, SIZE_MAX}, l::Mode::expanded, {}, plan) == Status::ok);
  REQUIRE(l::DeviceMemory::allocate(engine, plan, memory).success());
  REQUIRE(memory.matches(engine) && memory.bytes() == plan.bytes());
  REQUIRE(memory.views().expanded(input, y.output()).run(runner).success());
  y.expect(oracle.output, 3e-6, 1e-5);
  REQUIRE(l::Plan::choose(spec, {8, 2, SIZE_MAX, Policy::split, true},
                          l::Mode::absorbed, {}, plan) == Status::ok);
  REQUIRE(l::DeviceMemory::allocate(engine, plan, memory).success());
  REQUIRE(memory.bytes() == plan.bytes() && memory.split());
  auto views = memory.views();
  auto operation = views.absorbed(input, y.output());
  REQUIRE(operation.run(runner).success());
  y.expect(oracle.output, 3e-6, 1e-5);
  REQUIRE(operation.run(runner, memory.split()).success());
  y.expect(oracle.output, 3e-6, 1e-5);

  l::Training training;
  REQUIRE(training.record(runner, input, y.output(), views.tape, memory.split()).success());
  y.expect(oracle.output, 3e-6, 1e-5);
  DeviceTensor dy(device, {2, 2, rows, {}}), dz(device, {2, 1, rows, {}}), dh(device, {2, 1, rows, {}});
  DeviceTensor dq(device, {2, 4, rows, {}}), dw(device, {4, 2, rows, {}});
  DeviceTensor dl(device, {4, 2, rows, {}}), dp(device, {4, 2, rows, {}});
  dy.fill(reference.dy);
  dz.fill(reference.dz);
  dh.fill(reference.dh);
  l::Gradients gradients;
  gradients.queries = dq.output();
  gradients.projection = dw.output();
  gradients.cache = {dl.output(), dp.output()};
  l::Upstream upstream{dy.tensor(), dz.tensor(), dh.tensor()};
  auto result = training.backward(runner, upstream, gradients, views.scratch, device_reverse.index());
  if (!result.success()) {
    std::fprintf(stderr, "backward phase %u, inner %u failed: %s\n",
                 unsigned(result.phase), unsigned(result.attention_step), describe(result.status));
  }
  REQUIRE(result.success() && result.launches == 7);
  REQUIRE(engine.resolved() == 12 && runner.last().success());
  dq.expect(example.derivatives(reference.q_data), 4e-5, 4e-4);
  dw.expect(example.derivatives(example.weights), 4e-5, 4e-4);
  dl.expect(example.derivatives(example.latent), 4e-5, 4e-4);
  dp.expect(example.derivatives(example.positions), 4e-5, 4e-4);
  check_fold(runner, [&](q::Shape shape) { return DeviceTensor(device, shape); },
             example, rules, input.cache, views.tape.memory);
  REQUIRE(engine.resolved() == 16);
  return check::done("RV64 projected and paged latent attention");
}
