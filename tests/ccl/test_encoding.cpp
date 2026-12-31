// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"

#include <random>

using namespace suite;

namespace {

struct Binary {
  Type type;
  unsigned exponent;
  unsigned fraction;
  int bias;

  unsigned sign() const {
    return 1u << (exponent + fraction);
  }

  float value(unsigned raw) const {
    const auto mask = (1u << fraction) - 1;
    const auto stored = (raw & (sign() - 1)) >> fraction;
    const auto frac = raw & mask;
    if (stored == (1u << exponent) - 1 && (type != Type::e4m3fn || frac == mask)) {
      return NAN;
    }
    const float magnitude = float(frac) / float(1u << fraction) + float(stored != 0);
    return std::ldexp((raw & sign()) ? -magnitude : magnitude, int(stored ? stored : 1) - bias);
  }
};

constexpr Binary formats[] = {
  {Type::f16, 5, 10, 15}, {Type::bf16, 8, 7, 127},
  {Type::e4m3fn, 4, 3, 7}, {Type::e5m2, 5, 2, 15}
};

Bytes code(Type type, std::uint32_t bits) {
  Bytes bytes(element_bytes(type));
  for (auto& byte : bytes) {
    byte = static_cast<std::uint8_t>(bits);
    bits >>= 8;
  }
  return bytes;
}

void exhaustive() {
  for (const auto& binary : formats) {
    const auto type = binary.type;
    for (unsigned raw = 0; raw < binary.sign() * 2; ++raw) {
      const auto value = binary.value(raw);
      auto bytes = code(type, raw);
      if (!std::isfinite(value)) {
        FAILS(Code::non_finite, decode(type, bytes));
        continue;
      }
      const auto actual = decode(type, bytes).at(0);
      CHECK(value == actual && std::signbit(value) == std::signbit(actual));
      CHECK(encode(type, {value}) == bytes);
      if (raw < binary.sign() && std::isfinite(binary.value(raw + 1))
          && raw + 1 != binary.sign()) {
        const auto next = binary.value(raw + 1);
        const float midpoint = float((double(value) + next) / 2);
        CHECK(encode(type, {midpoint}) == code(type, raw + (raw & 1)));
        CHECK(encode(type, {std::nextafter(midpoint, value)}) == bytes);
        CHECK(encode(type, {std::nextafter(midpoint, next)}) == code(type, raw + 1));
      }
    }
  }
  for (unsigned bits = 0; bits < 256; ++bits) {
    const auto target = bits >= 128 ? int(bits) - 256 : int(bits);
    const auto bytes = code(Type::i8, bits);
    CHECK(decode(Type::i8, bytes).at(0) == target);
    CHECK(encode(Type::i8, {float(target)}) == bytes);
  }
  CHECK(encode(Type::i8, {-129, -127.5f, -2.5f, 0.5f, 1.5f, 126.5f, 300})
        == Bytes({128, 128, 254, 0, 2, 126, 127}));
  std::mt19937 random(1978);
  for (unsigned i = 0; i < 30000; ++i) {
    const std::uint32_t raw = random();
    float expected;
    std::memcpy(&expected, &raw, sizeof(expected));
    const auto bytes = code(Type::f32, raw);
    if (std::isfinite(expected)) {
      CHECK(encode(Type::f32, {expected}) == bytes);
      CHECK(decode(Type::f32, bytes).at(0) == expected);
    } else {
      FAILS(Code::non_finite, decode(Type::f32, bytes));
    }
  }
}

void exceptional() {
  CHECK(encode(Type::e4m3fn, {449, -1000}) == Bytes({0x7e, 0xfe}));
  FAILS(Code::overflow, encode(Type::e4m3fn, {449}, Overflow::reject));
  FAILS(Code::overflow, encode(Type::i8, {-129}, Overflow::reject));
  FAILS(Code::overflow, encode(Type::bf16, {std::numeric_limits<float>::max()}, Overflow::reject));
  FAILS(Code::non_finite, encode(Type::f32, {INFINITY}));
  FAILS(Code::non_finite, encode(Type::f16, {NAN}));
  FAILS(Code::invalid_argument, encode(Type(128), {}));
  FAILS(Code::invalid_argument, encode(Type::i8, {}, Overflow(8)));
  FAILS(Code::invalid_argument, decode(Type::i8, nullptr, 1));
  FAILS(Code::invalid_shape, decode(Type::bf16, Bytes{1}));
  CHECK(decode(Type::bf16, nullptr, 0).empty());
  for (auto type : types) {
    CHECK(std::strcmp(name(type), "unknown"));
  }
  for (auto reduction : reductions) {
    CHECK(std::strcmp(name(reduction), "unknown"));
  }
}

Result reduce_one(Type type, const std::vector<float>& values, Reduction op,
                  Overflow overflow = Overflow::saturate) {
  auto plan = Plan::compile(network(values.size()), Request::reduce(type, 1, 0, op, overflow),
                            {Algorithm::pairwise});
  std::vector<Bytes> inputs;
  for (const auto number : values) {
    inputs.push_back(encode(type, {number}));
  }
  auto results = execute(plan, inputs);
  for (std::size_t i = 1; i < results.size(); ++i) {
    CHECK(results[i].bytes.empty() && !results[i].saturated);
  }
  return results[0];
}

void precision() {
  // Just above a half-precision midpoint by one small half subnormal.
  // An intermediate binary32 rounding would incorrectly keep 1.0.
  const auto half = reduce_one(Type::f16, {1, 0x1p-11f, 0x1p-24f}, Reduction::sum);
  CHECK(half.bytes == Bytes({1, 0x3c}));
  const auto exact = reduce_one(Type::f32, {0x1p105f, 1, -0x1p105f}, Reduction::sum);
  CHECK(decode(Type::f32, exact.bytes) == std::vector<float>{1});
  const auto tie = reduce_one(Type::i8, {-3, -2}, Reduction::mean);
  CHECK(tie.bytes == Bytes{254} && !tie.saturated);
  for (auto mode : {Reduction::minimum, Reduction::maximum}) {
    for (auto signed_zeros : {std::vector<float>{-0.0f, 0.0f}, std::vector<float>{0.0f, -0.0f}}) {
      auto encoded = reduce_one(Type::f32, signed_zeros, mode);
      CHECK(std::signbit(decode(Type::f32, encoded.bytes)[0]) == (mode == Reduction::minimum));
    }
  }
  // The first 12 factors in rank order alone exceed binary64 range.
  std::vector<float> factors(24, 0x1p-100f);
  std::fill_n(factors.begin(), 12, 0x1p100f);
  CHECK(reduce_one(Type::f32, factors, Reduction::product).bytes == encode(Type::f32, {1}));
  factors.resize(12);
  auto result = reduce_one(Type::f32, factors, Reduction::product);
  CHECK(result.saturated == 1 && result.bytes == code(Type::f32, 0x7f7fffff));
  FAILS(Code::overflow, reduce_one(Type::f32, factors, Reduction::product, Overflow::reject));
  factors.push_back(-0.0f);
  CHECK(reduce_one(Type::f32, factors, Reduction::product).bytes == code(Type::f32, 0x80000000));
}

} // namespace

int main() {
  exhaustive();
  exceptional();
  precision();
  return done("encodings and arithmetic");
}
