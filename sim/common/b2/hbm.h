// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>

namespace vortex::b2::hbm {

using Beat = std::array<uint8_t, 64>;
using Codeword = std::array<uint8_t, 72>;

/// Addresses count entire 512-bit beats, including across channels.
struct Request {
  uint64_t address = 0;
  uint32_t tag = 0;
  bool write = false;
  Beat data{};
};

struct Response {
  uint32_t tag = 0;
  bool write = false;
  bool corrected = false;
  bool error = false;
  Beat data{};
};

enum class Operation : uint8_t {
  activate,
  precharge,
  read,
  write,
  refresh
};

constexpr bool transfers_data(Operation op) {
  return op == Operation::read || op == Operation::write;
}

struct Location {
  uint32_t bank = 0;
  uint32_t row = 0;
  uint32_t column = 0;
};

struct Command {
  Operation op = Operation::activate;
  Location location{};
  uint32_t token = 0;
  Codeword payload{};
};

struct Completion {
  uint32_t token = 0;
  bool error = false;
  Codeword payload{};
};

struct Feedback {
  bool ready = false;
  std::optional<Completion> completion;
};

/// Relative delays in controller cycles. Short intervals constrain
/// different bank groups. Long intervals constrain the same group.
struct Timing {
  uint32_t activate_to_column = 8;
  uint32_t precharge = 8;
  uint32_t row_active = 20;
  uint32_t four_activates = 24;
  uint32_t refresh_period = 384;
  uint32_t refresh_recovery = 36;
  uint32_t activate_short = 4;
  uint32_t activate_long = 6;
  uint32_t column_short = 2;
  uint32_t column_long = 4;
  uint32_t read_precharge = 6;
  uint32_t write_recovery = 10;
  uint32_t write_to_read = 8;
  uint32_t read_to_write = 6;
  uint32_t age_limit = 64;

  void validate(uint32_t banks) const;
};

struct Geometry {
  uint32_t channels = 2;
  uint32_t banks = 8;
  uint32_t groups = 4;
  uint32_t row_bits = 15;
  uint32_t column_bits = 6;
  uint32_t slots = 8;
  uint32_t tag_bits = 8;
  uint32_t generation_bits = 3;
};

/// Validated address and identity fields. The generation belongs to
/// the native reservation and is independent of the caller's tag.
class Layout {
public:
  explicit Layout(const Geometry& geometry = {});

  const Geometry& geometry() const {
    return geometry_;
  }

  uint32_t address_bits() const {
    return address_bits_;
  }

  uint64_t beats() const {
    return uint64_t{1} << address_bits_;
  }

  uint32_t channel(uint64_t address) const;
  Location locate(uint64_t address) const;
  uint64_t address(uint32_t channel, Location location) const;
  uint64_t from_bytes(uint64_t address) const;
  void check(const Request& request) const;
  void check(const Completion& completion) const;

  uint32_t slot(uint32_t token) const {
    return token & slot_mask_;
  }

  uint32_t generation(uint32_t token) const {
    return token >> slot_bits_;
  }

  uint32_t next_generation(uint32_t current) const {
    return (current + 1) & generation_mask_;
  }

  uint32_t token(uint32_t generation, uint32_t slot) const;

private:
  Geometry geometry_;
  uint32_t channel_bits_;
  uint32_t bank_bits_;
  uint32_t address_bits_;
  uint32_t slot_bits_;
  uint32_t slot_mask_;
  uint32_t tag_mask_;
  uint32_t generation_mask_;
};

} // namespace vortex::b2::hbm
