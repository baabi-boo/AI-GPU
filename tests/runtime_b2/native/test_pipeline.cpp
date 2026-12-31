// SPDX-License-Identifier: Apache-2.0
#include "cases.hpp"

#include <aigpu/native_pool.hpp>

#include <algorithm>
#include <array>
#include <cstring>
#include <random>

namespace cases {
namespace {

using Words = std::array<std::uint32_t, 64>;

std::vector<vx::Stage> stages(const vx::Module& module, vx::Buffer source, vx::Buffer result) {
  std::vector<vx::Stage> stages;
  for (std::uint32_t i = 0; i < 4; ++i) {
    auto args = vx::Params::copy(Affine{0, 0, 64, 1, 1, 2 + i, 3 + i, 0});
    std::vector<vx::ScratchArg> scratch;
    if (i == 0) {
      args.bind(0, source, Mode::read);
    } else {
      scratch.push_back({i - 1, 0, Mode::read});
    }
    if (i == 3) {
      args.bind(8, result, Mode::write);
    } else {
      scratch.push_back({i, 8, Mode::write});
    }
    stages.push_back({module.kernel("affine3"), vx::Geometry::cover({64}, {8}),
                      std::move(args), std::move(scratch)});
  }
  return stages;
}

std::vector<vx::Scratch> slots() {
  return {{"first", 256}, {"middle", 256}, {"last", 256}};
}

void controls(const vx::Device& device, const vx::Module& module) {
  auto permanent = device.allocate(1024);
  auto work = stages(module, permanent, permanent);
  THROWS(Code::invalid_argument, vx::Pipeline(slots(), {}));
  THROWS(Code::invalid_argument, vx::Pipeline({}, work));
  THROWS(Code::out_of_range, vx::Pipeline(slots(), std::vector<vx::Stage>(33, work[0])));
  auto unused = slots();
  unused.push_back({"other", 64});
  THROWS(Code::invalid_argument, vx::Pipeline(unused, work));
  auto invalid = slots();
  invalid[0].name = "last";
  THROWS(Code::invalid_argument, vx::Pipeline(invalid, work));
  invalid[0].name = "slot";
  invalid[0].alignment = 13;
  THROWS(Code::invalid_argument, vx::Pipeline(invalid, work));
  invalid[0].alignment = 1;
  invalid[0].bytes = SIZE_MAX;
  THROWS(Code::out_of_range, vx::Pipeline(invalid, work));
  work[0].scratch[0].mode = Mode::read_write;
  THROWS(Code::invalid_argument, vx::Pipeline(slots(), work));
  work[0].scratch[0] = {0, 0, Mode::write};
  THROWS(Code::invalid_argument, vx::Pipeline(slots(), work));
  work[0].scratch[0] = {0, 4, Mode::write};
  THROWS(Code::invalid_argument, vx::Pipeline(slots(), work));
  work[0].scratch[0] = {3, 8, Mode::write};
  THROWS(Code::out_of_range, vx::Pipeline(slots(), work));
  work[0].scratch[0] = {0, 8, Mode::write};
  work[1].scratch[0].offset = 8;
  THROWS(Code::invalid_argument, vx::Pipeline(slots(), work));
  work[1].scratch[0].offset = 0;
  auto plan = vx::Pipeline(slots(), work);
  vx::PagePool pool(device, {256, 1024, 1024});
  auto storage = pool.allocate(768);
  THROWS(Code::out_of_range, plan.bind(storage.slice(0, 511)));
  THROWS(Code::invalid_argument, plan.bind(storage.slice(1, 512)));
  THROWS(Code::out_of_range, plan.stage(4));
  auto overlap = stages(module, storage.slice(0, 256), permanent);
  THROWS(Code::invalid_argument, vx::Pipeline(slots(), overlap).bind(storage));
  vx::PagePool small(device, {256, 256, 256});
  THROWS(Code::out_of_memory, plan.bind(small));
  vx::PagePool unaligned(device, {128, 1024, 1024});
  THROWS(Code::invalid_argument, plan.bind(unaligned));
}

void planning(const vx::Module& module) {
  // Derive lifetimes independently, then check address exclusivity at every
  // stage. These calls inspect layouts without dispatching a kernel.
  std::mt19937 random(8);
  for (unsigned rep = 0; rep < 500; ++rep) {
    std::size_t count = 2 + random() % 10;
    std::size_t n = 1 + random() % 27;
    std::vector<vx::Scratch> slots;
    std::vector<vx::Stage> work;
    for (std::size_t i = 0; i < count; ++i) {
      work.push_back({module.kernel("affine3"), {}, vx::Params(n * 8), {}});
    }
    std::vector<std::pair<std::size_t, std::size_t>> lifetimes;
    std::vector<std::size_t> pressure(count, 0);
    for (std::size_t i = 0; i < n; ++i) {
      auto start = random() % count;
      auto finish = start + random() % (count - start);
      auto bytes = random() % 1000 + 1;
      auto alignment = std::size_t(1) << (random() % 10);
      slots.push_back({"temp" + std::to_string(i), bytes, alignment});
      lifetimes.emplace_back(start, finish);
      work[start].scratch.push_back({i, i * 8, Mode::write});
      if (finish > start) {
        work[finish].scratch.push_back({i, i * 8, Mode::read});
      }
      for (auto time = start; time <= finish; ++time) {
        pressure[time] += bytes;
      }
    }
    const auto layout = vx::Pipeline(slots, work).workspace();
    CHECK(layout.peak_live == *std::max_element(pressure.begin(), pressure.end()));
    CHECK(layout.peak_live <= layout.bytes);
    for (std::size_t i = 0; i < n; ++i) {
      const auto& item = layout.placements[i];
      CHECK(item.slot.name == slots[i].name && item.slot.bytes == slots[i].bytes);
      CHECK(item.offset % slots[i].alignment == 0);
      CHECK(item.offset + slots[i].bytes <= layout.bytes);
      CHECK(item.first_stage == lifetimes[i].first && item.last_stage == lifetimes[i].second);
      for (std::size_t j = 0; j < i; ++j) {
        const auto offset = layout.placements[j].offset;
        if (offset + slots[j].bytes > item.offset && item.offset + slots[i].bytes > offset) {
          CHECK(lifetimes[j].second < lifetimes[i].first || lifetimes[i].second < lifetimes[j].first);
        }
      }
    }
  }
}

void evaluate(const vx::Device& device, const vx::Module& module) {
  auto queue = device.queue();
  auto input = device.allocate(256);
  auto output = device.allocate(256);
  const auto plan = vx::Pipeline(slots(), stages(module, input, output));
  auto layout = plan.workspace();
  CHECK(plan.size() == 4 && plan.stage(2).scratch.size() == 2);
  CHECK(plan.device().handle() == device.handle());
  CHECK(layout.peak_live == 512 && layout.sum_bytes == 768 && layout.bytes == 512);
  CHECK(layout.placements[0].offset == layout.placements[2].offset);
  vx::PagePool pool(device, {256, 512, 512});
  b2::Options options;
  options.staging_limit = 8;
  b2::Context context(options);
  auto stream = context.stream();
  vx::Bridge bridge(stream, queue);
  b2::Graph graph;
  auto node = graph.add(bridge.pipeline(plan, pool));
  auto executable = graph.instantiate();
  CHECK(executable.info().stats.max_staging_bytes == 0);
  auto occupied = pool.allocate(512);
  CHECK(executable.launch(stream).wait().status == Code::out_of_memory);
  stream.reset();
  occupied = {};

  for (std::uint32_t pass = 0; pass < 6; ++pass) {
    Words source{};
    for (std::size_t i = 0; i < source.size(); ++i) {
      source[i] = i * 31 + pass;
    }
    queue.write(input, source.data(), sizeof(source)).wait();
    if (pass == 0) {
      auto arena = pool.allocate(512);
      queue.batch(plan.bind(arena)).wait();
    } else {
      auto run = executable.launch(stream);
      CHECK(run.wait().ok());
      auto profile = run.ticket(node).profile();
      CHECK(profile.kind == b2::Kind::native_pipeline);
      CHECK(profile.bytes_read == 1024 && profile.bytes_written == 1024);
    }
    auto bytes = queue.read(output).get();
    Words got{};
    std::memcpy(got.data(), bytes.data(), bytes.size());
    for (std::size_t i = 0; i < source.size(); ++i) {
      std::uint32_t expected = source[i];
      for (unsigned j = 0; j < 4; ++j) {
        expected = expected * (2 + j) + (3 + j);
      }
      CHECK(got[i] == expected);
    }
  }
  queue.finish();
  CHECK(pool.stats().live_buffers == 0);
  CHECK(pool.stats().heap_allocations == 1 && pool.stats().allocations == 7);
}

} // namespace

void pipeline(const vx::Device& device, const vx::Module& module) {
  controls(device, module);
  planning(module);
  evaluate(device, module);
}

} // namespace cases
