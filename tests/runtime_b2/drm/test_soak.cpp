// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

using namespace test;

namespace {

class Random {
public:
  std::uint32_t next() {
    auto x = state_;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    state_ = x;
    return state_;
  }

  std::size_t below(std::size_t range) {
    return next() % range;
  }

private:
  std::uint32_t state_ = 0x85214a03;
};

void differential() {
  auto board = device();
  auto file = board.open(100);
  auto lease = file.reserve(request(4, 3 * page, 8 * page), FaultPolicy::prefer_local);
  auto object = lease.allocate(8 * page, Domain::managed);
  auto a = object.map();
  auto b = object.map();
  Random random;
  Bytes expected = data(object.size());
  write(object, expected);
  for (unsigned round = 0; round < 120; ++round) {
    auto lane = random.below(4);
    Encoder encoder(lease);
    for (unsigned step = 0; step < 12; ++step) {
      auto choice = random.below(4);
      auto length = random.below(2048) + 1;
      if (choice == 0) {
        auto n = (length + 7) & ~std::size_t(7);
        auto offset = random.below((a.size() - n) / 8 + 1) * 8;
        std::uint64_t value = (std::uint64_t(random.next()) << 32) | random.next();
        encoder.fill64(lane, a.slice(offset, n), value);
        for (std::size_t byte = 0; byte < n; ++byte) {
          expected[offset + byte] = static_cast<std::uint8_t>(value >> (8 * (byte % 8)));
        }
      } else {
        auto to = random.below(a.size() - length + 1);
        auto from = choice == 3 ? std::max<std::size_t>(to, 1) - 1 : random.below(a.size() - length + 1);
        encoder.copy(lane, a.slice(to, length), b.slice(from, length));
        std::memmove(expected.data() + to, expected.data() + from, length);
      }
      encoder.fence(lane, step % 2 ? Scope::gpu : Scope::dma);
    }
    auto program = encoder.finish();
    auto result = program.run();
    result.check();
    VERIFY(result.completed == program.cost().commands);
    auto bytes = object.read();
    for (std::size_t i = 0; i < bytes.size(); ++i) {
      VERIFY(bytes[i] == expected[i]);
    }
    auto index = random.below(8) * page;
    object.slice(index, page).discard();
    std::fill_n(expected.begin() + index, page, 0);
    board.audit();
  }
  VERIFY(!file.cleanup().errors && file.cleanup().queues == 120);
}

template <typename Call>
void race(Call fn) {
  constexpr unsigned workers = 6;
  checks::Gate gate;
  std::array<std::thread, workers> threads;
  for (unsigned worker = 0; worker < workers; ++worker) {
    threads[worker] = std::thread([&, worker] {
      gate.hold();
      fn(worker);
    });
  }
  gate.wait(workers);
  gate.open();
  for (auto& thread : threads) {
    thread.join();
  }
}

void compare_and_write() {
  auto board = device();
  auto lease = board.open(101).reserve(request());
  auto storage = lease.allocate(8192, Domain::local);
  auto first = storage.map();
  auto second = storage.map();
  for (unsigned epoch = 0; epoch < 16; ++epoch) {
    std::atomic<unsigned> wins{0};
    auto before = storage.info().version;
    race([&](unsigned worker) {
      auto region = worker % 2 ? first : second;
      auto input = Bytes(storage.size(), worker + epoch * 6);
      try {
        region.write(input.data(), input.size(), before);
        ++wins;
      } catch (const DriverError& error) {
        VERIFY(error.status() == -ESTALE && !error.progress().completed);
      }
    });
    VERIFY(wins == 1 && storage.info().version == before + 8);
    auto result = storage.read();
    VERIFY(result == Bytes(storage.size(), result.front()));
    VERIFY(result.front() >= 6 * epoch && result.front() < 6 * epoch + 6);
    board.audit();
  }
}

void programs() {
  auto board = device();
  auto file = board.open(101);
  auto lease = file.reserve(request());
  auto flag = lease.allocate(8, Domain::system).map();
  auto round = [&](unsigned worker) {
    for (unsigned i = 0; i < 40; ++i) {
      auto destination = flag.map();
      Encoder enc(lease);
      auto n = 1 + 40 * worker + i;
      enc.signal(0, destination, n);
      enc.wait(0, flag, n);
      enc.signal(0, flag, 0);
      auto program = enc.finish();
      auto result = program.run();
      result.check();
      VERIFY(result.completed == 3 && result.attempts == 3);
    }
  };
  race(round);
  auto stats = lease.statistics();
  VERIFY(stats.programs == 240 && !stats.failures && stats.retired == 720);
  VERIFY(file.cleanup().queues == 240 && file.cleanup().mappings == 240 && !file.cleanup().errors);
  VERIFY(word(flag) == 0 && lease.mappings().memory.mappings == 1);
  board.audit();
}

} // namespace

int main() {
  differential();
  compare_and_write();
  programs();
  return pass("differential + races");
}
