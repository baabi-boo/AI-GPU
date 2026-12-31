// SPDX-License-Identifier: Apache-2.0
#include "engine.h"

#include "b2/noc/coherence.h"
#include "b2/noc/protection.h"

#include <algorithm>

namespace vortex::b2::noc {

namespace {

constexpr auto reduction_code = static_cast<uint8_t>(Operation::tensor_reduction);

bool faulty_payload(const Flit& flit) {
  auto syndrome = encode(flit).flit.parity ^ flit.parity;
  if (!syndrome) {
    return false;
  }
  bool odd = false;
  while (syndrome) {
    syndrome &= syndrome - 1;
    odd = !odd;
  }
  return !odd;
}

uint8_t identifier(const TreeCommand& command, bool down) {
  const uint8_t depth_check = ((command.depth >> 1) ^ (command.depth >> 2)) & 1;
  return (down << 7) | ((command.depth & 1) << 6)
       | (static_cast<unsigned>(command.op) << 4) | (depth_check << 3) | command.group;
}

} // namespace

void TreeCommand::validate() const {
  if (group >= collective_groups || static_cast<unsigned>(op) > 3
      || static_cast<unsigned>(reduction) > 3 || static_cast<unsigned>(type) > 7
      || parent.x >= 16 || parent.y >= 16 || slice >= 16 || depth >= 8) {
    throw std::invalid_argument("collective command outside wire range");
  }
}

Collectives::Collectives(const Geometry& geometry, uint32_t node)
    : geometry_(geometry)
    , site_(geometry.point(node)) {
  reset();
}

void Collectives::reset() {
  groups_ = {};
  for (uint8_t group = 0; group < groups_.size(); ++group) {
    groups_[group].command.group = group;
  }
  output_ = {};
  totals_ = {};
  limit_ = 512;
  cursor_ = 0;
  done_ = 0;
}

bool Collectives::observes(const Link& link) const {
  if (!link) {
    return false;
  }
  const auto& header = link->header;
  const auto& state = groups_[header.id & 7].state;
  return header.form == Form::single && header.network == Network::request
      && (header.operation == reduction_code || (header.multicast && state.phase != Phase::idle));
}

const GroupState& Collectives::group(unsigned index) const {
  return groups_.at(index).state;
}

TreeFlags Collectives::flags() const {
  TreeFlags flags;
  flags.done = done_;
  for (unsigned i = 0; i < groups_.size(); ++i) {
    const auto& state = groups_[i].state;
    flags.active |= (state.phase != Phase::idle) << i;
    flags.error |= state.error << i;
    flags.timeout |= state.timeout << i;
  }
  return flags;
}

void Collectives::configure(const TreeCommand& command) {
  auto& group = groups_[command.group];
  const auto sequence = group.state.sequence;
  group = {};
  group.command = command;
  group.state.sequence = sequence;
  bool waits = command.op == Collective::broadcast && !command.root;
  group.state.phase = waits ? Phase::awaiting : Phase::gather;
  if (command.timeout) {
    limit_ = command.timeout;
  }
}

void Collectives::schedule(Group& current, const Group& previous) {
  current.state.sequence = (previous.state.sequence + 1) & 15;
  current.state.phase = previous.command.root ? Phase::downward : Phase::upward;
}

Block Collectives::fold(const Group& previous, const Block& addition) {
  if (!previous.populated) {
    return addition;
  }
  const auto& spec = previous.command;
  return reduce(spec.type, spec.reduction, previous.payload, addition);
}

void Collectives::contribute(const Contribution& local, const Collectives& prior) {
  const auto& previous = prior.groups_[local.group];
  if (previous.state.phase != Phase::gather || previous.state.local) {
    return;
  }
  auto& current = groups_[local.group];
  current.state.local = true;
  current.populated = true;
  current.payload = fold(previous, local.payload);
  if (!previous.command.children) {
    schedule(current, previous);
  }
}

void Collectives::complete(uint8_t index, const Collectives& prior) {
  const auto op = prior.groups_[index].command.op;
  const auto bin = static_cast<unsigned>(op);
  groups_[index].state.phase = Phase::complete;
  done_ |= 1u << index;
  // Two different groups can finish on the same edge. The common
  // counter sees one pulse while distinct histogram bins both count.
  totals_.operations = prior.totals_.operations + 1;
  totals_.histogram[bin] = prior.totals_.histogram[bin] + 1;
  if (op == Collective::barrier) {
    totals_.barriers = prior.totals_.barriers + 1;
  }
}

void Collectives::receive(const Flit& flit, const Collectives& prior) {
  const auto& h = flit.header;
  const auto index = h.id & 7;
  const auto source = source_tag(geometry_, h.source);
  const auto& previous = prior.groups_[index];
  const auto& spec = previous.command;
  auto& current = groups_[index];
  ++totals_.arrivals;
  bool fault = faulty_payload(flit);
  totals_.ecc += fault;
  if (source >= max_nodes || h.poison || fault) {
    current.state.error = true;
    return;
  }
  switch (previous.state.phase) {
  case Phase::awaiting:
    if (h.id & 128) {
      current.payload = flit.payload;
      current.populated = true;
      current.state.sequence = (previous.state.sequence + 1) & 15;
      if (spec.children || spec.members) {
        current.state.phase = Phase::downward;
      } else {
        complete(index, prior);
      }
    }
    break;
  case Phase::gather:
    current.state.arrived = previous.state.arrived | (1u << source);
    totals_.nan += has_nan(spec.type, flit.payload);
    if (spec.op == Collective::barrier) {
      for (size_t i = 0; i < current.payload.size(); ++i) {
        current.payload[i] = previous.payload[i] | flit.payload[i];
      }
    } else if (spec.op == Collective::broadcast) {
      current.payload = flit.payload;
    } else {
      current.payload = fold(previous, flit.payload);
    }
    current.populated = true;
    if ((current.state.arrived & spec.children) == spec.children) {
      schedule(current, previous);
    }
    break;
  case Phase::idle:
    current.payload = flit.payload;
    current.populated = true;
    current.command.parent = h.destination;
    current.state.phase = Phase::upward;
    break;
  default:
    break;
  }
}

void Collectives::expire(const Collectives& prior) {
  bool timeout = false;
  for (size_t i = 0; i < groups_.size(); ++i) {
    const auto& state = prior.groups_[i].state;
    auto& current = groups_[i].state;
    if (state.waiting()) {
      if (state.age != UINT16_MAX) {
        current.age = state.age + 1;
      }
      if (!state.timeout && state.age >= prior.limit_) {
        current.timeout = true;
        timeout = true;
      }
    }
  }
  totals_.timeouts += timeout;
}

Flit Collectives::message(const Group& group, bool die) const {
  const auto& spec = group.command;
  bool down = group.state.phase == Phase::downward;
  Flit flit;
  auto& h = flit.header;
  h.form = Form::single;
  h.quality = Quality::high;
  h.die = die;
  h.source = site_;
  h.sequence = group.state.sequence;
  h.operation = reduction_code;
  h.id = identifier(spec, down);
  if (down) {
    h.route = Route::multicast;
    h.destination = site_;
    h.multicast = true;
    h.receivers = spec.members ? spec.members : spec.children;
  } else {
    h.destination = spec.parent;
  }
  if (spec.op == Collective::barrier) {
    auto mask = spec.members | spec.children;
    flit.payload[0] = static_cast<uint8_t>(mask);
    flit.payload[1] = static_cast<uint8_t>(mask >> 8);
  } else if (spec.op == Collective::reduce_scatter && down) {
    std::copy_n(group.payload.begin() + 4 * spec.slice, 4, flit.payload.begin());
  } else {
    flit.payload = group.payload;
  }
  // This interface uses aggregate parity with no compact NIU tag.
  h.parity = parity(h.body() << 3);
  flit.parity = encode(flit).flit.parity;
  return flit;
}

void Collectives::emit(bool die, const Collectives& prior) {
  if (output_.valid) {
    return;
  }
  for (unsigned offset = 0; offset < groups_.size(); ++offset) {
    auto index = (cursor_ + offset) % groups_.size();
    const auto& group = prior.groups_[index];
    if (!group.state.emitting()) {
      continue;
    }
    output_.write(message(group, die));
    cursor_ = (index + 1) % groups_.size();
    bool two_way = group.command.op == Collective::allreduce
                || group.command.op == Collective::barrier;
    if (group.state.phase == Phase::upward && two_way) {
      groups_[index].state.phase = Phase::awaiting;
    } else {
      complete(index, prior);
    }
    return;
  }
}

void Collectives::advance(const TreeInput& input) {
  if (input.configure) {
    input.configure->validate();
  }
  if (input.local && input.local->group >= groups_.size()) {
    throw std::invalid_argument("invalid local collective group");
  }
  if (input.network) {
    input.network->header.body();
  }
  const auto prior = *this;
  done_ = 0;
  if (input.ready) {
    output_.valid = false;
  }
  if (input.configure) {
    configure(*input.configure);
  }
  if (input.local) {
    contribute(*input.local, prior);
  }
  if (prior.observes(input.network)) {
    receive(*input.network, prior);
  }
  expire(prior);
  emit(input.die, prior);
  for (size_t i = 0; i < groups_.size(); ++i) {
    if (prior.groups_[i].state.phase == Phase::complete) {
      auto& group = groups_[i];
      group.state.phase = Phase::idle;
      group.state.arrived = 0;
      group.populated = false;
      group.state.local = false;
    }
  }
}

} // namespace vortex::b2::noc
