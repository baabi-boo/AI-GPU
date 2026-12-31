// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/router/routing.h"

#include <memory>
#include "ringqueue.h"

namespace vortex::b2::noc {

constexpr uint8_t max_packet = 16;

struct Integrity {
  bool header = false;
  bool correctable = false;
  bool uncorrectable = false;
};

/// Router checkers classify the folded syndrome for telemetry. Only
/// the receiving network interface can repair payload bits.
Integrity inspect(const Flit& packet);

struct QueueStatus {
  uint8_t occupancy = 0;
  uint8_t free = 0;
  uint8_t peak = 0;
  bool almost_empty = false;
  bool almost_full = false;
  bool in_flight = false;
  bool cut_through = false;
  bool overflow = false;
  bool underflow = false;
  bool framing = false;
  bool sequence = false;
  bool length = false;
  Integrity integrity;
  uint32_t enqueued = 0;
  uint32_t dequeued = 0;
};

struct IngressStats {
  uint32_t enqueued = 0;
  uint32_t dequeued = 0;
  uint32_t correctable = 0;
  uint32_t uncorrectable = 0;
};

struct Snapshot {
  Fronts heads;
  Channels<QueueStatus> status{};
  uint8_t credits = 0;
  IngressStats totals;
};

class Ingress {
public:
  Ingress(const Geometry& geometry, Direction input);

  void reset();
  bool busy() const;
  Fronts heads() const;
  Snapshot signals(const Link& offered = {}) const;
  void advance(const Link& offered, uint8_t pop);

  uint8_t returns() const {
    return credits_;
  }

  const IngressStats& stats() const {
    return stats_;
  }

private:
  struct Packet {
    uint8_t count = 0;
    uint8_t id = 0;
    uint8_t next = 0;

    void track(const Header& header, bool receiving, bool local, QueueStatus& status);
  };

  struct Channel {
    Packet arriving;
    Packet departing;
    QueueStatus stats;
  };

  void push(size_t c, const Flit& offered);
  void release(size_t c);

  bool local_;
  Channels<RingQueue<Flit>> queues_;
  Channels<Channel> channels_{};
  uint8_t credits_ = 0;
  IngressStats stats_{};
};

} // namespace vortex::b2::noc
