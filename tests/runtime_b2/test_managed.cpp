// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"
#include <aigpu/graph.hpp>
#include <aigpu/managed.hpp>

#include <algorithm>
#include <cstring>
#include <numeric>
#include <random>

using namespace aigpu::b2;

namespace {

using Bytes = std::vector<std::uint8_t>;
constexpr std::size_t page = 4096;

void check_bytes(const ManagedBuffer& buffer, const Bytes& expected) {
  auto mapping = buffer.map(Mode::read);
  CHECK(mapping.size() == expected.size());
  CHECK(std::equal(expected.begin(), expected.end(), mapping.read()));
  THROWS(Code::access_denied, mapping.write());
}

void lifetime_and_bounds() {
  Context context;
  auto stream = context.stream();
  ManagedBuffer empty;
  CHECK(empty.size() == 0 && !empty.overlaps(empty));
  THROWS(Code::invalid_handle, empty.prefetch(Location::pool));
  THROWS(Code::invalid_handle, ManagedBuffer::allocate({}, 1));
  THROWS(Code::invalid_argument, ManagedBuffer::allocate(stream, 0));
  THROWS(Code::invalid_argument, ManagedBuffer::allocate(stream, 1, {64, page}));
  THROWS(Code::invalid_argument, ManagedBuffer::allocate(stream, 1, {300, page}));
  THROWS(Code::invalid_argument, ManagedBuffer::allocate(stream, 1, {page, page + 1}));
  THROWS(Code::out_of_range, ManagedBuffer::allocate(stream, SIZE_MAX));
  THROWS(Code::out_of_range, ManagedBuffer::allocate(stream, page * 1048577ULL));
  auto memory = ManagedBuffer::allocate(stream, page * 3 + 19, {page, 2 * page});
  CHECK(context.pool_stats().live_bytes == 0);
  CHECK(memory.pages().size() == 4 && memory.pages().back().bytes == 19);
  auto pair = memory.slice(page - 3, 7);
  CHECK(pair.offset() == page - 3 && pair.size() == 7);
  CHECK(pair.pages().size() == 2 && pair.overlaps(memory));
  CHECK(!pair.overlaps(memory.slice(page + 4, 5)));
  THROWS(Code::out_of_range, memory.slice(1, SIZE_MAX));
  THROWS(Code::invalid_argument, memory.slice(1, 0));
  THROWS(Code::invalid_argument, memory.map(static_cast<Mode>(7)));
  THROWS(Code::invalid_argument, memory.prefetch(static_cast<Location>(7)));
  THROWS(Code::invalid_argument, memory.advise({static_cast<Preference>(7)}));
  THROWS(Code::invalid_argument, memory.advise({Preference::backing, false, 2}));
  THROWS(Code::invalid_argument, memory.copy_from(context.allocate(1)));
  THROWS(Code::invalid_argument, memory.copy_to(context.allocate(1)));
  THROWS(Code::invalid_argument, memory.access("empty", Mode::read, {}, {}));
  auto mapping = pair.map(Mode::write);
  CHECK(memory.stats().mapped);
  THROWS(Code::access_denied, mapping.read());
  THROWS(Code::busy, memory.map(Mode::read));
  std::memset(mapping.write(), 21, 7);
  auto moved = std::move(mapping);
  CHECK(mapping.size() == 0 && moved.size() == 7);
  THROWS(Code::invalid_handle, mapping.write());
  CHECK(stream.submit(memory.prefetch(Location::pool)).wait().status == Code::busy);
  stream.reset();
  CHECK(stream.submit(pair.fill(1)).wait().status == Code::busy);
  stream.reset();
  mapping = std::move(moved);
  mapping.close();
  mapping.close();
  CHECK(!memory.stats().mapped);
  CHECK(stream.submit(memory.prefetch(Location::pool)).wait().status == Code::out_of_memory);
  stream.reset();
  CHECK(context.pool_stats().live_bytes == 0);
  Bytes expected(memory.size(), 0);
  std::fill_n(expected.begin() + page - 3, 7, 21);
  check_bytes(memory, expected);
  auto retained = pair.map(Mode::read);
  pair = {};
  memory = {};
  CHECK(retained.read()[6] == 21);
  auto small = ManagedBuffer::allocate(stream, 40);
  context.close();
  THROWS(Code::closed, small.map(Mode::read));
  CHECK(retained.read()[0] == 21);
}

void page_policy() {
  Context context;
  auto stream = context.stream();
  auto memory = ManagedBuffer::allocate(stream, 5 * page + 11, {page, 3 * page});
  auto a = memory.slice(0, page);
  auto b = memory.slice(page, page);
  auto c = memory.slice(2 * page, page);
  auto d = memory.slice(3 * page, page);
  auto e = memory.slice(4 * page, page);
  auto f = memory.slice(5 * page, 11);
  stream.submit(a.advise({Preference::automatic, true, 2}));
  auto output = context.allocate(page);
  CHECK(stream.submit(a.copy_to(output)).wait().ok());
  CHECK(stream.download(output).get() == Bytes(page));
  auto stats = memory.stats();
  CHECK(stats.pages == 6 && stats.page_ins == 3 && stats.resident_pages == 3);
  CHECK(stats.read_ahead_pages == 2 && stats.demand_misses == 1);
  CHECK(a.pages()[0].advice.read_mostly && a.pages()[0].advice.read_ahead == 2);
  CHECK(c.pages()[0].location == Location::pool && c.pages()[0].last_access == 0);
  stream.submit(b.fill(7));
  stream.submit(c.fill(9));
  CHECK(stream.synchronize().ok());
  CHECK(memory.stats().dirty_pages == 2 && memory.stats().demand_hits == 2);
  CHECK(stream.submit(d.prefetch(Location::pool)).wait().ok());
  CHECK(a.pages()[0].location == Location::pool);
  CHECK(b.pages()[0].location == Location::backing);
  CHECK(c.pages()[0].location == Location::pool);
  CHECK(memory.stats().writebacks == 1 && memory.stats().dirty_pages == 1);
  CHECK(memory.stats().evictions == 1);
  stream.submit(d.advise({Preference::pool}));
  CHECK(stream.submit(e.fill(11)).wait().ok());
  CHECK(c.pages()[0].location == Location::backing);
  CHECK(d.pages()[0].location == Location::pool);
  CHECK(memory.stats().writebacks == 2);
  stream.submit(e.flush());
  CHECK(stream.synchronize().ok());
  CHECK(e.pages()[0].location == Location::pool && !e.pages()[0].dirty);
  CHECK(memory.stats().writebacks == 3 && memory.stats().dirty_pages == 0);
  stream.submit(e.advise({Preference::backing}));
  stream.submit(e.fill(14));
  CHECK(stream.synchronize().ok());
  CHECK(e.pages()[0].location == Location::backing);
  CHECK(memory.stats().resident_pages == 2);
  CHECK(stream.submit(f.fill(40)).wait().ok());
  CHECK(f.pages().front().dirty && f.pages().front().bytes == 11);
  {
    auto host = memory.slice(5 * page + 2, 1).map(Mode::read_write);
    CHECK(host.read()[0] == 40);
    host.write()[0] = 88;
  }
  CHECK(!f.pages()[0].dirty && f.pages()[0].location == Location::backing);
  CHECK(stream.submit(memory.prefetch(Location::backing)).wait().ok());
  CHECK(context.pool_stats().live_bytes == page);
  CHECK(memory.stats().peak_resident_pages == 3 && memory.stats().resident_pages == 0);
  Bytes expected(memory.size());
  std::fill_n(expected.begin() + page, page, 7);
  std::fill_n(expected.begin() + 2 * page, page, 9);
  std::fill_n(expected.begin() + 4 * page, page, 14);
  std::fill_n(expected.begin() + 5 * page, 11, 40);
  expected[5 * page + 2] = 88;
  check_bytes(memory, expected);
}

void pressure_and_rollback() {
  Options options;
  options.slab_size = page;
  options.memory_limit = 3 * page;
  options.staging_limit = 4 * page;
  Context context(options);
  auto stream = context.stream();
  auto memory = ManagedBuffer::allocate(stream, 4 * page, {page, 3 * page});
  auto a = memory.slice(0, page);
  auto b = memory.slice(page, 3 * page);
  CHECK(stream.submit(a.fill(13)).wait().ok());
  auto output = context.allocate(page);
  auto refused = stream.submit(b.prefetch(Location::pool));
  CHECK(refused.wait().status == Code::out_of_memory);
  stream.reset();
  auto state = memory.stats();
  CHECK(state.page_ins == 1 && state.dirty_pages == 1 && state.evictions == 0);
  CHECK(context.pool_stats().live_bytes == 2 * page);
  auto large = memory.access("large", Mode::read, {{output, Mode::write}},
                             [](Arguments&, Arguments&) {});
  THROWS(Code::out_of_memory, stream.submit(large));
  auto rollback = a.access("reject", Mode::read_write, {{output, Mode::write}},
                           [&](Arguments& args, Arguments& buffers) {
    CHECK(args.read(0)[0] == 13);
    args.write(0)[0] = 19;
    buffers.write(0)[0] = 33;
    THROWS(Code::busy, b.map(Mode::read));
    CHECK(memory.stats().dirty_pages == 1);
    throw Error(Code::malformed_data, "test rejection");
  });
  CHECK(stream.submit(rollback).wait().status == Code::malformed_data);
  stream.reset();
  CHECK(stream.download(output).get() == Bytes(page));
  check_bytes(a, Bytes(page, 13));
  CHECK(stream.retire(output).wait().ok());
  CHECK(stream.submit(b.prefetch(Location::pool)).wait().ok());
  CHECK(memory.stats().resident_pages == 3 && !memory.stats().dirty_pages);
  CHECK(stream.submit(memory.fill(98)).wait().ok());
  CHECK(memory.stats().dirty_pages == 3);
  check_bytes(memory, Bytes(4 * page, 98));
  CHECK(memory.stats().writebacks == 4);
}

void graph_and_threads() {
  Context context;
  auto stream = context.stream();
  auto memory = ManagedBuffer::allocate(stream, page);
  checks::Gate gate;
  auto compute = memory.access("increment", Mode::read_write, {}, [&](Arguments& args, Arguments&) {
    gate.hold();
    auto* data = args.write(0);
    for (std::size_t i = 0; i < args.size(0); ++i) {
      ++data[i];
    }
  });
  auto running = stream.submit(compute);
  gate.wait();
  THROWS(Code::busy, memory.map(Mode::write));
  auto copy_stream = context.stream();
  auto snapshot = context.allocate(page);
  auto download = copy_stream.submit(memory.copy_to(snapshot));
  CHECK(download.profile().hazards == 1);
  gate.open();
  CHECK(running.wait().ok() && download.wait().ok());
  CHECK(copy_stream.download(snapshot).get() == Bytes(page, 1));
  Graph graph;
  graph.add(memory.prefetch(Location::pool));
  graph.add(compute);
  graph.add(memory.copy_to(snapshot));
  graph.add(memory.prefetch(Location::backing));
  THROWS(Code::invalid_argument, graph.instantiate());
  auto executable = graph.instantiate({HazardPolicy::infer});
  CHECK(executable.info().stats.inferred_edges == 3);
  for (int i = 0; i < 8; ++i) {
    executable.launch(stream);
  }
  CHECK(stream.download(snapshot).get() == Bytes(page, 9));
  CHECK(memory.stats().resident_pages == 0);
  check_bytes(memory, Bytes(page, 9));
}

void randomized_residency() {
  Context context;
  auto stream = context.stream();
  constexpr std::size_t size = 11 * page - 57;
  auto memory = ManagedBuffer::allocate(stream, size, {page, 4 * page});
  Bytes expected(size);
  std::minstd_rand rng(429);
  for (int round = 0; round < 640; ++round) {
    std::size_t start = rng() % size;
    std::size_t length = 1 + rng() % (size - start);
    auto view = memory.slice(start, length);
    auto begin = expected.begin() + start;
    auto end = begin + length;
    switch (rng() % 7) {
    case 0: {
      auto mapped = view.map(Mode::read_write);
      CHECK(std::equal(begin, end, mapped.read()));
      std::generate(begin, end, [&] { return rng(); });
      std::copy(begin, end, mapped.write());
      break;
    }
    case 1: {
      const std::uint8_t value = rng();
      CHECK(stream.submit(view.fill(value)).wait().ok());
      std::fill(begin, end, value);
      break;
    }
    case 2: {
      auto source = context.allocate(length);
      std::generate(begin, end, [&] { return rng(); });
      stream.upload(source, expected.data() + start, length);
      CHECK(stream.submit(view.copy_from(source)).wait().ok());
      break;
    }
    case 3: {
      auto destination = context.allocate(length);
      stream.submit(view.copy_to(destination));
      CHECK(stream.download(destination).get() == Bytes(begin, end));
      break;
    }
    case 4: {
      auto preferred = static_cast<Preference>(rng() % 3);
      auto extra = preferred == Preference::backing ? 0 : rng() % 4;
      CHECK(stream.submit(view.advise({preferred, rng() % 2 == 1, extra})).wait().ok());
      break;
    }
    case 5: {
      auto target = view.pages().size() > 4 || rng() % 2 ? Location::backing : Location::pool;
      CHECK(stream.submit(view.prefetch(target)).wait().ok());
      break;
    }
    default:
      CHECK(stream.submit(view.flush()).wait().ok());
      break;
    }
    auto stats = memory.stats();
    auto pages = memory.pages();
    std::size_t resident = 0;
    std::size_t dirty = 0;
    for (const auto& item : pages) {
      resident += item.location == Location::pool;
      dirty += item.dirty;
      CHECK(!item.dirty || item.location == Location::pool);
    }
    CHECK(resident <= 4 && resident == stats.resident_pages);
    CHECK(dirty == stats.dirty_pages && stats.page_ins == resident + stats.evictions);
  }
  check_bytes(memory, expected);
}

} // namespace

int main() {
  lifetime_and_bounds();
  page_policy();
  pressure_and_rollback();
  graph_and_threads();
  randomized_residency();
  std::puts("runtime_b2 managed memory: PASS");
}
