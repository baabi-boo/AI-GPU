// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace vortex::b2::tmem {

constexpr size_t kDataBits = 64;
constexpr size_t kCheckBits = 8;
constexpr size_t kCodeBits = kDataBits + kCheckBits;

/// Data occupies the low 64 bits. The check byte follows it.
struct Word {
  uint64_t data = 0;
  uint8_t parity = 0;

  bool operator==(Word other) const {
    return data == other.data && parity == other.parity;
  }

  Word operator^(Word other) const {
    return {data ^ other.data, uint8_t(parity ^ other.parity)};
  }

  bool any() const {
    return data != 0 || parity != 0;
  }

  /// A single-bit mask in physical order, including the check byte.
  static Word bit(size_t index);
};

struct Injection {
  bool enabled = false;
  Word mask;

  bool active() const {
    return enabled && mask.any();
  }
};

struct Encoded {
  Word word;
  bool valid = false;
  bool injected = false;
};

enum class Integrity : uint8_t {
  Clean,
  Corrected,
  Uncorrectable,
};

struct Decoded {
  Word word;
  bool valid = false;
  uint8_t syndrome = 0;
  Integrity status = Integrity::Clean;
  uint8_t index = 0;

  bool corrected() const {
    return status == Integrity::Corrected;
  }

  bool uncorrectable() const {
    return status == Integrity::Uncorrectable;
  }

  bool parity_only() const {
    return corrected() && index >= kDataBits;
  }
};

/// Odd-weight column Hsiao(72,64) coding for the tensor memory word format.
uint8_t parity(uint64_t data);
uint8_t syndrome(Word word);
Encoded encode(uint64_t data, Injection injection = {}, bool valid = true);

/// Invalid inputs retain the raw bits and syndrome. No correction is
/// attempted. Consumers must inspect validity before using status or data.
Decoded decode(Word word, bool valid = true);

/// Aggregate reports per decoded word, including the location of corrections.
struct IntegrityReport {
  uint64_t examined = 0;
  uint64_t fixed_data = 0;
  uint64_t fixed_parity = 0;
  uint64_t failed = 0;
  std::array<uint64_t, kCodeBits> bits{};

  void sample(const Decoded& decoded);
};

} // namespace vortex::b2::tmem
