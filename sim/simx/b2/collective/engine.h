// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "register.h"
#include "b2/collective/reduction.h"

namespace vortex::b2::noc {

constexpr unsigned collective_groups = 8;

enum class Collective : uint8_t {
  allreduce,
  broadcast,
  reduce_scatter,
  barrier
};

enum class Phase : uint8_t {
  idle,
  gather,
  awaiting,
  upward,
  downward,
  complete
};

struct TreeCommand {
  uint8_t group = 0;
  Collective op = Collective::allreduce;
  Reduction reduction = Reduction::add;
  LaneType type = LaneType::int32;
  uint16_t children = 0;
  uint16_t members = 0;
  Coordinate parent;
  bool root = false;
  uint8_t slice = 0;
  uint8_t depth = 0;
  uint16_t timeout = 0;

  void validate() const;
};

struct Contribution {
  uint8_t group = 0;
  Block payload{};
};

struct TreeInput {
  bool die = false;
  bool ready = true;
  std::optional<TreeCommand> configure;
  std::optional<Contribution> local;
  Link network;
};

struct GroupState {
  Phase phase = Phase::idle;
  uint16_t arrived = 0;
  uint16_t age = 0;
  uint8_t sequence = 0;
  bool local = false;
  bool error = false;
  bool timeout = false;

  bool waiting() const {
    return phase == Phase::gather || phase == Phase::awaiting;
  }

  bool emitting() const {
    return phase == Phase::upward || phase == Phase::downward;
  }
};

struct TreeFlags {
  uint8_t active = 0;
  uint8_t done = 0;
  uint8_t error = 0;
  uint8_t timeout = 0;
};

struct TreeTotals {
  Classes<uint32_t> histogram{};
  uint32_t operations = 0;
  uint32_t arrivals = 0;
  uint32_t barriers = 0;
  uint32_t timeouts = 0;
  uint32_t nan = 0;
  uint32_t ecc = 0;
};

/// Per-site collective state. The local and network inputs are
/// independent strobes. Every operation tests the pre-edge group.
/// If both contribute to one group the network write has priority.
class Collectives {
public:
  explicit Collectives(const Geometry& geometry, uint32_t node = 0);

  void reset();
  void advance(const TreeInput& input);
  bool observes(const Link& link) const;
  const GroupState& group(unsigned index) const;
  TreeFlags flags() const;

  const OutputRegister& output() const {
    return output_;
  }

  const TreeTotals& counters() const {
    return totals_;
  }

  uint16_t limit() const {
    return limit_;
  }

private:
  struct Group {
    TreeCommand command;
    GroupState state;
    Block payload{};
    bool populated = false;
  };

  void configure(const TreeCommand& command);
  void contribute(const Contribution& local, const Collectives& prior);
  void receive(const Flit& flit, const Collectives& prior);
  void expire(const Collectives& prior);
  void emit(bool die, const Collectives& prior);
  void complete(uint8_t index, const Collectives& prior);

  static void schedule(Group& current, const Group& previous);
  static Block fold(const Group& previous, const Block& addition);
  Flit message(const Group& group, bool die) const;

  Geometry geometry_;
  Coordinate site_;
  std::array<Group, collective_groups> groups_{};
  OutputRegister output_;
  TreeTotals totals_;
  uint16_t limit_ = 512;
  uint8_t cursor_ = 0;
  uint8_t done_ = 0;
};

} // namespace vortex::b2::noc
