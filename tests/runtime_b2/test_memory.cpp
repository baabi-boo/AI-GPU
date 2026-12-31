// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"

#include <atomic>
#include <array>
#include <cstring>
#include <limits>
#include <random>
#include <thread>

using namespace std::chrono_literals;
using namespace aigpu::b2;

static void sizes_and_permissions() {
  Options options;
  options.slab_size = 333;
  THROWS(Code::invalid_argument, Context(options));
  options.slab_size = 1024;
  options.memory_limit = 1023;
  THROWS(Code::invalid_argument, Context(options));
  options.memory_limit = 4096;
  Context context(options);
  Context other;
  auto stream = context.stream();
  Buffer missing;
  CHECK(!missing.active() && !missing.allocation_id() && !missing.size() && !missing.offset());
  CHECK(!context.owns(missing));
  THROWS(Code::invalid_handle, missing.slice(0, 1));
  THROWS(Code::invalid_argument, context.allocate(0));
  THROWS(Code::out_of_range, context.allocate(std::numeric_limits<std::size_t>::max()));
  THROWS(Code::out_of_memory, context.allocate(4097));
  auto buffer = context.allocate(257);
  auto tail = buffer.slice(1, 256);
  auto part = tail.slice(253, 2);
  CHECK(context.owns(part) && !other.owns(tail));
  CHECK(part.allocation_id() == buffer.allocation_id());
  CHECK(part.size() == 2 && part.offset() == 254);
  CHECK(tail.offset() == 1 && tail.size() == 256);
  CHECK(buffer.contains(tail) && tail.contains(part) && !part.contains(tail));
  CHECK(tail.overlaps(buffer) && !tail.overlaps(buffer.slice(0, 1)));
  CHECK(!tail.overlaps(missing) && !missing.contains(tail));
  CHECK(!buffer.overlaps(other.allocate(257)));
  THROWS(Code::out_of_range, part.slice(1, 2));
  THROWS(Code::out_of_range, part.slice(3, 1));
  THROWS(Code::out_of_range, part.slice(1, std::numeric_limits<std::size_t>::max()));
  THROWS(Code::out_of_range, part.slice(std::numeric_limits<std::size_t>::max(), 1));
  THROWS(Code::invalid_argument, part.slice(0, 0));
  THROWS(Code::invalid_argument, stream.retire(part));
  THROWS(Code::invalid_handle, stream.retire(missing));
  THROWS(Code::wrong_context, stream.fill(other.allocate(257), 0));
  THROWS(Code::invalid_argument, stream.copy(tail, part));
  THROWS(Code::invalid_argument, stream.copy(tail, buffer.slice(0, 256)));
  THROWS(Code::invalid_handle, stream.copy(missing, missing));
  THROWS(Code::invalid_argument, stream.upload(part, nullptr, 2));
  THROWS(Code::invalid_argument, stream.upload(part, &options, 1));
  THROWS(Code::invalid_argument, Command::fill(part, nullptr, 2));
  THROWS(Code::invalid_argument, Command::fill(part, &options, 0));
  THROWS(Code::invalid_argument, Command::fill(part, &options, 3));
  THROWS(Code::invalid_argument, Command::fill(part, &options, 4));
  THROWS(Code::invalid_argument, Command::fill(part, &options, 256));
  THROWS(Code::invalid_argument, Command::host("bad", {{part, static_cast<Mode>(33)}},
                                                [](Arguments&) {}));
  THROWS(Code::out_of_range, Command::host("many", std::vector<Use>(1025, {part, Mode::read}),
                                            [](Arguments&) {}));
  auto permissions = Command::host("permissions", {{tail, Mode::read}, {part, Mode::read}},
                                    [](Arguments& args) {
    CHECK(args.count() == 2 && args.mode(0) == Mode::read && args.size(1) == 2);
    THROWS(Code::out_of_range, args.write(2));
    THROWS(Code::invalid_argument, args.write(1));
    CHECK(!args.read(1)[1]);
  });
  CHECK(permissions.kind() == Kind::host && permissions.uses().size() == 2);
  CHECK(permissions.label() == "permissions");
  CHECK(stream.submit(permissions).wait().ok());
  auto denied = stream.submit(Command::host("denied", {{part, Mode::write}}, [](Arguments& args) {
    args.write(0)[0] = 91;
    args.read(0);
  }));
  CHECK(denied.wait().status == Code::invalid_argument);
  CHECK(context.stream().download(part).get() == std::vector<std::uint8_t>(2));
}

static void pool_reuse() {
  Options options;
  options.memory_limit = 2048;
  options.slab_size = 1024;
  options.cache_limit = 1024;
  Context context(options);
  auto stream = context.stream();
  auto a = context.allocate(31);
  auto b = context.allocate(256);
  auto c = context.allocate(26);
  auto d = context.allocate(19);
  CHECK(context.pool_stats().slab_allocations == 1);
  CHECK(context.pool_stats().live_bytes == 332);
  CHECK(context.pool_stats().reserved_bytes == 1024);
  CHECK(stream.fill(b, 255).wait().ok());
  CHECK(stream.fill(c, 255).wait().ok());
  CHECK(stream.retire(c).wait().ok());
  CHECK(stream.retire(b).wait().ok());
  CHECK(!b.active() && !c.active());
  THROWS(Code::retired, b.slice(0, 1));
  auto merged = context.allocate(512);
  CHECK(context.pool_stats().slab_allocations == 1);
  CHECK(context.pool_stats().reused_buffers == 4);
  CHECK(stream.download(merged).get() == std::vector<std::uint8_t>(512));
  CHECK(merged.allocation_id() > d.allocation_id());
  THROWS(Code::retired, stream.retire(c));
  auto full = context.allocate(1024);
  THROWS(Code::out_of_memory, context.allocate(1));
  full = {};
  const auto state = context.pool_stats();
  CHECK(state.live_buffers == 3 && state.live_bytes == 562 && state.idle_bytes == 1024);
  CHECK(state.peak_live_bytes == 1586 && state.peak_reserved_bytes == 2048);
  CHECK(context.trim(1024) == 0);
  CHECK(context.trim() == 1024);
  CHECK(context.pool_stats().slab_evictions == 1);
  a = {};
  d = {};
  merged = {};
  CHECK(context.pool_stats().live_buffers == 0);
  auto large = context.allocate(1300);
  CHECK(context.pool_stats().reserved_bytes == 1536);
  CHECK(context.pool_stats().slab_evictions == 2);
  auto rest = context.allocate(512);
  CHECK(context.pool_stats().reserved_bytes == 2048);
  large = {};
  CHECK(context.pool_stats().reserved_bytes == 512);
  rest = {};
  CHECK(context.trim() == 512);
  CHECK(context.pool_stats().reserved_bytes == 0);
}

static void snapshots_and_patterns() {
  Context context;
  auto stream = context.stream();
  auto buffer = context.allocate(80);
  std::array<std::uint8_t, 16> pattern{};
  for (std::uint8_t i = 0; i < pattern.size(); ++i) {
    pattern[i] = i + 1;
  }
  auto fill = Command::fill(buffer, pattern.data(), pattern.size());
  auto upload = Command::upload(buffer.slice(31, 16), pattern.data(), pattern.size());
  pattern.fill(77);
  CHECK(stream.submit(fill).wait().ok());
  auto previous = stream.download(buffer);
  CHECK(stream.submit(upload).wait().ok());
  auto first_snapshot = previous.get();
  for (std::size_t i = 0; i < first_snapshot.size(); ++i) {
    CHECK(first_snapshot[i] == i % 16 + 1);
  }
  auto second_copy = previous;
  CHECK(std::move(previous).get() == first_snapshot);
  CHECK(second_copy.get() == first_snapshot);
  auto copied = stream.copy(buffer.slice(0, 16), buffer.slice(31, 16));
  CHECK(copied.wait().ok());
  CHECK(copied.profile().bytes_read == 16 && copied.profile().bytes_written == 16);
  auto snapshot = stream.download(buffer).get();
  for (std::size_t i = 0; i < snapshot.size(); ++i) {
    auto index = i >= 31 && i < 47 ? i - 31 : i;
    CHECK(snapshot[i] == index % 16 + 1);
  }
}

static void ordered_retirement() {
  Options options;
  options.memory_limit = 512;
  options.slab_size = 512;
  options.cache_limit = 0;
  Context context(options);
  auto owner = context.stream();
  auto reader = context.stream(Priority::low);
  auto closer = context.stream(Priority::high);
  auto storage = context.allocate(512);
  auto last_byte = storage.slice(511, 1);
  auto stale = Command::fill(last_byte, 88);
  checks::Gate gate;
  auto first = owner.submit(Command::host("hold write", {{storage, Mode::write}},
                                          [&](Arguments& args) {
    args.write(0)[511] = 123;
    gate.hold();
  }));
  gate.wait();
  auto read = reader.download(last_byte);
  auto retired = closer.retire(storage);
  CHECK(!retired.cancel());
  CHECK(!storage.active() && !last_byte.active());
  CHECK(retired.profile().hazards == 2);
  THROWS(Code::retired, owner.submit(stale));
  THROWS(Code::retired, owner.fill(storage, 42));
  THROWS(Code::out_of_memory, context.allocate(1));
  gate.open();
  CHECK(first.wait().ok());
  CHECK(retired.wait().ok());
  CHECK(read.get().at(0) == 123);
  CHECK(context.pool_stats().live_buffers == 0);
  CHECK(context.pool_stats().reserved_bytes == 0);
  auto next = context.allocate(512);
  auto failure = owner.submit(Command::host("error", {}, [](Arguments&) {
    throw std::runtime_error("stop");
  }));
  auto cleanup = owner.retire(next);
  CHECK(cleanup.wait().origin == failure.id());
  CHECK(cleanup.wait().status == Code::dependency_failed);
  CHECK(cleanup.profile().start_ns > 0);
  CHECK(!next.active() && context.pool_stats().live_buffers == 0);
}

static void concurrent_retire() {
  Context context;
  auto allocation = context.allocate(512);
  std::array<std::thread, 12> callers;
  std::atomic<int> accepted{0};
  std::atomic<int> rejected{0};
  for (auto& thread : callers) {
    thread = std::thread([&] {
      try {
        CHECK(context.stream().retire(allocation).wait().ok());
        ++accepted;
      } catch (const Error& error) {
        CHECK(error.code() == Code::retired);
        ++rejected;
      }
    });
  }
  for (auto& thread : callers) {
    thread.join();
  }
  CHECK(accepted == 1 && rejected == 11);
  CHECK(context.pool_stats().live_buffers == 0);
}

static void stress_pool() {
  Options options;
  options.memory_limit = 65536;
  options.slab_size = 4096;
  options.cache_limit = 8192;
  Context context(options);
  std::array<std::thread, 4> clients;
  for (std::size_t id = 0; id < clients.size(); ++id) {
    clients[id] = std::thread([&, id] {
      auto stream = context.stream();
      std::minstd_rand rng(id + 42);
      std::vector<Buffer> buffers;
      for (int i = 0; i < 256; ++i) {
        if (!buffers.empty() && ((rng() & 1) || buffers.size() == 5)) {
          buffers.erase(buffers.begin() + rng() % buffers.size());
        } else {
          auto buffer = context.allocate(1 + rng() % 1000);
          auto byte = static_cast<std::uint8_t>(rng());
          CHECK(stream.download(buffer).get() == std::vector<std::uint8_t>(buffer.size()));
          stream.fill(buffer, byte);
          CHECK(stream.download(buffer).get() == std::vector<std::uint8_t>(buffer.size(), byte));
          buffers.push_back(std::move(buffer));
        }
      }
    });
  }
  for (auto& thread : clients) {
    thread.join();
  }
  auto stats = context.pool_stats();
  CHECK(stats.live_buffers == 0 && stats.live_bytes == 0);
  CHECK(stats.reserved_bytes == stats.idle_bytes && stats.idle_bytes <= options.cache_limit);
  CHECK(context.trim() == stats.reserved_bytes);
}

int main() {
  sizes_and_permissions();
  pool_reuse();
  snapshots_and_patterns();
  ordered_retirement();
  concurrent_retire();
  stress_pool();
  std::puts("runtime_b2 memory: PASS");
}
