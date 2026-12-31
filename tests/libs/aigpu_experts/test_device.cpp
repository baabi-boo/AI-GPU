// SPDX-License-Identifier: Apache-2.0
#include "aigpu_moe/device_storage.hpp"
#include "aigpu_moe/experts/bridge.hpp"
#include "reference.hpp"
#include "tensor_vx.hpp"

namespace {

using namespace expert_test;

struct Weights {
  DeviceTensor matrix;
  DeviceTensor bias;
  DeviceTensor dmatrix;
  DeviceTensor dbias;

  Weights(const fixture::Device& device, const Coefficients& source)
      : matrix(device, source.matrix.table.shape)
      , bias(device, source.bias.table.shape)
      , dmatrix(device, {matrix.host.shape.rows, matrix.host.shape.cols, columns, {}})
      , dbias(device, bias.host.shape) {
    matrix.host = source.matrix.table;
    matrix.upload();
    bias.host = source.bias.table;
    bias.upload();
  }

  e::Parameter view() const {
    return {matrix.tensor(), bias.tensor()};
  }

  e::Parameter output() const {
    return {dmatrix.output(), dbias.output()};
  }

  void check(Model& model, Coefficients& expected) {
    dmatrix.expect(model.differentiate(expected.matrix.values), 4e-6, 3e-5);
    dbias.expect(model.differentiate(expected.bias.values), 4e-6, 3e-5);
  }
};

void run(const fixture::Device& device, m::Engine& engine) {
  m::Device runner(engine);
  Problem selection({3, 4, 2, 1, 1, 1, 2, 1.25f, Scoring::softmax, Grouping::maximum,
                     Normalize::selected, Priority::choice});
  selection.enabled = {1, 1, 0};
  Model model(selection, {3, 3, 2}, true, e::Source::tokens, formats[16]);
  auto spec = selection.spec;
  auto expected = model.predict();
  m::Plan plan;
  REQUIRE(m::Plan::build(spec, SIZE_MAX, plan) == Status::ok);
  m::DeviceStorage dispatch;
  REQUIRE(m::DeviceStorage::allocate(engine, plan, 0, SIZE_MAX, dispatch).success());
  DeviceTensor logits(device, {spec.tokens, spec.experts, rows, {}});
  logits.fill(selection.logits);
  fixture::Buffer<uint8_t> enabled(device, selection.enabled.size());
  enabled.write(selection.enabled);
  m::Routing route{{logits.tensor(), {}, enabled.location()}, dispatch.workspace()};
  REQUIRE(route.run(runner, true).success());
  auto tape = dispatch.workspace().tape;

  DeviceTensor input(device, model.x.table.shape);
  input.host = model.x.table;
  input.upload();
  DeviceTensor residual(device, model.skip.table.shape);
  residual.fill(as_float(model.skip.values));
  DeviceTensor output(device, model.skip.table.shape);
  Weights gate(device, model.gate);
  Weights up(device, model.up);
  Weights down(device, model.down);
  e::Parameters parameters{gate.view(), up.view(), down.view()};
  e::Network network{tape.map, model.geometry(), parameters, input.tensor()};
  e::Result result{output.output(), residual.tensor(), float(model.alpha), float(model.beta)};
  e::DeviceMemory scratch;
  REQUIRE(!scratch.matches(engine) && !scratch.bytes());
  REQUIRE(!e::DeviceMemory::allocate(engine, {}, scratch).success());
  auto layout = model.plan(e::Mode::training);
  REQUIRE(e::DeviceMemory::allocate(engine, layout, scratch).success());
  REQUIRE(scratch.matches(engine) && scratch.bytes() == layout.bytes());
  auto workspace = scratch.views();
  e::Forward job{network, result, workspace.forward};
  check_report(job.run(runner), 3);
  output.expect(as_float(expected.result), 4e-6, 1e-5);

  DeviceTensor input_grad(device, {spec.tokens, model.shape.input, rows, {}});
  DeviceTensor skip_grad(device, model.skip.table.shape);
  DeviceTensor logits_grad(device, logits.host.shape);
  DeviceTensor incoming(device, model.incoming.table.shape);
  incoming.fill(as_float(model.incoming.values));
  e::Parameters gradients{gate.output(), up.output(), down.output()};
  e::Gradients leaves{input_grad.output(), skip_grad.output(), logits_grad.output(), gradients};
  e::Backward reverse{job, workspace.reverse, incoming.tensor(), leaves, {tape, model.penalty, {}}};
  check_report(reverse.run(runner), 9);
  input_grad.expect(model.differentiate(model.x.values), 4e-6, 3e-5);
  skip_grad.expect(model.differentiate(model.skip.values), 4e-6, 3e-5);
  logits_grad.expect(model.differentiate(model.logits), 4e-6, 3e-5);
  gate.check(model, model.gate);
  up.check(model, model.up);
  down.check(model, model.down);
  // The three parameter projections share one entry point.
  REQUIRE(engine.resolved() == 16);
  auto stale = job;
  ++stale.network.map.spec.epoch;
  auto failed = stale.run(runner);
  REQUIRE(failed.status == Status::wrong_order && failed.step == e::Step::expand);
  job.storage.packed = {};
  check_report(job.run(runner), 2);
  output.expect(as_float(expected.result), 4e-6, 1e-5);
}

void repeated_bridge(m::Engine& engine) {
  namespace api = e::native;
  api::Execution device;
  api::HostExecution host;
  aigpu_moe_shape shape{3, 1, 1, 1, 1, 1, 1, 1, 0, 1, 0, 0, 0, 0, AIGPU_MOE_RELU, 0, 1, 0};
  float x[] = {1, 2, 3};
  float logits[] = {0, 0, 0};
  float y[] = {-1, -1, -1};
  float weight = 1;
  uint8_t mask[] = {0, 1, 0};
  aigpu_moe_arrays arrays{};
  arrays.input = x;
  arrays.logits = logits;
  arrays.gate = arrays.up = arrays.down = &weight;
  arrays.y = y;
  for (bool masked : {true, false, true}) {
    shape.flags = masked ? AIGPU_MOE_MASK : 0;
    arrays.enabled = masked ? mask : nullptr;
    api::Request request;
    REQUIRE(api::Request::build(shape, request) == Status::ok);
    auto copy = request.dimensions();
    REQUIRE(copy.output_elements == 3);
    copy.output_elements = 1;
    REQUIRE(request.dimensions().output_elements == 3);
    REQUIRE(request.destination(y).storage.size == 3);
    REQUIRE(host.run(request, arrays, 2).success());
    REQUIRE(y[0] == (masked ? 0 : 1) && y[1] == 4 && y[2] == (masked ? 0 : 9));
    std::fill_n(y, 3, -1);
    REQUIRE(device.run(engine, copy.device_bytes, request, arrays).success());
    REQUIRE(y[0] == (masked ? 0 : 1) && y[1] == 4 && y[2] == (masked ? 0 : 9));
  }
}

} // namespace

int main() {
  fixture::Device device;
  m::Engine engine;
  REQUIRE(m::Engine::create({device.device, device.queue, device.module}, 2, true, engine).success());
  run(device, engine);
  repeated_bridge(engine);
  return check::done("RV64 grouped expert forward and backward");
}
