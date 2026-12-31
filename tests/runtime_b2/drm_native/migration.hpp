// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../drm/fixture.hpp"
#include "../native/args.hpp"
#include <aigpu/drm_journal.hpp>
#include <aigpu/drm_native.hpp>

namespace test {

inline void migrated(b2::Context& context, const b2::native::Device& device,
                     const b2::native::Module& module) {
  namespace vx = b2::native;
  constexpr std::size_t length = 512;
  auto stream = context.stream();
  auto queue = device.queue();
  vx::Bridge engine(stream, queue);
  auto x = device.allocate(length);
  auto y = device.allocate(length);
  auto params = vx::Params::copy(Affine{0, 0, length / 4, 1, 1, 53, 17, 0});
  params.bind(offsetof(Affine, source), x, Mode::read);
  params.bind(offsetof(Affine, destination), y, Mode::write);
  vx::Launch operation(module.kernel("affine3"), vx::Geometry::cover({length / 4}, {8}), params);
  auto initial = queue.stats();
  auto staging = context.allocate(2 * length);
  auto expected = data(length, 8711);
  Journal journal;
  for (std::uint32_t epoch = 0; epoch < 2; ++epoch) {
    auto board = test::device();
    auto file = board.open(101 + epoch);
    auto placement = request(1, 0, page);
    {
      auto bindings = [&]() {
        if (!epoch) {
          auto lease = file.reserve(placement);
          auto state = lease.allocate(length, Domain::managed).map();
          state.prefetch(Domain::system);
          write(state, expected);
          return std::make_pair(lease, state);
        }
        auto record = journal.export_record();
        VERIFY(!record.first.dependency);
        auto image = Checkpoint::decode(record.second.data(), record.second.size());
        auto restored = image.restore(file, placement);
        VERIFY(!restored.lease().memory().system_bytes);
        VERIFY(Checkpoint::inspect(restored.at("state")) == expected);
        return std::make_pair(restored.lease(), restored.at("state"));
      }();
      auto lease = bindings.first;
      auto state = bindings.second;
      lease.set_policy(FaultPolicy::system);
      Bridge bridge(stream, lease);
      CacheBridge cache(bridge);
      NativeRoute route(bridge, engine, staging);
      b2::Graph graph;
      auto copy = route.send(x, state).append(graph);
      auto dispatch = graph.add(engine.launch(operation), {copy.completion});
      auto arrive = route.receive(state, y).append(graph, {dispatch});
      auto cold = graph.add(cache.evict(state), {arrive.completion});
      auto capture = graph.add(journal.capture(bridge, {{"state", state}}, epoch), {cold});
      auto run = graph.instantiate().launch(stream);
      VERIFY(run.wait().ok());
      VERIFY(run.ticket(dispatch).profile().kind == b2::Kind::native_launch);
      VERIFY(run.ticket(capture).profile().bytes_read == page);
      auto image = journal.read();
      VERIFY(image.page(0, 0).location == Location::saved);
      VERIFY(image.view("state").address == state.address());
      for (std::size_t i = 0; i < length; i += 4) {
        std::uint32_t input = 0;
        for (unsigned j = 0; j < 4; ++j) {
          input |= std::uint32_t(expected[i + j]) << (8 * j);
        }
        auto output = input * 53 + 17;
        for (unsigned j = 0; j < 4; ++j) {
          expected[i + j] = static_cast<std::uint8_t>(output >> (8 * j));
        }
      }
      VERIFY(image.read("state") == expected);
      VERIFY(!lease.fault() && !lease.memory().system_bytes);
      board.audit();
    }
    // A completed graph may release its captured resources on a
    // worker. Draining the stream also orders the next launch.
    VERIFY(stream.synchronize().ok());
    board.audit();
  }
  queue.finish();
  auto final = queue.stats();
  VERIFY(final.launches == initial.launches + 2);
  VERIFY(final.host_to_device == initial.host_to_device + 2 * length);
  VERIFY(final.device_to_host == initial.device_to_host + 2 * length);
  VERIFY(journal.history().latest == 2);
  auto first = journal.read(1);
  auto second = journal.read(2);
  VERIFY(first.apply(second.since(first)).read("state") == expected);
}

} // namespace test
