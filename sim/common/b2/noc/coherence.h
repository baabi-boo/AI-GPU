// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "flit.h"

namespace vortex::b2::noc {

enum class Operation : uint8_t {
  none,
  get_shared,
  get_modified,
  upgrade,
  put_shared,
  put_exclusive,
  put_owned,
  put_modified,
  atomic,
  tensor_reduction,
  flush,
  forward
};

enum class Probe : uint8_t {
  none,
  shared,
  unique,
  clean_invalidate,
  make_invalid,
  back_invalidate
};

enum class Reply : uint8_t {
  none,
  shared,
  exclusive,
  owned,
  modified,
  ack,
  nack,
  hit_modified,
  hit_owned,
  hit_shared,
  miss,
  writeback_ack,
  error
};

struct Request {
  uint8_t id = 0;
  uint8_t source = 0;
  bool die = false;
  Operation op = Operation::none;
  uint8_t atomic = 0;
  uint8_t type = 0;
  uint64_t address = 0;
  uint8_t sectors = 0;
  Block data{};
  uint64_t compare = 0;
  uint8_t partition = 0;
  Quality quality = Quality::low;
  bool poison = false;
};

struct Snoop {
  uint8_t id = 0;
  uint8_t target = 0;
  uint16_t receivers = 0;
  Probe op = Probe::none;
  uint64_t address = 0;
  bool data = false;
};

struct Response {
  uint8_t id = 0;
  uint8_t source = 0;
  uint8_t destination = 0;
  Reply op = Reply::none;
  uint8_t grant = 0;
  uint64_t address = 0;
  Block data{};
  uint8_t sectors = 0;
  bool dirty = false;
  bool corrected = false;
  bool uncorrectable = false;
  bool poison = false;
};

/// Three independent coherent endpoint streams, sampled on the same edge.
struct Messages {
  std::optional<Request> request;
  std::optional<Snoop> snoop;
  std::optional<Response> response;
};

struct Ready {
  bool request = false;
  bool snoop = false;
  bool response = false;

  bool any(const Messages& offered) const;
};

bool carries_data(Operation op);
bool carries_data(Reply op);

/// Home slice computed from interleaved 256-byte granules.
uint32_t home(uint64_t address, bool dual_die);

/// Canonical coherence records. The most significant bit is valid.
using RequestBits = Fields<659>;
using SnoopBits = Fields<83>;
using ResponseBits = Fields<592>;

RequestBits pack(const std::optional<Request>& packet);
SnoopBits pack(const std::optional<Snoop>& packet);
ResponseBits pack(const std::optional<Response>& packet);

std::optional<Request> unpack(const RequestBits& bits);
std::optional<Snoop> unpack(const SnoopBits& bits);
std::optional<Response> unpack(const ResponseBits& bits);

} // namespace vortex::b2::noc
