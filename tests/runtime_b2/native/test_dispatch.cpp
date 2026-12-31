// SPDX-License-Identifier: Apache-2.0
#include "cases.hpp"

#include <cstring>
#include <random>
#include <thread>

namespace cases {
namespace {

using Words = std::vector<std::uint32_t>;

Words read(const vx::Queue& queue, const vx::Buffer& buffer, const vx::WaitList& after) {
  auto data = queue.read(buffer, after).get();
  CHECK(data.size() % 4 == 0);
  Words result(data.size() / 4);
  std::memcpy(result.data(), data.data(), data.size());
  return result;
}

void params(const vx::Device& device, const vx::Module& module) {
  auto kernel = module.kernel("affine3");
  CHECK(kernel.module().handle() == module.handle() && kernel.entry().name == "affine3");
  auto block = kernel.block_hint();
  CHECK(block[0] == device.capabilities().threads && block[1] == device.capabilities().warps);
  std::uint64_t pc = 0;
  CHECK(vx_kernel_address(kernel.handle(), &pc) == VX_SUCCESS && pc == kernel.entry().pc);
  THROWS(Code::invalid_argument, vx::Params(0));
  THROWS(Code::invalid_argument, vx::Params(nullptr, 8));
  auto buffer = device.allocate(64);
  vx::Params args(32);
  THROWS(Code::invalid_argument, args.bind(4, buffer, Mode::read));
  THROWS(Code::out_of_range, args.bind(32, buffer, Mode::read));
  THROWS(Code::invalid_handle, args.bind(0, {}, Mode::read));
  THROWS(Code::invalid_argument, args.bind(0, buffer, static_cast<Mode>(9)));
  args.bind(0, buffer.slice(7, 8), Mode::read).bind(8, buffer, Mode::write);
  args.retain(buffer, Mode::read_write);
  CHECK(args.bindings().size() == 3);
  THROWS(Code::invalid_argument, args.bind(8, buffer, Mode::write));
  THROWS(Code::invalid_argument, args.set(15, std::uint32_t(1)));
  THROWS(Code::out_of_range, args.set(31, std::uint32_t(2)));
  args.set(16, std::uint32_t(4));
  std::uint64_t address = 0;
  std::memcpy(&address, args.bytes().data(), 8);
  CHECK(address == buffer.address() + 7);
  vx::Launch stored(kernel, {}, args);
  args.set(16, std::uint32_t(3));
  CHECK(stored.params().bytes()[16] == 4);
  THROWS(Code::invalid_handle, vx::Launch({}, {}, args));
  THROWS(Code::invalid_argument, vx::Batch({}));
  THROWS(Code::out_of_range, vx::Batch(std::vector<vx::Launch>(33, stored)));
  auto moved = std::move(stored);
  THROWS(Code::invalid_handle, stored.params());
  CHECK(std::move(moved).params().bytes()[16] == 4);
}

void ordered(const vx::Device& device, const vx::Module& module) {
  auto queue = device.queue();
  auto other = device.queue();
  constexpr std::uint32_t n = 137;
  auto x = device.allocate(4 * n);
  auto y = device.allocate(4 * n);
  auto z = device.allocate(4 * n);
  Words expected(n);
  std::mt19937 random(367);
  for (auto& value : expected) {
    value = random();
  }
  auto upload = queue.write(x, expected.data(), x.size());
  auto initial = affine(module, y, x, 9, 16, {n}, {8});
  auto second = affine(module, z, y, 7, 3, {n}, {8});
  auto repeat = affine(module, z, z, 3, 2, {n}, {8});
  CHECK(initial.geometry().grid.x == 18 && initial.occupancy().grid_threads == 144);
  auto one = other.launch(initial, {upload});
  vx::Batch batch({second, repeat, repeat});
  CHECK(batch.argument_bytes() == 3 * sizeof(Affine));
  auto done = queue.batch(batch, {one});
  auto result = read(other, z, {done});
  for (auto& item : expected) {
    item = (((item * 9 + 16) * 7 + 3) * 3 + 2) * 3 + 2;
  }
  CHECK(result == expected);
  CHECK(done.profile().start_ns >= one.profile().end_ns);
  CHECK(queue.stats().batches == 1 && queue.stats().launches == 3);

  // Exercise the implicit launch chain on both workers. No DMA is queued
  // until all operations on the shared output have retired.
  vx::Event last;
  for (unsigned i = 0; i < 12; ++i) {
    last = (i % 2 ? queue : other).launch(repeat);
    for (auto& item : expected) {
      item = item * 3 + 2;
    }
  }
  CHECK(read(queue, z, {last}) == expected);
  auto limited = device.queue({b2::Priority::normal, true, 5, sizeof(Affine) - 1});
  THROWS(Code::queue_full, limited.launch(initial));
  THROWS(Code::queue_full, limited.batch(batch));
  CHECK(limited.stats().submitted == 0);
}

void failed_predecessor(const vx::Device& device, const vx::Module& module) {
  auto source = device.queue();
  auto first = device.queue();
  auto second = device.queue();
  auto third = device.queue();
  auto buffer = device.allocate(32);
  auto step = affine(module, buffer, buffer, 1, 7, {8}, {8});

  // An unmap without a mapping fails on the worker. Its next barrier is a
  // real failed completion event, independent of every subsequent launch.
  CHECK(vx_enqueue_unmap(source.handle(), buffer.handle(), nullptr, 0, nullptr, nullptr)
        == VX_SUCCESS);
  auto error = source.barrier();
  THROWS(Code::invalid_argument, error.wait());
  THROWS(Code::invalid_argument, source.finish());

  for (bool duplicate : {false, true}) {
    first.fill(buffer, 0).wait();
    auto gate = device.timeline();
    CHECK(vx_enqueue_wait_value(first.handle(), gate.handle(), 1, 0, nullptr, nullptr)
          == VX_SUCCESS);
    // Open the gate even if an unexpected failure unwinds the stack.
    struct Release {
      vx_event_h handle;

      ~Release() {
        vx_event_signal(handle, 1);
      }
    } release{gate.handle()};
    auto a = first.launch(step);
    auto b = duplicate ? second.batch(vx::Batch({step}), {error, a, a})
                       : second.launch(step, {error});
    auto c = third.launch(step);
    CHECK(vx_event_wait_value(b.handle(), 1, 20000000) == VX_ERR_TIMEOUT);
    CHECK(!a.ready() && !c.ready());
    gate.signal(1);
    a.wait();
    THROWS(Code::invalid_argument, b.wait());
    THROWS(Code::invalid_argument, c.wait());
    THROWS(Code::invalid_argument, second.finish());
    THROWS(Code::invalid_argument, third.finish());
    CHECK(read(first, buffer, {}) == Words(8, 7));
  }
}

void shapes(const vx::Device& device, const vx::Module& module) {
  auto q = device.queue();
  std::mt19937 random(128);
  for (auto extent : {vx::Dimensions{1}, {29}, {9, 13}, {13, 7, 3}, {5, 1, 7}, {1, 1, 6}}) {
    const auto n = extent.x * extent.y * extent.z;
    auto target = device.allocate(n * 4 + 16);
    auto source = device.allocate(n * 4);
    Words expected(n);
    for (auto& item : expected) {
      item = random();
    }
    q.write(source, expected.data(), source.size());
    q.fill(target, 0x7d);
    vx::Dimensions block = extent.y == 1 ? vx::Dimensions{8} : vx::Dimensions{4, 2};
    auto launched = q.launch(affine(module, target.slice(8, n * 4), source, 13, 17,
                                    extent, block));
    source = {};
    // Immediately churn allocations while device addresses remain in flight.
    q.fill(device.allocate(n * 4), 0);
    auto actual = read(q, target, {launched});
    CHECK(actual[0] == 0x7d7d7d7d && actual[1] == 0x7d7d7d7d);
    CHECK(actual[n + 2] == 0x7d7d7d7d && actual[n + 3] == 0x7d7d7d7d);
    for (std::uint32_t j = 0; j < n; ++j) {
      CHECK(actual[j + 2] == expected[j] * 13 + 17);
    }
  }
}

void concurrent(const vx::Device& device, const vx::Module& module) {
  auto buffer = device.allocate(128);
  auto first = device.queue();
  auto second = device.queue();
  first.fill(buffer, 0).wait();
  auto run = [&](const vx::Queue& queue) {
    for (std::size_t iteration = 0; iteration < 6; ++iteration) {
      auto launch = affine(module, buffer, buffer, 1, 7, {32}, {8});
      queue.launch(launch);
    }
  };
  std::thread a(run, std::cref(first));
  std::thread b(run, std::cref(second));
  a.join();
  b.join();
  first.finish();
  second.finish();
  CHECK(read(first, buffer, {}) == Words(32, 84));
}

} // namespace

vx::Launch affine(const vx::Module& module, const vx::Buffer& destination,
                  const vx::Buffer& source, std::uint32_t scale, std::uint32_t bias,
                  vx::Dimensions shape, vx::Dimensions block) {
  Affine args{0, 0, shape.x, shape.y, shape.z, scale, bias, 0};
  auto params = vx::Params::copy(args);
  params.bind(offsetof(Affine, source), source, Mode::read);
  params.bind(offsetof(Affine, destination), destination, Mode::write);
  return vx::Launch(module.kernel("affine3"), vx::Geometry::cover(shape, block),
                    std::move(params));
}

void dispatch(const vx::Device& device, const vx::Module& module) {
  params(device, module);
  ordered(device, module);
  failed_predecessor(device, module);
  shapes(device, module);
  concurrent(device, module);
}

} // namespace cases
