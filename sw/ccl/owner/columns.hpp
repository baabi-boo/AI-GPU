// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/detail/value.hpp>
#include <aigpu/ccl/owner.h>

namespace aigpu::ccl::owner::abi {

static_assert(AIGPU_CCL_F32 == static_cast<unsigned>(Type::f32)
              && AIGPU_CCL_F16 == static_cast<unsigned>(Type::f16)
              && AIGPU_CCL_BF16 == static_cast<unsigned>(Type::bf16)
              && AIGPU_CCL_E4M3FN == static_cast<unsigned>(Type::e4m3fn)
              && AIGPU_CCL_E5M2 == static_cast<unsigned>(Type::e5m2)
              && AIGPU_CCL_I8 == static_cast<unsigned>(Type::i8));

// The original kernel rejects unknown schemas before dereferencing
// any column address. Preserve its FP32 tag and 88-byte job layout.
// A compact tag dedicates three low bits to each operand.
constexpr uint32_t version = 0x524e4b01u;
constexpr uint32_t compact = 0x524e4b80u;

struct Layout {
  Type queries = Type::f32;
  Type table = Type::f32;

  uint32_t query_bytes() const {
    return wire::Scalar(queries).width();
  }

  uint32_t table_bytes() const {
    return wire::Scalar(table).width();
  }

  uint32_t schema() const {
    if (queries == Type::f32 && table == Type::f32) {
      return version;
    }
    return compact | (static_cast<unsigned>(queries) << 3) | static_cast<unsigned>(table);
  }

  bool assign(uint32_t query_code, uint32_t table_code) {
    if (query_code > AIGPU_CCL_I8 || table_code > AIGPU_CCL_I8) {
      return false;
    }
    queries = static_cast<Type>(query_code);
    table = static_cast<Type>(table_code);
    return true;
  }

  bool read(uint32_t value) {
    if (value == version) {
      *this = {};
      return true;
    }
    if ((value & ~63u) != compact || value == compact) {
      return false;
    }
    return assign((value >> 3) & 7, value & 7);
  }
};

/// Address a matrix in the same little-endian representation used by
/// the collective wire. One local scalar suffices for each conversion.
/// The failed flag is shared by the two operands in a scoring thread.
class Row {
public:
  Row(uint64_t address, Type type, bool& failed)
      : bytes_(reinterpret_cast<const uint8_t*>(address))
      , scalar_(type)
      , failed_(failed) {}

  void advance(uint64_t count) {
    bytes_ += count * scalar_.width();
  }

  float operator[](uint32_t column) const {
    auto width = scalar_.width();
    const auto* position = bytes_ + uint64_t{column} * width;
    float result = 0.0f;
    if (width == 4) {
      // FP32 enters through host-side finite validation. Avoid
      // conversions or type-punning through the raw byte snapshot.
      __builtin_memcpy(&result, position, sizeof(result));
      if (!kernels::finite(result)) {
        failed_ = true;
      }
    } else if (!scalar_.read(position, result)) {
      failed_ = true;
    }
    return result;
  }

private:
  const uint8_t* bytes_;
  wire::Scalar scalar_;
  bool& failed_;
};

} // namespace aigpu::ccl::owner::abi
