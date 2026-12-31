// SPDX-License-Identifier: Apache-2.0

#include "aigpu_moe/device_storage.hpp"
#include "reference_sequence.hpp"
#include "reference_transfer.hpp"
#include "tensor_vx.hpp"

using namespace moe_test;

int main() {
  fixture::Device device;
  m::Engine engine;
  REQUIRE(m::Engine::create({device.device, device.queue, device.module}, 2, true, engine).success());
  m::Device runner(engine);
  Problem sample({4, 6, 2, 3, 1, 1, 2, 1.5f, Scoring::sigmoid, Grouping::corrected_pair,
                  Normalize::selected, Priority::probability}, 4);
  auto spec = sample.spec;
  sample.enabled = {1, 0, 1, 1};
  Sequences sequences{{0, 2, 4}, {.25f, 2.f}};
  m::Plan plan;
  REQUIRE(m::Plan::build(spec, SIZE_MAX, plan) == Status::ok);
  m::DeviceStorage storage;
  m::Summary summary;
  REQUIRE(!storage.summary(engine, summary).success());
  size_t extra;
  REQUIRE(m::Local::capacity(spec, sequences.count(), extra) == Status::ok);
  size_t bytes = plan.size().total + extra;
  REQUIRE(!m::DeviceStorage::allocate(engine, plan, sequences.count(), bytes - 1, storage).success());
  REQUIRE(m::DeviceStorage::allocate(engine, plan, sequences.count(), bytes, storage).success());
  REQUIRE(storage.matches(engine) && storage.bytes() == bytes);

  auto make = [&](q::Shape shape) { return DeviceTensor(device, shape); };
  DeviceTensor logits(device, {spec.tokens, spec.experts, rows, formats[11]});
  DeviceTensor correction(device, {1, spec.experts, columns, formats[2]});
  sample.logits = logits.fill(sample.logits);
  sample.correction = correction.fill(sample.correction);
  fixture::Buffer<uint8_t> mask(device, sample.enabled.size());
  mask.write(sample.enabled);
  m::Inputs inputs{logits.tensor(), correction.tensor(), mask.location()};
  m::Routing route{inputs, storage.workspace()};
  auto result = route.run(runner, true);
  if (!result.success()) {
    std::fprintf(stderr, "phase %u failed (%s), worker %u\n", unsigned(result.phase),
                 describe(result.status), runner.last().worker);
  }
  REQUIRE(result.success() && result.launches == 6 && engine.resolved() == 6);
  REQUIRE(storage.summary(engine, summary).success());
  REQUIRE(summary.active == 3 && summary.requested == 6);
  std::vector<uint64_t> compact(plan.size().map / 8);
  m::Map map;
  REQUIRE(storage.download(engine, location(compact), map).success());
  sample.reference().compare(map);

  m::DeviceMap uploaded;
  REQUIRE(!m::DeviceMap::upload(engine, map, plan.size().map - 1, uploaded).success());
  REQUIRE(m::DeviceMap::upload(engine, map, plan.size().map, uploaded).success());
  REQUIRE(uploaded.matches(engine) && uploaded.bytes() == plan.size().map);
  check_movement(runner, make, sample, uploaded.view(), 3, formats[16], rows);
  auto tape = storage.workspace().tape;
  check_gradient(runner, make, sample, tape, {.1f, .07f});
  check_feedback(runner, make, sample, tape);
  fixture::Buffer<uint32_t> bounds(device, sequences.offsets.size());
  fixture::Buffer<float> weights(device, sequences.weights.size());
  bounds.write(sequences.offsets);
  weights.write(sequences.weights);
  m::Sequences labels{bounds.location(), weights.location(), sequences.count()};
  check_sequences(runner, make, sample, tape, sequences, labels, storage.local());
  m::Objective objective;
  REQUIRE(storage.objective(engine, objective).success());
  sequences.compare(sample, objective);
  REQUIRE(engine.resolved() == 13);

  auto stale = uploaded.view();
  ++stale.spec.epoch;
  Metrics metrics;
  REQUIRE(runner.run(m::Audit{stale}, metrics) == Status::wrong_order);
  REQUIRE(!runner.last().success());
  REQUIRE(runner.run(m::Audit{uploaded.view()}, metrics) == Status::ok);
  return check::done("RV64 grouped expert routing and gate training");
}
