// SPDX-License-Identifier: Apache-2.0
#include "cases.hpp"

#include <algorithm>
#include <array>
#include <cstring>
#include <numeric>
#include <random>
#include <thread>

namespace cases {
namespace {

using namespace std::chrono_literals;
using Bytes = std::vector<std::uint8_t>;

void handles(const vx::Device& device) {
  CHECK(device.handle() && device.driver() == "simx" && device.ordinal() == 0);
  CHECK(device.capabilities().xlen == 64);
  CHECK(device.capabilities().supports(VX_ISA_STD_F | VX_ISA_EXT_TCU));
  THROWS(Code::busy, vx::Device::open("simx"));
  THROWS(Code::invalid_handle, vx::Device().handle());
  THROWS(Code::invalid_handle, vx::Queue().handle());
  THROWS(Code::invalid_handle, vx::Module().handle());
  THROWS(Code::invalid_handle, vx::Kernel().entry());
  THROWS(Code::invalid_handle, vx::Timeline().value());
  THROWS(Code::invalid_handle, vx::Event().wait());
  THROWS(Code::invalid_handle, vx::Buffer().address());
  THROWS(Code::invalid_argument, device.allocate(0));
  THROWS(Code::out_of_range, device.allocate(SIZE_MAX));
  THROWS(Code::invalid_argument, device.allocate(1, static_cast<vx::Placement>(7)));
  THROWS(Code::invalid_argument, device.queue({b2::Priority::low, false, 0, 1024}));
  THROWS(Code::invalid_argument, device.queue({static_cast<b2::Priority>(20)}));
  const auto before = device.memory_info();
  {
    auto storage = device.allocate(32768, vx::Placement::physical);
    CHECK(storage.placement() == vx::Placement::physical);
    CHECK(storage.size() == 32768);
    CHECK(storage.device().handle() == device.handle());
    auto window = storage.slice(64, 256).slice(3, 20);
    CHECK(window.address() == storage.address() + 67 && window.offset() == 67);
    CHECK(storage.contains(window));
    CHECK(!window.contains(storage));
    CHECK(!window.overlaps(storage.slice(0, 67)));
    CHECK(window.overlaps(storage.slice(0, 68)));
    CHECK(device.memory_info().used >= before.used + 32768);
    storage = {};
    CHECK(window.size() == 20 && window.handle());
    THROWS(Code::invalid_argument, window.slice(1, 0));
    THROWS(Code::out_of_range, window.slice(2, SIZE_MAX));
  }
  CHECK(device.memory_info().used == before.used);
  CHECK(device.memory_info().free == before.free);
}

void controls(const vx::Device& device) {
  auto queue = device.queue({b2::Priority::high, false, 12, 64});
  CHECK(!queue.options().profiling && queue.device().handle() == device.handle());
  auto buffer = device.allocate(131072);
  auto s = buffer.slice(0, 64);
  Bytes bytes(65);
  THROWS(Code::queue_full, queue.read(buffer));
  THROWS(Code::queue_full, queue.write(buffer.slice(0, 65), bytes.data(), 65));
  THROWS(Code::invalid_argument, queue.write(s, nullptr, 64));
  THROWS(Code::invalid_argument, queue.write(s, bytes.data(), 63));
  THROWS(Code::invalid_argument, queue.fill(s, nullptr, 4));
  THROWS(Code::invalid_argument, queue.fill(s, bytes.data(), 3));
  THROWS(Code::out_of_range, queue.fill(buffer, bytes.data(), 131072));
  THROWS(Code::invalid_argument, queue.copy(s, buffer.slice(63, 64)));
  THROWS(Code::invalid_argument, queue.copy(s, buffer.slice(64, 32)));
  THROWS(Code::invalid_argument, vx::Region(s, {0}));
  THROWS(Code::invalid_argument, vx::Region(s, {4, 2}, {3}));
  THROWS(Code::invalid_argument, vx::Region(s, {4, 2, 2}, {6, 11}));
  THROWS(Code::out_of_range, vx::Region(s, {1, 2}, {SIZE_MAX}));
  THROWS(Code::out_of_range, vx::Region(s, {1, 1, 3}, {1, SIZE_MAX}));
  THROWS(Code::out_of_range, vx::Region(s, {3, 3}, {32}));
  THROWS(Code::invalid_handle, queue.barrier({vx::Event()}));
  THROWS(Code::invalid_argument, queue.exclusive({}));
  CHECK(queue.stats().submitted == 0);

  auto finished = queue.fill(s, 73);
  finished.wait();
  THROWS(Code::not_supported, finished.profile());
  CHECK(finished.ready() && finished.wait_for(0ns));
  THROWS(Code::invalid_argument, finished.wait_for(-10ns));
  CHECK(vx::wait_all({finished, finished}, 0ns));
  CHECK(vx::wait_all({}, 1ms));
  THROWS(Code::invalid_argument, vx::wait_all({}, -1ns));
  THROWS(Code::invalid_handle, vx::wait_all({finished, vx::Event()}, 0ns));
  CHECK(queue.read(s).get() == Bytes(64, 73));
  queue.finish();
  CHECK(queue.stats().retired == 2);
}

void transfers(const vx::Device& device) {
  auto writer = device.queue();
  auto reader = device.queue();
  auto first = device.allocate(4096);
  auto second = device.allocate(4096);
  std::mt19937 rng(42);
  std::uint64_t moved = 0;
  for (unsigned iteration = 0; iteration < 80; ++iteration) {
    const vx::Extent extent{rng() % 31 + 1, rng() % 6 + 1, rng() % 4 + 1};
    const auto x = extent.width;
    const auto y = extent.rows;
    const auto z = extent.slices;
    const auto row_a = x + rng() % 31;
    const auto row_b = x + rng() % 29;
    const auto slice_a = row_a * y + rng() % 63;
    const auto slice_b = row_b * y + rng() % 67;
    const auto origin_a = rng() % 65;
    const auto origin_b = rng() % 75;
    vx::Region source(first.slice(origin_a, 3500), extent, {row_a, slice_a});
    vx::Region target(second.slice(origin_b, 3500), extent, {row_b, slice_b});
    CHECK(source.bytes() == x * y * z && target.bytes() == source.bytes());
    Bytes packed(source.bytes());
    for (auto& value : packed) {
      value = static_cast<std::uint8_t>(rng());
    }
    Bytes expected(second.size(), 0xb9);
    for (std::size_t plane = 0; plane < z; ++plane) {
      for (std::size_t row = 0; row < y; ++row) {
        auto dst = origin_b + slice_b * plane + row_b * row;
        auto src = x * (plane * y + row);
        std::memcpy(expected.data() + dst, packed.data() + src, x);
      }
    }
    auto fill = reader.fill(second, 0xb9);
    auto saved = packed;
    auto upload = writer.write(source, packed.data(), packed.size());
    std::fill(packed.begin(), packed.end(), 0);
    auto copy = writer.copy(target, source, {fill, upload});
    auto download = reader.read(target, {copy});
    auto entire = reader.read(second);
    writer.flush();
    CHECK(vx::wait_all({entire.event(), download.event(), upload}, 30s));
    CHECK(download.get() == saved);
    auto another = download;
    CHECK(std::move(another).get() == saved);
    CHECK(download.get() == saved);
    CHECK(entire.get() == expected);
    CHECK(fill.id() < upload.id() && upload.id() < copy.id());
    const auto time = copy.profile();
    CHECK(time.start_ns >= upload.profile().end_ns);
    moved += saved.size();
  }
  std::uint8_t pattern[] = {0x35, 0x7c};
  writer.fill(first, pattern, sizeof(pattern));
  auto copied = writer.copy(second.slice(512, 215), first.slice(33, 215));
  auto bytes = reader.read(second.slice(512, 215), {copied}).get();
  for (std::size_t i = 0; i < bytes.size(); ++i) {
    CHECK(bytes[i] == pattern[(i + 1) % 2]);
  }
  writer.finish();
  reader.finish();
  const auto ws = writer.stats();
  const auto rs = reader.stats();
  CHECK(ws.staging_bytes == 0 && ws.in_flight == 0 && ws.failed == 0);
  CHECK(ws.host_to_device == moved && ws.device_to_device == moved + 215);
  CHECK(rs.device_to_host == 80 * 4096 + moved + 215);
  CHECK(rs.filled == 80 * 4096 && rs.peak_staging_bytes >= 4096);
}

void concurrency(const vx::Device& device) {
  auto shared = device.queue();
  auto timeline = device.timeline();
  CHECK(timeline.value() == 0 && !timeline.wait_for(1, 2ms));
  THROWS(Code::invalid_argument, timeline.wait_for(1, -1ns));
  std::thread signal([&] {
    timeline.signal(8);
    timeline.signal(7);
  });
  CHECK(timeline.wait_for(8, std::chrono::nanoseconds::max()));
  signal.join();
  CHECK(timeline.value() == 8);
  auto storage = device.allocate(8 * 1024);
  std::vector<std::thread> workers;
  for (std::size_t i = 0; i < 8; ++i) {
    workers.emplace_back([&, i] {
      auto slice = storage.slice(1024 * i, 1024);
      for (std::size_t pass = 0; pass < 24; ++pass) {
        Bytes packed(1024, static_cast<std::uint8_t>(i * 24 + pass));
        auto written = shared.write(slice, packed.data(), packed.size());
        auto read = shared.read(slice, {written});
        CHECK(read.get() == packed);
      }
      shared.signal(timeline, i + 9).wait();
    });
  }
  for (auto& worker : workers) {
    worker.join();
  }
  timeline.wait(16);
  CHECK(timeline.value() == 16);
  auto stats = shared.stats();
  CHECK(stats.submitted == 8 * 49 && stats.retired == stats.submitted);
  CHECK(stats.failed == 0);
}

void clients(const vx::Device& device) {
  auto q = device.queue();
  auto other = device.queue();
  auto buf = device.allocate(64);
  auto pending = other.fill(buf, 37);
  Bytes readback(64);
  q.exclusive([&](vx_device_h dev, vx_queue_h handle) {
    CHECK(dev == device.handle() && handle == q.handle() && pending.ready());
    THROWS(Code::would_deadlock, q.stats());
    THROWS(Code::would_deadlock, other.barrier());
    THROWS(Code::would_deadlock, device.queue());
    THROWS(Code::would_deadlock, device.allocate(1));
    CHECK(vx_enqueue_read(handle, readback.data(), buf.handle(), 0, 64, 0, nullptr, nullptr)
          == VX_SUCCESS);
  });
  CHECK(readback == Bytes(64, 37));
  THROWS(Code::io_error, q.exclusive([&](auto, auto handle) {
    std::uint8_t pattern = 53;
    CHECK(vx_enqueue_fill_buffer(handle, buf.handle(), 0, 64, &pattern, 1, 0, nullptr, nullptr)
          == VX_SUCCESS);
    throw b2::Error(Code::io_error, "application error");
  }));
  CHECK(other.read(buf).get() == Bytes(64, 53));

  auto late = [&] {
    auto ephemeral = device.queue();
    Bytes packed(64, 99);
    ephemeral.write(buf, packed.data(), packed.size());
    return ephemeral.read(buf);
  }();
  CHECK(late.event().ready() && late.get() == Bytes(64, 99));
}

} // namespace

void run() {
  image();
  CHECK(vx::Device::count() == 1);
  THROWS(Code::invalid_argument, vx::Device::open("bad/driver"));
  THROWS(Code::invalid_argument, vx::Device::open("rtlsim"));
  THROWS(Code::out_of_range, vx::Device::open("simx", 1));
  auto device = vx::Device::open("simx");
  handles(device);
  geometry(device.capabilities());
  controls(device);
  transfers(device);
  concurrency(device);
  clients(device);
  auto image = vx::Image::read("kernel.vxbin");
  auto module = device.load(image);
  CHECK(module.device().handle() == device.handle());
  CHECK(module.entries().size() == image.entries().size());
  THROWS(Code::invalid_argument, module.kernel("absent"));
  pool(device);
  pipeline(device, module);
  dispatch(device, module);
  bridge(device, module);
  wmma(device, module);
}

} // namespace cases

int main(int argc, char** argv) {
  if (argc == 2 && std::strcmp(argv[1], "--unset") == 0) {
    THROWS(cases::Code::invalid_argument, cases::vx::Device::open("simx"));
    return 0;
  }
  CHECK(argc == 1);
  try {
    cases::run();
    std::puts("runtime_b2 native SimX: PASS");
    return 0;
  } catch (const std::exception& error) {
    std::fprintf(stderr, "native runtime check failed: %s\n", error.what());
    return 1;
  }
}
