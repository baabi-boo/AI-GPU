// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../drm/fixture.hpp"
#include "../native/args.hpp"
#include <aigpu/drm_native.hpp>
#include <aigpu/drm_page_move.hpp>

namespace test {

inline void paged(b2::Context& context, const b2::native::Device& device,
                  const b2::native::Module& module) {
  namespace vx = b2::native;
  constexpr std::size_t bytes = 3 * page + 512;
  constexpr std::uint32_t width = bytes / 4;
  auto board = test::device();
  auto lease = board.open(211).reserve(request(1, page, page));
  PageCache cache(lease);
  cache.enable({{}, Reclaim{}, true});
  auto stream = context.stream();
  auto queue = device.queue();
  Bridge driver(stream, lease);
  CacheBridge pressure(driver);
  vx::Bridge accelerator(stream, queue);
  NativeRoute route(driver, accelerator, context.allocate(2048));
  auto src = lease.allocate(bytes, Domain::managed).map();
  auto tmp = lease.allocate(bytes, Domain::managed).map();
  auto dst = lease.allocate(bytes, Domain::managed).map();
  auto x = device.allocate(bytes);
  auto y = device.allocate(bytes);
  auto seed = context.allocate(bytes);
  auto host = context.allocate(bytes);
  auto values = data(bytes);
  VERIFY(stream.upload(seed, values.data(), values.size()).wait().ok());
  auto params = vx::Params::copy(Affine{0, 0, width, 1, 1, 37, 101, 0});
  params.bind(offsetof(Affine, source), x, Mode::read);
  params.bind(offsetof(Affine, destination), y, Mode::write);
  vx::Launch operation(module.kernel("affine3"), vx::Geometry::cover({width}, {8}), std::move(params));
  b2::Graph graph;
  auto upload = graph.add(driver.upload(src, seed));
  auto copy = PageMove::copy(tmp, src, {2}).batches(0, 2);
  auto batch = copy.append(graph, driver, {}, {upload});
  auto send = route.send(x, tmp).append(graph, {batch.back()});
  auto launch = graph.add(accelerator.launch(operation), {send.completion});
  auto receive = route.receive(dst, y).append(graph, {launch});
  auto evict = graph.add(pressure.evict(dst), {receive.completion});
  graph.add(driver.download(host, dst), {evict});
  auto executable = graph.instantiate();
  auto start = queue.stats();
  auto run = executable.launch(stream);
  VERIFY(run.wait().ok());
  auto result = stream.download(host).get();
  VERIFY(run.ticket(launch).profile().kind == b2::Kind::native_launch);
  for (std::size_t i = 0; i < bytes; i += 4) {
    std::uint32_t v = 0;
    for (unsigned j = 0; j < 4; ++j) {
      v |= std::uint32_t(values[i + j]) << (8 * j);
    }
    v = v * 37 + 101;
    for (unsigned j = 0; j < 4; ++j) {
      VERIFY(result[i + j] == static_cast<std::uint8_t>(v >> (8 * j)));
    }
  }
  queue.finish();
  auto final = queue.stats();
  VERIFY(final.launches == start.launches + 1);
  VERIFY(final.host_to_device == start.host_to_device + bytes);
  VERIFY(final.device_to_host == start.device_to_host + bytes);
  VERIFY(batch.size() == 2 && !lease.statistics().failures);
  auto working = cache.statistics();
  VERIFY(working.peak_pages == 2 && working.committed > 12 && !working.failed);
  VERIFY(working.restored_bytes >= 8 * page && working.evicted_bytes >= 10 * page);
  VERIFY(cache.survey({src, tmp, dst}).totals().saved_bytes == 10 * page);
  board.audit();
}

} // namespace test
