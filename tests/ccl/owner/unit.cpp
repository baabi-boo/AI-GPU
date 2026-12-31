// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <algorithm>
#include <array>
#include <atomic>
#include <cfenv>
#include <cmath>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <random>
#include <thread>
#include <vector>

namespace {

using namespace aigpu::ccl::owner;
using Pair = aigpuCclOwnerPair;
using Shape = aigpuCclOwnerShape;

std::atomic<size_t> checks{0};

void verify(bool valid, int line, const char* expression) {
  if (!valid) {
    std::fprintf(stderr, "unit:%d: %s (%s)\n", line, expression, aigpuCclOwnerLastError());
    std::abort();
  }
  ++checks;
}

#define EXPECT(expr) verify((expr), __LINE__, #expr)
#define SUCCESS(expr) EXPECT((expr) == AIGPU_CCL_OK)

void columns() {
  using aigpu::ccl::Type;
  abi::Layout layout;
  EXPECT(layout.schema() == abi::version);
  for (unsigned q = 0; q < 8; ++q) {
    for (unsigned t = 0; t < 8; ++t) {
      bool valid = q < 6 && t < 6;
      EXPECT(layout.assign(q, t) == valid);
      unsigned fields = (q << 3) | t;
      abi::Layout recovered;
      EXPECT(recovered.read(abi::compact | fields) == (valid && fields != 0));
      if (valid) {
        EXPECT(recovered.read(layout.schema()));
        EXPECT(recovered.queries == layout.queries && recovered.table == layout.table);
      }
    }
  }
  EXPECT(!layout.read(0));
  EXPECT(!layout.read(abi::compact | 64));
  EXPECT(!layout.assign(256, 0) && !layout.assign(0, UINT32_MAX));

  struct Test {
    Type type;
    unsigned exponent;
    unsigned fraction;
    int bias;
  };
  const Test formats[] = {
      {Type::f16, 5, 10, 15}, {Type::bf16, 8, 7, 127},
      {Type::e4m3fn, 4, 3, 7}, {Type::e5m2, 5, 2, 15},
  };
  for (const auto& test : formats) {
    unsigned sign = 1u << (test.exponent + test.fraction);
    unsigned top = (1u << test.exponent) - 1;
    unsigned implicit = 1u << test.fraction;
    for (unsigned raw = 0; raw < sign * 2; ++raw) {
      unsigned power = (raw & (sign - 1)) >> test.fraction;
      unsigned field = raw & (implicit - 1);
      bool invalid = power == top && (test.type != Type::e4m3fn || field == implicit - 1);
      int exponent = static_cast<int>(std::max(power, 1u)) - test.bias;
      double magnitude = std::ldexp(static_cast<double>(field + (power ? implicit : 0)),
                                    exponent - static_cast<int>(test.fraction));
      float expected = static_cast<float>((raw & sign) ? -magnitude : magnitude);
      const uint8_t bytes[] = {0, static_cast<uint8_t>(raw), static_cast<uint8_t>(raw >> 8)};
      bool failed = false;
      abi::Row row(reinterpret_cast<uintptr_t>(bytes + 1), test.type, failed);
      float actual = row[0];
      EXPECT(failed == invalid);
      if (!failed) {
        EXPECT(arithmetic::word(actual) == arithmetic::word(expected));
      }
    }
  }
  for (unsigned raw = 0; raw < 256; ++raw) {
    uint8_t value = raw;
    bool failed = false;
    abi::Row row(reinterpret_cast<uintptr_t>(&value), Type::i8, failed);
    EXPECT(row[0] == (raw < 128 ? int(raw) : int(raw) - 256) && !failed);
  }
}

void rounding() {
  using arithmetic::Magnitude;
  EXPECT(Magnitude{}.rounded(true) == 0.0);
  EXPECT(!std::signbit(Magnitude{}.rounded(true)));
  for (unsigned top = 54; top <= 584; ++top) {
    // Exactly half, one lost bit, halfway with an odd retained low
    // bit, significand overflow, and a borrow spanning many limbs.
    double base = std::ldexp(1.0, static_cast<int>(top) - 298);
    double inc = std::nextafter(base, INFINITY);
    double again = std::nextafter(inc, INFINITY);
    Magnitude a;
    a.add(1, top);
    a.add(1, top - 53);
    EXPECT(a.rounded() == base && a.rounded(true) == -base);
    auto odd = a;
    odd.add(1, top - 52);
    EXPECT(odd.rounded() == again);
    a.add(1, 0);
    EXPECT(a.rounded() == inc);
    Magnitude b;
    b.add((UINT64_C(1) << 54) - 1, top - 53);
    EXPECT(b.rounded() == 2 * base);
    Magnitude c;
    c.add(1, top + 1);
    EXPECT(b.less(c) && !c.less(b));
    c.subtract(b);
    EXPECT(c.rounded() == std::ldexp(1.0, static_cast<int>(top) - 351));
  }

  std::mt19937 rng(76);
  for (unsigned i = 0; i < 10000; ++i) {
    auto sample = [&] {
      uint32_t bits = (rng() & 0x807fffffu) | ((rng() % 255) << 23);
      float value;
      __builtin_memcpy(&value, &bits, sizeof(bits));
      return value;
    };
    float a = sample();
    float b = sample();
    EXPECT(arithmetic::dot(&a, &b, 1) == static_cast<double>(a) * b);
    const float x[] = {a, b, -a};
    const float y[] = {a, b, a};
    EXPECT(arithmetic::dot(x, y, 3) == static_cast<double>(b) * b);
    EXPECT(arithmetic::length(&a, 1) == std::abs(static_cast<double>(a)));
  }
  // Maximal products propagating a carry above bit 554.
  std::vector<float> values(1u << 16, std::numeric_limits<float>::max());
  double exact = static_cast<double>(values[0]) * values[0] * values.size();
  EXPECT(arithmetic::dot(values.data(), values.data(), values.size()) == exact);
}

void selection_order() {
  std::mt19937 rng(911);
  for (uint32_t cap = 1; cap <= 129; ++cap) {
    std::vector<Pair> output(cap);
    std::vector<Pair> offered;
    selection::Heap heap(output.data(), cap, 0);
    size_t length = rng() % 250;
    for (size_t i = 0; i < length; ++i) {
      Pair item{static_cast<int64_t>(1000 - i), (static_cast<int>(rng() % 12) - 6) * 0.25};
      bool replace = offered.size() >= cap
                  && (output[0].score < item.score
                      || (output[0].score == item.score && output[0].row > item.row));
      EXPECT(heap.offer(item) == replace);
      offered.push_back(item);
      EXPECT(heap.count() == std::min(output.size(), offered.size()));
    }
    heap.finish();
    std::sort(offered.begin(), offered.end(), [](const Pair& a, const Pair& b) {
      return a.score == b.score ? a.row < b.row : a.score > b.score;
    });
    offered.resize(cap, Pair{-1, -INFINITY});
    for (size_t i = 0; i < output.size(); ++i) {
      EXPECT(output[i].row == offered[i].row && output[i].score == offered[i].score);
    }
  }
}

void cursors() {
  using namespace abi;
  float data[] = {1, 2, 3};
  uint32_t exclude[] = {1};
  Pair reply[2]{};
  Job job{};
  job.schema = version;
  job.queries = job.values = reinterpret_cast<uintptr_t>(data);
  job.exclusions = reinterpret_cast<uintptr_t>(exclude);
  job.output = reinterpret_cast<uintptr_t>(reply);
  job.count = job.width = job.blocked = 1;
  job.metric = AIGPU_CCL_OWNER_DOT;
  job.padding = AIGPU_CCL_OWNER_NO_PADDING;
  job.rows = job.capacity = 2;
  job.stop = 3;
  Cursor state{};
  state.stop = 1;
  EXPECT(scan(job, 1, state) == Issue::invalid_shape);
  auto wrong = state;
  wrong.next = 2;
  EXPECT(scan(job, 0, wrong) == Issue::invalid_state);
  wrong = state;
  wrong.count = 1;
  EXPECT(scan(job, 0, wrong) == Issue::invalid_state);
  EXPECT(scan(job, 0, state) == Issue::success);
  EXPECT(state.count == 1 && state.offered == 1 && state.next == 1 && state.pushes == 1);
  EXPECT(scan(job, 0, state) == Issue::invalid_state);
  job.first = 2;
  job.rows = job.iteration = 1;
  job.values = reinterpret_cast<uintptr_t>(data + 2);
  wrong = state;
  wrong.next = 0;
  EXPECT(scan(job, 0, wrong) == Issue::invalid_exclusion);
  exclude[0] = 9;
  EXPECT(scan(job, 0, wrong) == Issue::invalid_state);
  EXPECT(scan(job, 0, state) == Issue::success);
  EXPECT(reply[0].row == 2 && reply[0].score == 3);
  EXPECT(reply[1].row == 0 && reply[1].score == 1);
}

Shape basic() {
  return {sizeof(Shape), AIGPU_CCL_OWNER_DOT, 10, 1, 5, 2, 2, 7, 3, 3, 0, 0};
}

void budgets() {
  aigpuCclOwnerOptions options;
  aigpuCclOwner handle = 0;
  EXPECT(aigpuCclOwnerDefaults(3, &options) == AIGPU_CCL_INVALID_ARGUMENT);
  EXPECT(aigpuCclOwnerDefaults(AIGPU_CCL_OWNER_HOST, nullptr) == AIGPU_CCL_INVALID_ARGUMENT);
  SUCCESS(aigpuCclOwnerDefaults(AIGPU_CCL_OWNER_HOST, &options));
  options.reserved = 1;
  EXPECT(aigpuCclOwnerOpen(&options, &handle) == AIGPU_CCL_INVALID_ARGUMENT);
  options.reserved = 0;
  options.host_bytes = UINT64_C(1) << 33;
  EXPECT(aigpuCclOwnerOpen(&options, &handle) == AIGPU_CCL_INVALID_ARGUMENT);
  options.host_bytes = 1 << 20;
  options.block_threads = 2;
  EXPECT(aigpuCclOwnerOpen(&options, &handle) == AIGPU_CCL_INVALID_ARGUMENT);
  options.block_threads = 1;
  options.products = 20;
  SUCCESS(aigpuCclOwnerOpen(&options, &handle));

  Shape valid = basic();
  aigpuCclOwnerPlan plan;
  SUCCESS(aigpuCclOwnerEstimate(handle, &valid, &plan));
  EXPECT(plan.capacity == 4 && plan.pairs == 8 && plan.products == 20);
  EXPECT(plan.host_bytes == 16 + 2 * (40 + 8) + 8 * 16 + 4 * 4);
  auto reject = [&](Shape shape, aigpuCclStatus expected) {
    EXPECT(aigpuCclOwnerEstimate(handle, &shape, &plan) == expected);
    EXPECT(plan.capacity == 4 && plan.products == 20);
  };
  Shape shape = valid;
  shape.struct_size = 0;
  reject(shape, AIGPU_CCL_INVALID_ARGUMENT);
  shape = valid;
  shape.metric = 3;
  reject(shape, AIGPU_CCL_UNSUPPORTED);
  shape = valid;
  shape.tile = 0;
  reject(shape, AIGPU_CCL_INVALID_SHAPE);
  shape = valid;
  shape.first = shape.rows;
  reject(shape, AIGPU_CCL_INVALID_SHAPE);
  shape = valid;
  shape.exclusions = 19;
  reject(shape, AIGPU_CCL_INVALID_SHAPE);
  shape = valid;
  shape.width = INT32_MAX;
  shape.queries = 1 << 24;
  shape.rows = INT32_MAX;
  shape.owned = INT32_MAX - 1;
  reject(shape, AIGPU_CCL_RESOURCE_LIMIT);
  shape = valid;
  ++shape.owned;
  reject(shape, AIGPU_CCL_RESOURCE_LIMIT);
  SUCCESS(aigpuCclOwnerClose(handle));
  options.host_bytes = plan.host_bytes - 1;
  SUCCESS(aigpuCclOwnerOpen(&options, &handle));
  reject(valid, AIGPU_CCL_RESOURCE_LIMIT);
  SUCCESS(aigpuCclOwnerClose(handle));
  ++options.host_bytes;
  SUCCESS(aigpuCclOwnerOpen(&options, &handle));
  SUCCESS(aigpuCclOwnerEstimate(handle, &valid, &plan));

  const float values[4]{};
  aigpuCclOwnerInput input{values, nullptr, nullptr, 4, 0, 0};
  aigpuCclOwnerToken token;
  shape = valid;
  shape.metric = AIGPU_CCL_OWNER_COSINE;
  EXPECT(!std::fesetround(FE_UPWARD));
  EXPECT(aigpuCclOwnerBegin(handle, &shape, &input, &token) == AIGPU_CCL_UNSUPPORTED);
  EXPECT(!std::fesetround(FE_TONEAREST));
  SUCCESS(aigpuCclOwnerBegin(handle, &shape, &input, &token));
  EXPECT(!std::fesetround(FE_DOWNWARD));
  EXPECT(aigpuCclOwnerPush(handle, token, 1, 2, values, 4) == AIGPU_CCL_UNSUPPORTED);
  EXPECT(!std::fesetround(FE_TONEAREST));
  SUCCESS(aigpuCclOwnerPush(handle, token, 1, 2, values, 4));
  SUCCESS(aigpuCclOwnerClose(handle));
  EXPECT(aigpuCclOwnerCancel(handle, token) == AIGPU_CCL_INVALID_HANDLE);
}

template <class Function>
void concurrent(Function fn) {
  constexpr size_t count = 6;
  std::mutex lock;
  std::condition_variable all;
  size_t ready = 0;
  std::array<std::thread, count> threads;
  for (auto& thread : threads) {
    thread = std::thread([&] {
      {
        std::unique_lock<std::mutex> waiting(lock);
        if (++ready == count) {
          all.notify_all();
        } else {
          all.wait(waiting, [&] { return ready == count; });
        }
      }
      fn();
    });
  }
  for (auto& thread : threads) {
    thread.join();
  }
}

void readback() {
  Shape shape{sizeof(Shape), AIGPU_CCL_OWNER_COSINE, 9, 2, 5, 1, 1, 3, 4, 5, 2, 0};
  Plan plan{};
  plan.capacity = 3;
  plan.pairs = 3;
  plan.scan_rows = 5;
  plan.minimum_pushes = 1;
  plan.upload_bytes = 72;
  plan.download_bytes = 88;
  Storage storage{};
  storage.cursors = {{1.0, 0, 2, 2, 2, 2, 0, 1, abi::Issue::success}};
  storage.exclusions = {3, 6};
  storage.bounds = {{0, 2}};
  storage.reply = {{5, 1}, {2, -1}, {-1, -INFINITY}};
  Receipt receipt{};
  receipt.backend = AIGPU_CCL_OWNER_SIMX;
  receipt.pushes = receipt.launches = 1;
  receipt.issued_threads = receipt.block_threads = 4;
  receipt.upload_bytes = plan.upload_bytes;
  receipt.download_bytes = plan.download_bytes;
  auto valid = receipt;
  validate_result(shape, plan, storage, valid);
  EXPECT(valid.filtered == 3 && valid.considered == 2 && valid.sentinels == 1);
  auto reject = [&](auto change) {
    auto sample = storage;
    auto report = receipt;
    change(sample, report);
    try {
      validate_result(shape, plan, sample, report);
      EXPECT(false);
    } catch (const Fault& issue) {
      EXPECT(issue.status == AIGPU_CCL_CORRUPT_MESSAGE);
    }
  };
  reject([](Storage& data, Receipt&) { data.reply[0].row = 4; });
  reject([](Storage& data, Receipt&) { data.reply[1].row = 3; });
  reject([](Storage& data, Receipt&) { data.reply[1].row = 5; });
  reject([](Storage& data, Receipt&) { data.reply[0].score = INFINITY; });
  reject([](Storage& data, Receipt&) { data.reply[0].score = 1.1; });
  reject([](Storage& data, Receipt&) { data.reply[1].score = 1; });
  reject([](Storage& data, Receipt&) { data.reply[2].score = 0; });
  reject([](Storage& data, Receipt&) { data.cursors[0].next = 1; });
  reject([](Storage& data, Receipt&) { data.cursors[0].issue = abi::Issue::invalid_shape; });
  reject([](Storage& data, Receipt&) { data.cursors[0].offered = 1; });
  reject([](Storage& data, Receipt&) { data.cursors[0].replacements = 1; });
  reject([](Storage&, Receipt& report) { report.launches = 0; });
  reject([](Storage&, Receipt& report) { report.issued_threads = 1; });
  reject([](Storage&, Receipt& report) { ++report.download_bytes; });
}

void contention() {
  auto shape = basic();
  shape.tile = shape.owned;
  aigpuCclOwnerOptions options;
  aigpuCclOwner handle;
  SUCCESS(aigpuCclOwnerDefaults(AIGPU_CCL_OWNER_HOST, &options));
  SUCCESS(aigpuCclOwnerOpen(&options, &handle));
  const float values[10] = {1, 0, -1, 0, 12, 2, 3, 1, 4, 3};
  aigpuCclOwnerInput input{values, nullptr, nullptr, 4, 0, 0};
  for (unsigned round = 0; round < 20; ++round) {
    aigpuCclOwnerToken token;
    SUCCESS(aigpuCclOwnerBegin(handle, &shape, &input, &token));
    std::atomic<size_t> wins{0};
    concurrent([&] {
      auto status = aigpuCclOwnerPush(handle, token, 1, 5, values, 10);
      EXPECT(status == AIGPU_CCL_INVALID_ORDER || status == AIGPU_CCL_OK);
      EXPECT(bool(*aigpuCclOwnerLastError()) == bool(status));
      wins += status == AIGPU_CCL_OK;
    });
    EXPECT(wins == 1);
    wins = 0;
    concurrent([&] {
      Pair output[8]{};
      aigpuCclOwnerReceipt receipt{};
      auto status = aigpuCclOwnerFinish(handle, token, output, 8, &receipt);
      EXPECT(status == AIGPU_CCL_INVALID_HANDLE || status == AIGPU_CCL_OK);
      if (status == AIGPU_CCL_OK) {
        EXPECT(output[0].row == 5 && output[4].row == 2);
        EXPECT(receipt.selected == 8 && receipt.pushes == 1);
        ++wins;
      } else {
        EXPECT(!output[0].row && !receipt.selected);
      }
    });
    EXPECT(wins == 1);
  }
  std::atomic<int> closed{0};
  concurrent([&] {
    auto status = aigpuCclOwnerClose(handle);
    EXPECT(status == AIGPU_CCL_INVALID_HANDLE || status == AIGPU_CCL_OK);
    closed += status == AIGPU_CCL_OK;
  });
  EXPECT(closed == 1);
}

} // namespace

int main() {
  columns();
  rounding();
  selection_order();
  cursors();
  budgets();
  readback();
  contention();
  std::printf("owner C++ host: %zu checks\n", checks.load());
}
