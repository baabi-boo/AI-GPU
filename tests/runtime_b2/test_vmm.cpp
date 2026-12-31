// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"
#include <aigpu/graph.hpp>
#include <aigpu/vmm.hpp>

#include <algorithm>
#include <array>
#include <cstring>
#include <numeric>
#include <random>
#include <thread>

using namespace aigpu::b2;
using namespace std::chrono_literals;

namespace {

constexpr std::size_t page = 4096;
using Bytes = std::vector<std::uint8_t>;

void rejected(const Stream& stream, Command command, Code expected) {
  const auto ticket = stream.submit(std::move(command));
  auto completion = ticket.wait();
  CHECK(completion.status == expected && completion.cause == expected);
  CHECK(completion.origin == ticket.id());
  stream.reset();
}

Bytes read(const Context& context, const Stream& stream, const VirtualSpace& space,
           VirtualRange range) {
  auto output = context.allocate(range.size());
  CHECK(stream.submit(space.copy(output, range)).wait().ok());
  return stream.download(output).get();
}

void placement() {
  Context context;
  auto stream = context.stream();
  SpaceOptions settings;
  settings.base = 4 * page;
  settings.bytes = 15 * page;
  VirtualSpace space(stream, settings);
  CHECK(space.options().page_size == page);
  auto first = space.reserve(2 * page, {2 * page, 1, 2});
  CHECK(first.active() && first.address() == 6 * page);
  CHECK(first.size() == 2 * page && first.reservation_id() == 1);
  auto second = space.reserve(page);
  CHECK(second.address() == settings.base);
  auto third = space.reserve(3 * page, {0, 0, 1, 15 * page});
  CHECK(third.address() == 15 * page);
  THROWS(Code::busy, space.reserve(page, {0, 0, 0, 5 * page}));
  THROWS(Code::busy, space.reserve(page, {0, 0, 0, 9 * page}));
  THROWS(Code::busy, space.reserve(page, {0, 0, 0, 7 * page}));
  THROWS(Code::busy, space.reserve(2 * page, {0, 0, 1, 13 * page}));
  THROWS(Code::out_of_range, space.reserve(page, {0, 0, 0, 19 * page}));
  THROWS(Code::out_of_range, space.reserve(page, {0, 1, 0, 4 * page}));
  THROWS(Code::invalid_argument, space.reserve(page, {0, 0, 0, 100}));
  THROWS(Code::invalid_argument, space.reserve(page, {32, 0, 0, 0}));
  THROWS(Code::invalid_argument, space.reserve(page, {3 * page, 0, 0, 0}));
  THROWS(Code::out_of_range, space.reserve(page, {0, SIZE_MAX, 0, 0}));
  THROWS(Code::invalid_argument, space.reserve(1));
  THROWS(Code::invalid_argument, space.allocate(0));
  THROWS(Code::out_of_memory, space.reserve(6 * page));
  auto fourth = space.reserve(5 * page);
  CHECK(fourth.address() == 10 * page);
  THROWS(Code::out_of_memory, space.reserve(page));
  CHECK(space.stats().reservations == 4 && space.stats().reserved_bytes == 11 * page);
  CHECK(space.stats().guard_bytes == 4 * page && context.pool_stats().live_bytes == 0);
  auto middle = first.slice(3, 19);
  CHECK(middle.address() == first.address() + 3 && middle.overlaps(first));
  CHECK(!middle.overlaps(first.slice(22, 8)) && !middle.overlaps(second));
  THROWS(Code::out_of_range, first.slice(1, SIZE_MAX));
  THROWS(Code::invalid_argument, space.release(middle));
  THROWS(Code::invalid_argument, space.release(first, static_cast<ReleaseMode>(7)));
  THROWS(Code::invalid_handle, space.release({}));
  THROWS(Code::invalid_handle, VirtualRange{}.slice(0, 1));
  auto stale = space.fill(first, 1);
  auto release = space.release(first);
  CHECK(stream.submit(release).wait().ok());
  CHECK(!first.active() && !middle.active());
  THROWS(Code::retired, space.inspect(first));
  THROWS(Code::retired, first.slice(0, 1));
  auto next = space.reserve(2 * page, {0, 0, 0, 6 * page});
  CHECK(next.address() == first.address() && next.reservation_id() != first.reservation_id());
  CHECK(!next.overlaps(first));
  CHECK(stream.submit(space.commit(next)).wait().ok());
  CHECK(stream.submit(space.fill(next, 2)).wait().ok());
  rejected(stream, stale, Code::retired);
  rejected(stream, release, Code::retired);
  CHECK(next.active() && read(context, stream, space, next) == Bytes(2 * page, 2));
  auto faults = space.take_faults();
  CHECK(faults.size() == 1 && faults.front().cause == Code::retired);
  CHECK(faults.front().reservation_id == first.reservation_id());
  rejected(stream, space.release(next), Code::busy);
  CHECK(stream.submit(space.release(next, ReleaseMode::discard_mappings)).wait().ok());
  for (auto& range : {second, third, fourth}) {
    CHECK(stream.submit(space.release(range)).wait().ok());
  }
  CHECK(space.stats().peak_reserved_bytes == 11 * page);
  CHECK(space.stats().peak_mapped_bytes == 2 * page);
  CHECK(space.stats().reservations == 0 && space.stats().guard_bytes == 0);
  CHECK(context.pool_stats().live_bytes == 0);
}

void invalid_options() {
  Context context;
  auto stream = context.stream();
  THROWS(Code::invalid_handle, VirtualSpace(Stream{}));
  THROWS(Code::invalid_argument, VirtualSpace(stream, {0, page, page}));
  THROWS(Code::invalid_argument, VirtualSpace(stream, {1, page, page}));
  THROWS(Code::invalid_argument, VirtualSpace(stream, {page, 0, page}));
  THROWS(Code::invalid_argument, VirtualSpace(stream, {page, page, 32}));
  THROWS(Code::invalid_argument, VirtualSpace(stream, {page, page, 500}));
  THROWS(Code::out_of_range, VirtualSpace(stream, {SIZE_MAX - page + 1, page, page}));
  THROWS(Code::invalid_argument, VirtualSpace(stream, {page, page, page, 0}));
  THROWS(Code::invalid_argument, VirtualSpace(stream, {page, page, page, 1, 0}));
  THROWS(Code::invalid_argument, VirtualSpace(stream, {page, page, page, 1, 1, SIZE_MAX}));
  VirtualSpace space(stream, {page, page * 32, page, 1});
  auto virtual_memory = space.reserve(3 * page);
  auto backing = space.allocate(4 * page);
  THROWS(Code::out_of_memory, space.reserve(page));
  THROWS(Code::invalid_argument, space.edit({}));
  THROWS(Code::invalid_argument, space.protect(virtual_memory, static_cast<Permission>(99)));
  THROWS(Code::invalid_argument, space.unmap(virtual_memory.slice(1, page)));
  THROWS(Code::invalid_argument, space.unmap(virtual_memory.slice(0, 5)));
  THROWS(Code::invalid_argument, space.map(virtual_memory, backing));
  THROWS(Code::invalid_argument, space.map(virtual_memory, backing.slice(1, 3 * page)));
  THROWS(Code::invalid_handle, space.map(virtual_memory, {}));
  THROWS(Code::invalid_argument, space.edit({{MappingAction::unmap, virtual_memory, Permission::read, {}}}));
  THROWS(Code::invalid_argument, space.edit({{MappingAction::commit, virtual_memory, Permission::read, backing}}));
  THROWS(Code::invalid_argument, space.edit({{static_cast<MappingAction>(99), virtual_memory, Permission::read, {}}}));
  THROWS(Code::invalid_argument, space.access("test", {{virtual_memory, Mode::read}}, {}, {}));
  THROWS(Code::invalid_argument, space.access("test", {}, {}, [](Arguments&, Arguments&) {}));
  THROWS(Code::invalid_argument, space.access("test", {{virtual_memory, static_cast<Mode>(9)}}, {},
                                               [](Arguments&, Arguments&) {}));
  THROWS(Code::invalid_argument, space.copy(virtual_memory, virtual_memory.slice(0, 1)));
  VirtualSpace same_context(stream);
  auto other = same_context.reserve(4 * page);
  THROWS(Code::wrong_context, same_context.map(other, backing));
  THROWS(Code::wrong_context, space.commit(other));
  THROWS(Code::wrong_context, same_context.fill(virtual_memory, 0));
  Context foreign;
  auto command = space.fill(virtual_memory, 1);
  THROWS(Code::wrong_context, foreign.stream().submit(command));
  Capture capture(foreign.stream());
  THROWS(Code::wrong_context, capture.submit(foreign.stream(), command));
  Graph graph;
  graph.add(command);
  graph.add(Command::fill(foreign.allocate(1), 1));
  THROWS(Code::wrong_context, graph.instantiate());
  context.close();
  THROWS(Code::closed, space.reserve(page));
  THROWS(Code::closed, space.allocate(page));
}

void mapping_edits() {
  Context context;
  auto stream = context.stream();
  VirtualSpace space(stream, {page, page * 24, page, 32, 4, 2});
  auto range = space.reserve(6 * page);
  auto other = space.reserve(4 * page);
  auto memory = space.allocate(6 * page);
  auto first = range.slice(0, 2 * page);
  auto last = range.slice(2 * page, 4 * page);
  auto left = memory.slice(0, 2 * page);
  auto right = memory.slice(2 * page, 4 * page);
  CHECK(right.offset() == 2 * page && right.size() == last.size());
  CHECK(right.allocation_id() == left.allocation_id());
  CHECK(space.inspect(first).front().allocation_id == 0);
  auto initial = space.edit({MappingEdit::map(last, right), MappingEdit::map(first, left)});
  CHECK(stream.submit(initial).wait().ok());
  auto info = space.inspect(range.slice(3, 6 * page - 7));
  CHECK(info.size() == 1 && info[0].address == range.address() + 3);
  CHECK(info[0].bytes == 6 * page - 7 && info[0].physical_offset == 3);
  CHECK(info[0].allocation_id == memory.allocation_id());
  CHECK(stream.submit(space.fill(range, 7)).wait().ok());
  rejected(stream, initial, Code::busy);
  auto middle = range.slice(page, 2 * page);
  CHECK(stream.submit(space.protect(middle, Permission::read)).wait().ok());
  info = space.inspect(range);
  CHECK(info.size() == 3 && info[1].bytes == 2 * page);
  CHECK(info[1].physical_offset == page && info[1].permission == Permission::read);
  auto clipped = space.inspect(range.slice(page - 7, 9));
  CHECK(clipped.size() == 2 && clipped[0].bytes == 7 && clipped[1].bytes == 2);
  CHECK(clipped[1].physical_offset == page);
  rejected(stream, space.fill(first, 9), Code::access_denied);
  CHECK(read(context, stream, space, range) == Bytes(6 * page, 7));
  CHECK(stream.submit(space.protect(middle, Permission::read_write)).wait().ok());
  CHECK(space.stats().mappings == 1);
  auto hole = range.slice(3 * page, page);
  CHECK(stream.submit(space.unmap(hole)).wait().ok());
  info = space.inspect(range);
  CHECK(info.size() == 3 && info[1].allocation_id == 0 && info[1].bytes == page);
  CHECK(space.stats().mapped_bytes == 5 * page);
  rejected(stream, space.fill(range, 4), Code::unmapped);
  rejected(stream, space.unmap(range), Code::unmapped);
  rejected(stream, space.protect(range, Permission::none), Code::unmapped);
  auto rollback = space.edit({
    MappingEdit::unmap(first), MappingEdit::commit(other), MappingEdit::unmap(hole)
  });
  rejected(stream, rollback, Code::unmapped);
  CHECK(space.stats().mapped_bytes == 5 * page);
  CHECK(context.pool_stats().live_bytes == memory.size());
  CHECK(read(context, stream, space, first) == Bytes(first.size(), 7));
  CHECK(stream.submit(space.map(hole, memory.slice(3 * page, page), Permission::none)).wait().ok());
  CHECK(space.stats().mappings == 3);
  auto output = context.allocate(range.size());
  stream.fill(output, 123);
  rejected(stream, space.copy(output, range), Code::access_denied);
  CHECK(stream.download(output).get() == Bytes(range.size(), 123));
  auto faults = space.take_faults();
  CHECK(faults.size() == 2 && faults[0].sequence == 2 && faults[1].sequence == 3);
  CHECK(faults[0].cause == Code::unmapped && faults[0].mode == Mode::write);
  CHECK(faults[0].address == hole.address() && faults[1].address == hole.address());
  CHECK(faults[1].cause == Code::access_denied && faults[1].mode == Mode::read);
  CHECK(space.stats().dropped_faults == 1 && space.take_faults().empty());
  auto block = range.slice(page, page);
  rejected(stream, space.protect(block, Permission::write), Code::out_of_memory);
  CHECK(space.stats().mappings == 3 && space.inspect(block)[0].permission == Permission::read_write);
  auto merged = space.edit({
    MappingEdit::protect(block, Permission::write), MappingEdit::protect(hole, Permission::read_write)
  });
  CHECK(stream.submit(merged).wait().ok());
  CHECK(space.stats().mappings == 3);
  CHECK(stream.submit(space.fill(block, 88)).wait().ok());
  rejected(stream, space.copy(output, range), Code::access_denied);
  CHECK(stream.submit(space.unmap(range)).wait().ok());
  CHECK(space.stats().mappings == 0);
  CHECK(stream.submit(space.map(range, memory, Permission::read)).wait().ok());
  auto expected = Bytes(6 * page, 7);
  std::fill(expected.begin() + page, expected.begin() + 2 * page, 88);
  CHECK(read(context, stream, space, range) == expected);
}

void transaction_and_alias() {
  Context context;
  auto stream = context.stream();
  VirtualSpace space(stream);
  auto physical = space.allocate(2 * page);
  auto a = space.reserve(2 * page);
  auto b = space.reserve(2 * page);
  stream.submit(space.map(a, physical));
  stream.submit(space.map(b, physical));
  Bytes input(a.size());
  std::iota(input.begin(), input.end(), 0);
  auto source = context.allocate(a.size());
  stream.upload(source, input.data(), input.size());
  stream.submit(space.copy(a, source));
  auto target = context.allocate(a.size());
  stream.fill(target, 19);
  auto command = space.access("rollback", {{b, Mode::read_write}}, {{target, Mode::write}},
                              [&](Arguments& memory, Arguments& buffers) {
    CHECK(memory.count() == 1 && memory.mode(0) == Mode::read_write);
    CHECK(memory.size(0) == a.size() && buffers.size(0) == a.size());
    CHECK(space.inspect(b).size() == 1);
    std::memset(memory.write(0), 0, memory.size(0));
    std::memset(buffers.write(0), 1, buffers.size(0));
    throw Error(Code::backend_error, "no commit");
  });
  rejected(stream, command, Code::backend_error);
  CHECK(stream.download(target).get() == Bytes(target.size(), 19));
  CHECK(read(context, stream, space, a) == input);
  CHECK(read(context, stream, space, b) == input);
  auto overlap = space.access("conflict", {{a, Mode::write}, {b, Mode::read}}, {},
                              [](Arguments&, Arguments&) { CHECK(false); });
  rejected(stream, overlap, Code::invalid_argument);
  auto copied = space.copy(a.slice(5, a.size() - 5), b.slice(0, a.size() - 5));
  CHECK(stream.submit(copied).wait().ok());
  std::memmove(input.data() + 5, input.data(), input.size() - 5);
  CHECK(read(context, stream, space, b) == input);
  auto modify = space.access("transform", {{a, Mode::read_write}}, {{target, Mode::write}},
                             [](Arguments& memory, Arguments& buffers) {
    auto* p = memory.write(0);
    auto* q = buffers.write(0);
    for (std::size_t i = 0; i < memory.size(0); ++i) {
      q[i] = p[i]++;
    }
  });
  auto completed = stream.submit(modify);
  CHECK(completed.wait().ok());
  CHECK(completed.profile().bytes_read == input.size());
  CHECK(completed.profile().bytes_written == input.size() * 2);
  CHECK(stream.download(target).get() == input);
  for (auto& byte : input) {
    ++byte;
  }
  CHECK(read(context, stream, space, b) == input);
  stream.submit(space.unmap(b));
  auto first_page = physical.slice(0, page);
  stream.submit(space.map(b.slice(0, page), first_page));
  stream.submit(space.map(b.slice(page, page), first_page));
  rejected(stream, space.fill(b, 0), Code::invalid_argument);
  auto repeated = read(context, stream, space, b);
  for (std::size_t i = 0; i < repeated.size(); ++i) {
    CHECK(repeated[i] == input[i % page]);
  }
  CHECK(read(context, stream, space, a) == input);
}

void asynchronous_access() {
  Options options;
  options.workers = 4;
  Context context(options);
  auto primary = context.stream();
  auto secondary = context.stream();
  auto producer = context.stream();
  VirtualSpace space(primary);
  auto range = space.reserve(page);
  CHECK(primary.submit(space.commit(range)).wait().ok());
  checks::Gate gate;
  auto read_command = space.access("observer", {{range, Mode::read}}, {},
                                   [&](Arguments& args, Arguments&) {
    CHECK(args.read(0)[0] == 0);
    gate.hold();
    CHECK(args.read(0)[0] == 0);
  });
  auto a = primary.submit(read_command);
  auto b = secondary.submit(read_command);
  gate.wait(2);
  auto pending = producer.submit(space.fill(range, 5));
  CHECK(pending.profile().hazards == 2);
  CHECK(pending.wait_for(1ms).status == Code::timeout);
  auto unmap = producer.submit(space.unmap(range));
  CHECK(unmap.cancel());
  gate.open();
  CHECK(a.wait().ok() && b.wait().ok() && pending.wait().ok());
  CHECK(unmap.wait().status == Code::cancelled);
  CHECK(read(context, primary, space, range) == Bytes(page, 5));
  producer.reset();
  CHECK(producer.submit(space.unmap(range)).wait().ok());
  CHECK(context.pool_stats().live_bytes == 0);
  checks::Gate blocker;
  primary.submit(Command::host("block", {}, [&](Arguments&) { blocker.hold(); }));
  blocker.wait();
  auto commit = primary.submit(space.commit(range));
  CHECK(context.pool_stats().live_bytes == 0);
  auto update = primary.submit(space.fill(range, 14));
  auto output = context.allocate(page);
  auto copy = primary.submit(space.copy(output, range));
  auto bytes = primary.download(output);
  auto release = primary.submit(space.release(range, ReleaseMode::discard_mappings));
  std::thread closing([&] { context.close(); });
  for (;;) {
    try {
      context.stream();
    } catch (const Error& failure) {
      CHECK(failure.code() == Code::closed);
      break;
    }
    std::this_thread::yield();
  }
  blocker.open();
  closing.join();
  CHECK(commit.wait().ok() && update.wait().ok() && copy.wait().ok());
  CHECK(bytes.get() == Bytes(page, 14));
  CHECK(release.wait().ok() && !range.active());
}

void graph_lifecycle() {
  Context context;
  auto stream = context.stream();
  VirtualSpace space(stream);
  auto range = space.reserve(4 * page);
  auto output = context.allocate(range.size());
  Graph graph;
  graph.add(space.commit(range));
  auto fill = graph.add(space.fill(range, 42));
  graph.add(space.copy(output, range));
  graph.add(space.unmap(range));
  THROWS(Code::invalid_argument, graph.instantiate());
  auto executable = graph.instantiate({HazardPolicy::infer});
  auto stats = executable.info().stats;
  CHECK(stats.inferred_edges == 3 && stats.max_staging_bytes == 8 * page);
  CHECK(stats.read_bytes == 4 * page && stats.written_bytes == 8 * page);
  CHECK(stats.distinct_bytes == 4 * page);
  CHECK(executable.launch(stream).wait().ok());
  CHECK(stream.download(output).get() == Bytes(4 * page, 42));
  CHECK(space.stats().mappings == 0);
  CHECK(context.pool_stats().live_buffers == 1);
  THROWS(Code::invalid_argument, executable.update(1, {{fill, space.fill(range.slice(0, page), 11)}}));
  VirtualSpace other(stream);
  auto foreign = other.reserve(range.size());
  THROWS(Code::wrong_context, executable.update(1, {{fill, other.fill(foreign, 9)}}));
  CHECK(executable.update(1, {{fill, space.fill(range, 17)}}) == 2);
  for (int i = 0; i < 10; ++i) {
    executable.launch(stream);
  }
  CHECK(stream.download(output).get() == Bytes(4 * page, 17));
  CHECK(space.stats().successful_edits == 22);
  CHECK(context.pool_stats().live_buffers == 1);
  CHECK(stream.submit(space.release(range)).wait().ok());
  CHECK(executable.launch(stream).wait().cause == Code::retired);
}

void budget_rollback() {
  Options options;
  options.memory_limit = 2 * page;
  options.slab_size = page;
  options.staging_limit = page;
  Context context(options);
  auto stream = context.stream();
  VirtualSpace space(stream);
  auto first = space.reserve(page);
  auto middle = space.reserve(page);
  auto big = space.reserve(2 * page);
  CHECK(stream.submit(space.commit(first)).wait().ok());
  CHECK(stream.submit(space.fill(first, 33)).wait().ok());
  auto failed = space.edit({MappingEdit::protect(first, Permission::none),
                            MappingEdit::commit(middle), MappingEdit::commit(big)});
  rejected(stream, failed, Code::out_of_memory);
  CHECK(space.inspect(first).front().permission == Permission::read_write);
  CHECK(space.inspect(middle).front().allocation_id == 0);
  CHECK(space.stats().mapped_bytes == page && context.pool_stats().live_bytes == page);
  THROWS(Code::out_of_memory, stream.submit(space.fill(big, 0)));
  THROWS(Code::out_of_memory, stream.submit(space.copy(first, middle)));
  CHECK(stream.submit(space.unmap(first)).wait().ok());
  CHECK(stream.submit(space.commit(big)).wait().ok());
}

void random_pages() {
  constexpr std::size_t count = 18;
  Context context;
  auto stream = context.stream();
  VirtualSpace space(stream);
  auto range = space.reserve(count * page);
  auto memory = space.allocate(count * page);
  std::array<bool, count> mapped{};
  std::array<Permission, count> permissions{};
  std::array<std::uint8_t, count> values{};
  std::minstd_rand rng(521);
  for (int iteration = 0; iteration < 900; ++iteration) {
    std::size_t begin = rng() % count;
    std::size_t length = 1 + rng() % (count - begin);
    auto pages = range.slice(begin * page, length * page);
    auto first = mapped.begin() + begin;
    auto last = first + length;
    auto permission = static_cast<Permission>(rng() % 4);
    bool empty = std::none_of(first, last, [](bool bit) { return bit; });
    bool full = std::all_of(first, last, [](bool bit) { return bit; });
    auto action = rng() % 4;
    if (action == 0) {
      auto command = space.map(pages, memory.slice(begin * page, length * page), permission);
      if (empty) {
        CHECK(stream.submit(command).wait().ok());
        std::fill(first, last, true);
        std::fill_n(permissions.begin() + begin, length, permission);
      } else {
        rejected(stream, command, Code::busy);
      }
    } else if (action == 1) {
      if (full) {
        CHECK(stream.submit(space.unmap(pages)).wait().ok());
        std::fill(first, last, false);
      } else {
        rejected(stream, space.unmap(pages), Code::unmapped);
      }
    } else if (action == 2) {
      if (full) {
        CHECK(stream.submit(space.protect(pages, permission)).wait().ok());
        std::fill_n(permissions.begin() + begin, length, permission);
      } else {
        rejected(stream, space.protect(pages, permission), Code::unmapped);
      }
    } else {
      Code expected = Code::success;
      for (std::size_t i = begin; i < begin + length; ++i) {
        if (!mapped[i]) {
          expected = Code::unmapped;
          break;
        }
        if (permissions[i] == Permission::none || permissions[i] == Permission::read) {
          expected = Code::access_denied;
          break;
        }
      }
      std::uint8_t value = rng();
      if (expected == Code::success) {
        CHECK(stream.submit(space.fill(pages, value)).wait().ok());
        std::fill_n(values.begin() + begin, length, value);
      } else {
        rejected(stream, space.fill(pages, value), expected);
      }
    }
    auto runs = space.inspect(range);
    std::size_t cursor = 0;
    std::size_t expected_runs = 0;
    std::size_t expected_bytes = 0;
    for (const auto& run : runs) {
      CHECK(run.address == range.address() + cursor * page && run.bytes % page == 0);
      CHECK(run.bytes > 0);
      if (run.allocation_id) {
        ++expected_runs;
        expected_bytes += run.bytes;
        CHECK(run.allocation_id == memory.allocation_id() && run.physical_offset == cursor * page);
      }
      for (std::size_t i = 0; i < run.bytes / page; ++i) {
        CHECK(cursor < count && mapped[cursor] == (run.allocation_id != 0));
        CHECK(run.permission == (mapped[cursor] ? permissions[cursor] : Permission::none));
        ++cursor;
      }
    }
    CHECK(cursor == count);
    CHECK(space.stats().mapped_bytes == expected_bytes && space.stats().mappings == expected_runs);
  }
  auto alias = space.reserve(count * page);
  CHECK(stream.submit(space.map(alias, memory)).wait().ok());
  auto bytes = read(context, stream, space, alias);
  for (std::size_t i = 0; i < bytes.size(); ++i) {
    CHECK(bytes[i] == values[i / page]);
  }
}

} // namespace

int main() {
  placement();
  invalid_options();
  mapping_edits();
  transaction_and_alias();
  asynchronous_access();
  graph_lifecycle();
  budget_rollback();
  random_pages();
  std::puts("runtime_b2 virtual memory: PASS");
}
