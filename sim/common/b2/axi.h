// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "access.h"

namespace vortex::b2::axi {

using hbm::Access;
using hbm::Beat;
using hbm::Kind;
using hbm::Result;

constexpr uint32_t aperture = 1u << 31;
constexpr uint32_t page = 4096;
constexpr uint32_t width = 64;
constexpr uint32_t endpoints = 2;

template <typename T>
using PortsArray = std::array<T, endpoints>;

enum class Response : uint8_t {
  okay = 0,
  slave = 2,
  decode = 3
};

/// Untranslated byte address. The encoded length is the number
/// of transfers minus one. Size is log2(bytes per transfer).
struct Header {
  uint64_t address = 0;
  uint8_t id = 0;
  uint8_t length = 0;
  uint8_t size = 6;
  uint8_t burst = 1;
  bool locked = false;

  uint32_t beats() const {
    return uint32_t{length} + 1;
  }

  Response status() const;
};

struct Payload {
  Beat data{};
  uint64_t strobe = UINT64_MAX;
  bool last = false;
};

struct WriteReply {
  uint8_t id;
  Response status;
};

struct ReadReply {
  uint8_t id;
  Response status;
  Beat data;
  bool last;
};

/// All five streams are independent. Write data may arrive before
/// the address but cannot transfer until a write burst is active.
struct Offer {
  std::optional<Header> write;
  std::optional<Payload> data;
  std::optional<Header> read;
  bool accept_write = false;
  bool accept_read = false;

  void validate() const;
};

void validate_reply(const std::optional<Result>& reply);

struct Return {
  bool write_ready = false;
  bool data_ready = false;
  bool read_ready = false;
  std::optional<WriteReply> write;
  std::optional<ReadReply> read;
};

enum class Decision : uint8_t {
  installed,
  revoked,
  geometry,
  permissions,
  conflict
};

enum class Outcome : uint8_t {
  okay,
  no_window,
  outside,
  permission,
  operation,
  media,
  protocol,
  malformed
};

/// One whole-beat grant in physical byte coordinates, end exclusive.
/// A disabled descriptor is an unconditional revocation.
struct Grant {
  uint32_t begin = 0;
  uint32_t end = 0;
  bool enable = false;
  bool read = false;
  bool write = false;

  Decision decision() const;
  bool conflicts(const Grant& peer) const;
  Outcome classify(const Access& request) const;
};

struct Proposal {
  Grant grant;
  uint8_t tag = 0;
};

struct Receipt {
  Decision status = Decision::installed;
  uint8_t tag = 0;
};

struct SetWindow {
  bool target = false;
  Proposal proposal;
};

struct Acknowledgement {
  bool target = false;
  Receipt receipt;
};

struct Delivery {
  Outcome status;
  Result result;
};

struct Faults {
  bool bridge;
  bool window;
  bool drain;
};

} // namespace vortex::b2::axi
