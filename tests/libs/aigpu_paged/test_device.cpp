// SPDX-License-Identifier: Apache-2.0

#include "aigpu_flash/paged/resident.hpp"
#include "aigpu_flash/paged/device_prefix.hpp"
#include "tensor_vx.hpp"

using namespace tensor_fixture;
using namespace aigpu::flash;
namespace p = aigpu::flash::paged;

int main() {
  fixture::Device device;
  Engine engine;
  REQUIRE(Engine::create({device.device, device.queue, device.module}, 2, true, engine).success());
  constexpr Layout rows = Layout::row_major;
  Geometry grid{2, 1, 2, 2, 1, 2, 1};
  p::Config config{grid, {3, 2, 1, Order::head_major}};
  DeviceTensor k_cache(device, {6, 2, rows, {q::Format::e4m3fn, q::Scaling::mx}});
  DeviceTensor v_cache(device, {6, 1, rows, {q::Format::f16}});
  p::Pair cache{k_cache.output(), v_cache.output()};
  p::DeviceCache session;
  REQUIRE(p::DeviceCache::open({}, config, cache, session) == Status::invalid_argument);
  REQUIRE(p::DeviceCache::open(p::Resident(engine), config, cache, session) == Status::ok);
  DeviceTensor k(device, {1, 2, rows, {}});
  DeviceTensor v(device, {1, 1, rows, {}});
  p::Pair incoming{k.tensor(), v.tensor()};
  p::Change changes[2];
  REQUIRE(p::Change::fresh(1, 1, 10, changes[0]) == Status::ok);
  p::Update stats;
  p::PrefixPlan plan;
  REQUIRE(p::PrefixPlan::self_attention(session.current(), {changes, 2}, plan) == Status::ok);
  p::DevicePrefix prefix;
  REQUIRE(p::DevicePrefix::upload(engine, plan, prefix).success());
  REQUIRE(prefix.matches(engine));
  DeviceTensor packed(device, {1, 7, Layout::column_major, {q::Format::f16}});
  packed.fill({2, 3, 1, -5, 1, -2, 6});
  DeviceTensor queries(device, {4, 2, rows, {q::Format::bf16}});
  p::Projection projection{prefix.prefix(), packed.tensor(), queries.output(), {k.output(), v.output()}};
  Device runner(engine);
  REQUIRE(projection.run(runner).success());
  queries.expect({2, 3, 1, -5, 0, 0, 0, 0});
  REQUIRE(session.update({changes, 2}, incoming, stats) == Status::ok);
  REQUIRE(stats.epoch == 2 && stats.metrics.elements == 3 && stats.demand.new_pages == 1);
  Sequence first;
  REQUIRE(session.current().lookup(0, first) == Status::ok);
  REQUIRE(p::Change::suffix(0, first, 1, 1, 1, changes[0]) == Status::ok);
  REQUIRE(p::Change::suffix(0, first, 1, 0, 1, changes[1]) == Status::ok);
  k.fill({2, 1});
  v.fill({-2});
  REQUIRE(session.stage({changes, 2}, incoming, stats) == Status::ok);
  REQUIRE(stats.demand.copies == 1 && stats.demand.shared_pages == 1);
  REQUIRE(stats.metrics.elements == 6 && session.current().epoch() == 2);
  REQUIRE(session.validate(true) == Status::ok);
  DeviceTensor keys(device, {4, 2, rows, {}}), values(device, {4, 1, rows, {}});
  Metrics metrics;
  p::Pair output{keys.output(), values.output()};
  REQUIRE(session.gather(output, metrics, true) == Status::ok);
  keys.expect({1, -2, 2, 1, 1, -2, 0, 0});
  values.expect({6, -2, 6, 0});
  REQUIRE(session.commit(stats.epoch) == Status::ok);
  queries.fill({1, 0, 0, 1, 2, -1, 3, 1});
  DeviceTensor y(device, {4, 1, rows, {}});
  Mask mask{Window::causal(), {}, {}};
  Scoring scoring;
  scoring.scale = 0.5f;
  std::vector<float> expected{float(8. / (1. + std::exp(.5)) - 2.),
                              float(8. / (1. + std::exp(1.5)) - 2.), 6, 6};
  auto report = session.attend(queries.tensor(), y.output(), mask, scoring);
  REQUIRE(report.success() && report.launches == 1);
  y.expect(expected, 1e-6, 1e-6);
  Workspace memory;
  REQUIRE(Workspace::allocate(engine, grid, false, false, 2, memory).success());
  report = session.attend(queries.tensor(), y.output(), mask, scoring, {}, {}, memory.split());
  REQUIRE(report.success() && report.launches == 2);
  y.expect(expected, 1e-6, 1e-6);
  REQUIRE(session.backend().last().success() && engine.resolved() == 7);
  REQUIRE(session.current().lookup(0, first) == Status::ok);
  REQUIRE(p::Change::suffix(0, first, 1, 0, 1, changes[0]) == Status::ok);
  changes[1] = changes[0];
  REQUIRE(session.stage({changes, 2}, {}, stats) == Status::ok);
  REQUIRE(stats.schedule_bytes == 0 && stats.demand.shared_tokens == 2);
  REQUIRE(session.gather(output, metrics, true) == Status::ok);
  keys.expect({2, 1, 0, 0, 2, 1, 0, 0});
  values.expect({-2, 0, -2, 0});
  REQUIRE(session.cancel(stats.epoch) == Status::ok);
  REQUIRE(session.current().epoch() == 3 && !session.staged());
  return check::done("RV64 transactional paged attention");
}
