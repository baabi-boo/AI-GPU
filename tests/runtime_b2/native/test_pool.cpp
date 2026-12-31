// SPDX-License-Identifier: Apache-2.0
#include "cases.hpp"

#include <aigpu/native_pool.hpp>

#include <algorithm>
#include <array>
#include <random>
#include <thread>

namespace cases {
namespace {

using Bytes = std::vector<std::uint8_t>;

void boundaries(const vx::Device& device) {
  THROWS(Code::invalid_argument, vx::PagePool(device, {255, 1024, 1024}));
  THROWS(Code::invalid_argument, vx::PagePool(device, {128, 700, 2048}));
  THROWS(Code::invalid_argument, vx::PagePool(device, {128, 512, 1025}));
  THROWS(Code::invalid_argument, vx::PagePool(device, {128, 512, 256}));
  vx::PagePool pool(device, {128, 1024, 1024});
  CHECK(pool.options().heap_bytes == 1024 && pool.device().handle() == device.handle());
  THROWS(Code::invalid_argument, pool.allocate(0));
  THROWS(Code::out_of_memory, pool.allocate(1025));
  THROWS(Code::wrong_context, pool.describe(device.allocate(256)));
  std::array<vx::Buffer, 8> pieces;
  for (std::size_t i = 0; i < pieces.size(); ++i) {
    pieces[i] = pool.allocate(i + 1);
    auto info = pool.describe(pieces[i]);
    CHECK(info.id == i + 1 && info.heap_id == 1);
    CHECK(info.requested_bytes == i + 1 && info.charged_bytes == 128);
    CHECK(info.address == pieces[i].address() && info.address % 128 == 0);
  }
  auto stats = pool.stats();
  CHECK(stats.charged_bytes == 1024 && stats.requested_bytes == 36);
  CHECK(stats.backing_bytes == 1151 && stats.capacity_bytes == 1024);
  CHECK(stats.peak_charged == 1024 && stats.live_buffers == 8);
  THROWS(Code::out_of_memory, pool.allocate(1));
  for (std::size_t i = 0; i < 8; i += 2) {
    pieces[i] = {};
  }
  CHECK(pool.heaps().front().free_bytes == 512);
  CHECK(pool.heaps().front().largest_free == 128);
  THROWS(Code::out_of_memory, pool.allocate(256));
  pieces[1] = {};
  auto pair = pool.allocate(129);
  CHECK(pool.describe(pair).charged_bytes == 256);
  pieces = {};
  auto slice = pair.slice(125, 4);
  pair = {};
  CHECK(pool.owns(slice) && pool.describe(slice).requested_bytes == 129);
  CHECK(pool.trim() == 0 && pool.stats().live_buffers == 1);
  slice = {};
  CHECK(pool.heaps().front().largest_free == 1024);
  CHECK(pool.trim(1024) == 0 && pool.trim(1023) == 1024);
  CHECK(pool.heaps().empty() && pool.stats().evictions == 1);
}

void random_allocations(const vx::Device& device) {
  vx::PagePool pool(device, {256, 4096, 32768, 8192});
  std::vector<vx::Buffer> live;
  std::mt19937 random(939383);
  std::size_t bytes = 0;
  std::size_t charged = 0;
  for (std::size_t iteration = 0; iteration < 5000; ++iteration) {
    if (!live.empty() && random() % 4 < 2) {
      auto index = random() % live.size();
      bytes -= live[index].size();
      charged -= pool.describe(live[index]).charged_bytes;
      live.erase(live.begin() + index);
    } else {
      auto size = random() % 3100 + 1;
      try {
        auto allocation = pool.allocate(size);
        CHECK(allocation.address() % 256 == 0);
        for (const auto& existing : live) {
          CHECK(!allocation.overlaps(existing));
          CHECK(existing.address() + existing.size() <= allocation.address()
                || allocation.address() + size <= existing.address());
        }
        std::size_t extent = 256;
        while (extent < size) {
          extent *= 2;
        }
        CHECK(pool.describe(allocation).charged_bytes == extent);
        bytes += size;
        charged += extent;
        live.push_back(std::move(allocation));
      } catch (const b2::Error& error) {
        CHECK(error.code() == Code::out_of_memory);
      }
    }
    const auto stats = pool.stats();
    CHECK(stats.requested_bytes == bytes && stats.charged_bytes == charged);
    CHECK(stats.live_buffers == live.size() && stats.capacity_bytes <= pool.options().capacity);
    std::size_t free = 0;
    std::size_t idle = 0;
    std::size_t allocations = 0;
    for (auto heap : pool.heaps()) {
      CHECK(heap.largest_free <= heap.free_bytes);
      free += heap.free_bytes;
      allocations += heap.allocations;
      if (!heap.allocations) {
        idle += heap.bytes;
      }
    }
    CHECK(allocations == live.size() && free + charged == stats.capacity_bytes);
    CHECK(idle == stats.idle_bytes && idle <= pool.options().idle_limit);
  }
  live.clear();
  auto jumbo = pool.allocate(24577);
  CHECK(pool.describe(jumbo).charged_bytes == 32768 && pool.stats().heaps == 1);
  jumbo = {};
  CHECK(pool.stats().heaps == 0);
}

void retention(const vx::Device& device) {
  auto queue = device.queue();
  vx::PagePool pool(device, {256, 2048, 2048});
  auto copy = pool;
  auto destination = device.allocate(2048);
  auto temporary = pool.allocate(2048);
  auto upload = queue.fill(temporary, 78);
  auto transferred = queue.copy(destination, temporary, {upload});
  temporary = {};
  transferred.wait();
  // Retirement may only return pooled storage once every dependent command
  // has released the lease. A fresh allocation reaps all completed payloads.
  auto next = copy.allocate(2048);
  CHECK(pool.describe(next).id == 2 && copy.owns(next));
  queue.fill(next, 19).wait();
  CHECK(queue.read(destination).get() == Bytes(2048, 78));
  next = {};
  device.collect();
  CHECK(pool.stats().live_buffers == 0);

  auto store = [&] {
    vx::PagePool short_pool(device, {256, 256, 1024});
    return short_pool.allocate(77);
  }();
  queue.fill(store, 87).wait();
  CHECK(queue.read(store).get() == Bytes(77, 87));
}

void threads(const vx::Device& device) {
  vx::PagePool pool(device, {256, 4096, 65536, 4096});
  std::vector<std::thread> tasks;
  for (std::size_t i = 0; i < 6; ++i) {
    tasks.emplace_back([&, i] {
      auto q = device.queue();
      for (unsigned count = 0; count < 16; ++count) {
        auto buffer = pool.allocate(53 + 7 * count + i);
        auto pattern = static_cast<std::uint8_t>(13 * count + i);
        q.fill(buffer, pattern);
        CHECK(q.read(buffer).get() == Bytes(buffer.size(), pattern));
        CHECK(pool.owns(buffer));
        if (count % 4 == 0) {
          pool.trim(4096);
        }
      }
    });
  }
  for (auto& thread : tasks) {
    thread.join();
  }
  CHECK(pool.stats().allocations == 96 && pool.stats().live_buffers == 0);
}

} // namespace

void pool(const vx::Device& device) {
  boundaries(device);
  random_allocations(device);
  retention(device);
  threads(device);
}

} // namespace cases
