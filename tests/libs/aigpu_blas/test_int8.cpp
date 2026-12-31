// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/cold_pair.hpp"
#include "check.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <iterator>
#include <numeric>
#include <random>
#include <vector>

#include <zlib.h>

using namespace aigpu::blas;
using namespace aigpu::blas::cold;
using namespace aigpu::kernels;

namespace {

template <typename T>
Span<T> span(std::vector<T>& v) {
  return {v.data(), v.size()};
}

std::array<int8_t, 128> inflate_image(const Member& member) {
  std::array<int8_t, 128> result{};
  z_stream stream{};
  REQUIRE(inflateInit2(&stream, 31) == Z_OK);
  stream.avail_in = sizeof(member.bytes);
  stream.next_in = const_cast<Bytef*>(member.bytes);
  stream.avail_out = result.size();
  stream.next_out = reinterpret_cast<Bytef*>(result.data());
  REQUIRE(inflate(&stream, Z_FINISH) == Z_STREAM_END);
  REQUIRE(stream.avail_out == 0 && stream.avail_in == 0);
  REQUIRE(inflateEnd(&stream) == Z_OK);
  return result;
}

using Frame = std::array<uint8_t, 200>;

Frame emulate(const Request& request) {
  Frame frame{'D', 'X', 'A', 'R', 'S', 'L', 'T', '1', 1, 0, 2, 0, 92};
  uint8_t first[] = {1, 0x72, 0, 0x9b, 0x87, 0, 0, 0, 0x31, 0x90, 0xe0, 0x15,
                     0, 0, 0, 0, 0, 3, 0, 0, 0, 0, 0, 0, 64};
  uint8_t second[] = {2, 0x24, 0xb5, 0x62, 0x55, 0x88, 0, 0, 0x32, 0x90, 0xe0, 0x15,
                      0xeb, 0x0b, 0x2a, 0x1e, 0x40, 3, 0, 0, 0, 0, 0, 0, 64};
  std::copy(std::begin(first), std::end(first), frame.begin() + 16);
  std::copy(std::begin(second), std::end(second), frame.begin() + 108);
  for (int slot = 0; slot < 2; ++slot) {
    auto bytes = inflate_image(slot == 0 ? request.first : request.second);
    for (int i = 0; i < 4; ++i) {
      for (int j = 0; j < 4; ++j) {
        int32_t sum = 0;
        for (int segment : {0, 64}) {
          auto a = bytes.begin() + segment + i * 8;
          auto b = bytes.begin() + segment + 32 + j * 8;
          sum += std::inner_product(a, a + 8, b, 0);
        }
        for (int bit = 0; bit < 32; bit += 8) {
          frame[44 + 92 * slot + (i * 4 + j) * 4 + bit / 8] = static_cast<uint32_t>(sum) >> bit;
        }
      }
    }
  }
  return frame;
}

void project(size_t m, size_t k, size_t n, Layout order_a, Layout order_b, uint32_t seed) {
  size_t lda = (order_a == Layout::row_major ? k : m) + 3;
  size_t ldb = (order_b == Layout::row_major ? n : k) + 5;
  std::vector<int8_t> a(lda * (order_a == Layout::row_major ? m : k));
  std::vector<int8_t> b(ldb * (order_b == Layout::row_major ? k : n));
  Matrix<int8_t> lhs{span(a), m, k, lda, order_a};
  Matrix<int8_t> rhs{span(b), k, n, ldb, order_b};
  std::mt19937 random(seed);
  for (auto& x : a) {
    x = seed ? static_cast<int>(random() & 255u) - 128 : -128;
  }
  for (auto& x : b) {
    x = seed ? static_cast<int>(random() & 255u) - 128 : -128;
  }
  SignedProduct product{lhs.read_only(), rhs.read_only()};
  Plan plan;
  REQUIRE(Plan::create(product, plan) == Status::ok);
  Cost cost = plan.cost();
  REQUIRE(cost.useful_ops == 2 * m * n * k);
  REQUIRE(cost.useful_ops + cost.padded_ops == plan.pairs() * 1024);
  REQUIRE(cost.framed_bytes == plan.pairs() * 200 && cost.input_bytes == plan.pairs() * 302);
  size_t total = 0;
  for (size_t slot = 0; slot < plan.pairs() * 2; ++slot) {
    Tile tile;
    REQUIRE(plan.locate(slot, tile) == Status::ok);
    REQUIRE(tile.dummy() == (slot == cost.useful_tiles));
    total += tile.useful_ops();
  }
  REQUIRE(total == cost.useful_ops);
  std::vector<int32_t> workspace(m * n);
  std::vector<int32_t> result((m + 1) * n, -7);
  Matrix<int32_t> out{span(result), m, n, m + 1, Layout::column_major};
  Reduction reduction;
  REQUIRE(reduction.begin(plan, 1, span(workspace)) == Status::ok);
  REQUIRE(reduction.finish(out) == Status::incomplete);
  std::vector<Request> requests(plan.pairs());
  for (size_t i = requests.size(); i-- > 0;) {
    REQUIRE(reduction.issue(i, requests[i]) == Status::ok);
    REQUIRE(reduction.issue(i, requests[i]) == Status::wrong_order);
  }
  std::shuffle(requests.begin(), requests.end(), random);
  for (const auto& request : requests) {
    REQUIRE(reduction.finish(out) == Status::incomplete);
    REQUIRE(std::all_of(result.begin(), result.end(), [](int32_t x) { return x == -7; }));
    Frame response = emulate(request);
    REQUIRE(reduction.receive(request.ticket, {response.data(), response.size()}) == Status::ok);
  }
  REQUIRE(reduction.remaining() == 0);
  REQUIRE(reduction.finish(out) == Status::ok);
  REQUIRE(reduction.finish(contiguous(span(workspace), m, n)) == Status::overlap);
  std::vector<int32_t> rows(m);
  std::vector<int32_t> cols(n);
  REQUIRE(AxisSums{span(rows), span(cols)}.compute(product) == Status::ok);
  AffineParams left{0.0625f, -17};
  AffineParams right{0.5f, 25};
  Compensation correction{k, {{&left, 1}}, {{&right, 1}}, span(rows).read_only(), span(cols).read_only()};
  std::vector<float> by_float(m * n);
  std::vector<int8_t> by_int(m * n);
  FixedScale fixed{3, 14, -7};
  Requantize transform{{}, {{&fixed, 1}}, Rounding::floor, -63, 63};
  REQUIRE(reduction.finish(contiguous(span(by_int), m, n), transform, correction) == Status::ok);
  REQUIRE(reduction.finish(contiguous(span(by_float), m, n), Dequantize{}, correction) == Status::ok);
  for (size_t i = 0; i < m; ++i) {
    for (size_t j = 0; j < n; ++j) {
      int64_t raw = 0;
      int64_t corrected = 0;
      for (size_t p = 0; p < k; ++p) {
        raw += lhs(i, p) * rhs(p, j);
        corrected += (lhs(i, p) - left.zero) * (rhs(p, j) - right.zero);
      }
      REQUIRE(raw == out(i, j));
      int projected = static_cast<int>(std::floor(corrected * 3.0 / 16384.0)) - 7;
      REQUIRE(by_int[i * n + j] == std::clamp(projected, -63, 63));
      REQUIRE(by_float[i * n + j] == static_cast<float>(corrected / 32.0));
      REQUIRE(result[j * (m + 1) + m] == -7);
    }
  }
}

void invalid_responses() {
  int8_t a[2]{4, -16};
  int8_t b[2]{-7, 65};
  SignedProduct product{contiguous(view(a).read_only(), 1, 2), contiguous(view(b).read_only(), 2, 1)};
  Plan plan;
  REQUIRE(Plan::create(product, plan) == Status::ok);
  Image image;
  REQUIRE(plan.pack(2, image) == Status::invalid_argument);
  int32_t partial = -1;
  int32_t result = 511;
  Matrix<int32_t> output{{&result, 1}, 1, 1, 1};
  Request request;
  Reduction good;
  REQUIRE(good.receive({}, {}) == Status::wrong_order);
  REQUIRE(good.begin(plan, 0, {&partial, 1}) == Status::invalid_argument);
  REQUIRE(good.begin(plan, 7, {}) == Status::insufficient_storage);
  REQUIRE(good.begin(plan, 7, {&partial, 1}) == Status::ok);
  REQUIRE(good.issue(0, request) == Status::ok);
  Frame frame = emulate(request);
  Span<const uint8_t> bytes{frame.data(), frame.size()};
  Results decoded;
  REQUIRE(decode_pair({frame.data(), 199}, decoded) == Status::malformed);
  REQUIRE(good.receive(request.ticket, bytes) == Status::ok);
  REQUIRE(good.receive(request.ticket, bytes) == Status::wrong_order);
  REQUIRE(good.finish(output) == Status::wrong_order && result == 511);
  for (size_t i = 0; i < frame.size(); ++i) {
    Reduction bad;
    REQUIRE(bad.begin(plan, 8, {&partial, 1}) == Status::ok);
    REQUIRE(bad.issue(0, request) == Status::ok);
    frame[i] ^= 1;
    Status expected = (i < 44 || (i >= 108 && i < 136)) ? Status::malformed : Status::rejected;
    REQUIRE(bad.receive(request.ticket, bytes) == expected);
    REQUIRE(bad.failure().reason == expected);
    REQUIRE(bad.finish(output) == expected && partial == 0 && result == 511);
    frame[i] ^= 1;
    REQUIRE(bad.receive(request.ticket, bytes) == expected);
  }
  Reduction stale;
  REQUIRE(stale.begin(plan, 10, {&partial, 1}) == Status::ok);
  REQUIRE(stale.issue(0, request) == Status::ok);
  REQUIRE(stale.receive({9, 0}, bytes) == Status::wrong_order);
  Reduction failed;
  REQUIRE(failed.begin(plan, 11, {&partial, 1}) == Status::ok);
  REQUIRE(failed.issue(0, request) == Status::ok);
  REQUIRE(failed.reject(request.ticket) == Status::rejected);
  REQUIRE(failed.finish(output) == Status::rejected && result == 511);
}

void rounding() {
  for (int32_t multiplier : {0, 1, 3, 17}) {
    for (uint8_t shift = 0; shift < 24; ++shift) {
      FixedScale fixed{multiplier, shift, 5};
      for (int i = -1234; i <= 1234; ++i) {
        double value = std::ldexp(double(i * multiplier), -shift);
        REQUIRE(fixed.apply(i, Rounding::nearest_even) == std::nearbyint(value) + 5);
        REQUIRE(fixed.apply(i, Rounding::floor) == std::floor(value) + 5);
        REQUIRE(fixed.apply(i, Rounding::toward_zero) == std::trunc(value) + 5);
      }
    }
  }
  REQUIRE(FixedScale{INT32_MAX, 62, 0}.apply(INT32_MIN, Rounding::floor) == -1);
  REQUIRE(FixedScale{1, 63, 0}.check() == Status::invalid_argument);
  REQUIRE(FixedScale{-1, 0, 0}.check() == Status::invalid_argument);
  int32_t input[] = {23, INT32_MAX};
  int32_t bias[] = {-50, 1};
  int32_t destination[] = {4, 5};
  IntegerBias op{{}, {view(bias).read_only()}};
  auto accum = contiguous(view(input).read_only(), 1, 2);
  auto output = contiguous(view(destination), 1, 2);
  REQUIRE(op.apply(accum, output) == Status::overflow);
  REQUIRE(destination[0] == 4 && destination[1] == 5);
  bias[1] = -100;
  REQUIRE(op.apply(accum, output) == Status::ok);
  REQUIRE(destination[0] == -27 && destination[1] == INT32_MAX - 100);
  int8_t values[2]{};
  Requantize next{op, {}, Rounding::floor, 0, 127};
  REQUIRE(next.apply(accum, contiguous(view(values), 1, 2)) == Status::ok);
  REQUIRE(values[0] == 0 && values[1] == 127);
}

void fit() {
  float source[] = {0, 0, 0, 0, -3.0f, 0.0f, 0.5f, 3.0f, 1.0f, 3.0f, 4.0f, 6.0f};
  int8_t packed[12];
  AffineParams params[3]{};
  auto a = contiguous(view(source).read_only(), 3, 4);
  auto b = contiguous(view(packed), 3, 4, Layout::column_major);
  for (auto mode : {RangeMode::symmetric, RangeMode::asymmetric}) {
    REQUIRE(quantize_rows(a, b, mode, view(params)) == Status::ok);
    REQUIRE(params[0].scale == 1 && params[0].zero == 0);
    REQUIRE(mode == RangeMode::symmetric ? params[2].zero == 0 : params[2].zero == -128);
    for (size_t r = 0; r < 3; ++r) {
      for (size_t c = 0; c < 4; ++c) {
        double decoded = (b(r, c) - params[r].zero) * double(params[r].scale);
        NEAR(decoded, a(r, c), params[r].scale * 0.5001, 0);
      }
    }
  }
  source[11] = NAN;
  std::fill_n(packed, 12, 7);
  REQUIRE(quantize_rows(a, b, RangeMode::symmetric, view(params)) == Status::nonfinite);
  REQUIRE(std::all_of(packed, packed + 12, [](int8_t value) { return value == 7; }));
}

} // namespace

int main() {
  for (Layout a : {Layout::row_major, Layout::column_major}) {
    for (Layout b : {Layout::row_major, Layout::column_major}) {
      project(7, 19, 5, a, b, 2029);
      project(9, 16, 4, a, b, 13);
      project(1, 1041, 1, a, b, 0);
    }
  }
  project(8, 32, 8, Layout::row_major, Layout::column_major, 2026);
  project(1, 8192, 1, Layout::column_major, Layout::row_major, 0);
  invalid_responses();
  rounding();
  fit();
  return check::done("cold pair host");
}
