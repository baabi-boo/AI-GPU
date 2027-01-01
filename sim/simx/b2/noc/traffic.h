// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "device.h"

#include <functional>

namespace vortex::b2::noc {

template <typename Packet>
struct Event {
  uint64_t cycle = 0;
  Packet packet;
};

struct Schedule {
  std::vector<Event<Request>> requests;
  std::vector<Event<Snoop>> snoops;
  std::vector<Event<Response>> responses;
};

/// Half-open interval in local run cycles. Each selected upper stream
/// remains backpressured independently of the two other streams.
struct Hold {
  uint64_t first;
  uint64_t end;
  Ready streams;
};

struct Workload {
  std::array<Schedule, 2> transmit;
  std::array<std::vector<Hold>, 2> backpressure;
  uint64_t deadline = 1000000;

  void validate() const;
};

struct Activity {
  uint64_t offered = 0;
  uint64_t admitted = 0;
  uint64_t stalls = 0;
  uint64_t withheld = 0;
};

struct Record {
  Schedule delivered;
  Activity requests;
  Activity snoops;
  Activity responses;
  uint64_t ingress = 0;
  uint64_t egress = 0;
  uint64_t corrected = 0;
  uint64_t uncorrectable = 0;
  uint64_t credit_stalls = 0;
  uint64_t header_errors = 0;
};

struct Report {
  uint64_t elapsed = 0;
  std::array<Record, 2> ports;
};

using Observer = std::function<void(uint64_t, const std::array<Sample, 2>&)>;

/// Host-side driver. A successful run drains both directions including
/// returning credits. A timeout leaves the live platform for inspection.
Report run(Duplex& pair, const Workload& workload, const Observer& observer = {});

} // namespace vortex::b2::noc
