// SPDX-License-Identifier: Apache-2.0
#include "guard.h"

#include <algorithm>
#include <limits>
#include <stdexcept>

namespace vortex::b2::hbm {

namespace {

uint64_t bit(uint32_t index) {
  return uint64_t{1} << index;
}

} // namespace

Guard::Guard(const Ownership& ownership)
    : ownership_(ownership)
    , slots_(ownership.config().depth)
    , clients_(ownership.config().clients) {}

void Guard::reset() {
  std::fill(slots_.begin(), slots_.end(), Slot{});
  std::fill(clients_.begin(), clients_.end(), Port{});
  admission_ = dispatch_ = current_ = 0;
  offered_.reset();
  stats_ = {};
}

Guard::Selection Guard::select(const std::vector<Client>& clients) const {
  ownership_.validate(clients);
  Selection result;
  for (uint32_t i = 0; i < slots_.size(); ++i) {
    const auto& slot = slots_[i];
    if (slot.phase == Phase::free) {
      if (!result.free) {
        result.free = i;
      }
      continue;
    }
    result.scrubbing |= slot.access.kind == Kind::scrub;
    const auto& access = clients[slot.owner].access;
    if (access && access->tag == slot.access.tag) {
      result.duplicates |= bit(slot.owner);
    }
  }
  if (result.free) {
    for (uint32_t i = 0; i < clients.size(); ++i) {
      uint32_t c = (admission_ + i) % clients.size();
      const auto& request = clients[c].access;
      if (request && !(result.duplicates & bit(c))
          && (!result.scrubbing || request->kind != Kind::scrub)) {
        result.admitted = c;
        break;
      }
    }
  }
  return result;
}

std::optional<uint32_t> Guard::admission(const std::vector<Client>& clients) const {
  return select(clients).admitted;
}

void Guard::account(const std::vector<Client>& clients, const Selection& selection) {
  for (uint32_t c = 0; c < clients_.size(); ++c) {
    if (!clients[c].access || selection.admitted == c) {
      continue;
    }
    auto& count = clients_[c].stats;
    if (selection.duplicates & bit(c)) {
      ++count.duplicate_stalls;
    } else if (selection.scrubbing && clients[c].access->kind == Kind::scrub) {
      ++count.scrub_stalls;
    } else if (!selection.free) {
      ++count.capacity_stalls;
    } else {
      ++count.contention_stalls;
    }
  }
}

void Guard::allocate(uint32_t index, uint32_t client, const Access& access) {
  auto& slot = slots_[index];
  if (slot.phase != Phase::free) {
    throw std::logic_error("HBM guard overbooked a slot");
  }
  uint32_t epoch = ownership_.next(slot.epoch);
  slot = {};
  slot.epoch = epoch;
  slot.owner = client;
  slot.access = access;
  slot.accepted = stats_.cycles;

  // Construct dependencies after same-edge releases. Excluding done
  // slots also lets data flow past an unrelated stalled consumer.
  for (uint32_t i = 0; i < slots_.size(); ++i) {
    const auto& occupied = slots_[i];
    if (occupied.phase != Phase::free && occupied.phase != Phase::done
        && occupied.access.address == access.address) {
      slot.older |= bit(i);
    }
  }
  switch (access.kind) {
  case Kind::read:
  case Kind::scrub:
    slot.phase = Phase::prepare_read;
    break;
  case Kind::write:
    if (!access.strobe) {
      slot.phase = Phase::local;
    } else {
      slot.phase = access.strobe == UINT64_MAX ? Phase::prepare_write : Phase::prepare_read;
    }
    break;
  case Kind::invalid:
    slot.error = true;
    slot.phase = Phase::local;
    break;
  }
  admission_ = (client + 1) % clients_.size();
  ++clients_[client].stats.accepted;
  clients_[client].stats.dependencies += slot.older != 0;
  ++stats_.live;
  stats_.peak = std::max(stats_.peak, stats_.live);
}

std::optional<Result> Guard::result(uint32_t client) const {
  const auto& output = clients_.at(client).output;
  if (!output) {
    return {};
  }
  const auto& slot = slots_[*output];
  if (slot.phase != Phase::done || slot.owner != client) {
    throw std::logic_error("HBM guard lost response ownership");
  }
  Result value{slot.access.kind, slot.access.tag};
  value.corrected = slot.corrected;
  value.error = slot.error;
  if (value.kind == Kind::read && !value.error) {
    value.data = slot.access.data;
  }
  return value;
}

void Guard::publish(uint32_t client, bool ready) {
  auto& port = clients_[client];
  if (port.output) {
    if (!ready) {
      ++port.stats.response_stalls;
      return;
    }
    auto& done = slots_[*port.output];
    ++port.stats.retired;
    port.stats.failed += done.error;
    port.stats.corrected += done.corrected;
    port.stats.max_latency = std::max(port.stats.max_latency, stats_.cycles - done.accepted);
    done.phase = Phase::free;
    --stats_.live;
    port.output.reset();
  }
  for (uint32_t offset = 0; offset < slots_.size(); ++offset) {
    auto index = (port.cursor + offset) % slots_.size();
    const auto& candidate = slots_[index];
    if (candidate.owner == client && candidate.phase == Phase::done) {
      port.output = index;
      port.cursor = (index + 1) % slots_.size();
      break;
    }
  }
}

uint64_t Guard::dispatch() {
  for (uint32_t offset = 0; offset < slots_.size(); ++offset) {
    uint32_t index = (dispatch_ + offset) % slots_.size();
    auto& slot = slots_[index];
    if (slot.older) {
      continue;
    }
    if (slot.phase == Phase::local) {
      ++stats_.local;
      slot.phase = Phase::done;
      dispatch_ = (index + 1) % slots_.size();
      return bit(index);
    }
    bool write = slot.phase == Phase::prepare_write;
    if (write || slot.phase == Phase::prepare_read) {
      current_ = index;
      dispatch_ = (index + 1) % slots_.size();
      uint32_t tag = ownership_.encode({slot.epoch, write, index});
      offered_ = Request{slot.access.address, tag, write, write ? slot.access.data : Beat{}};
      break;
    }
  }
  return 0;
}

std::optional<uint32_t> Guard::forward(bool ready) {
  if (!ready) {
    ++stats_.native_stalls;
    return {};
  }
  auto& slot = slots_[current_];
  slot.phase = offered_->write ? Phase::wait_write : Phase::wait_read;
  stats_.writes += offered_->write;
  stats_.reads += !offered_->write;
  offered_.reset();
  return current_;
}

uint64_t Guard::complete(const Response& reply, Identity id, std::optional<uint32_t> issued) {
  auto pending = id.write ? Phase::wait_write : Phase::wait_read;
  if (id.slot >= slots_.size() || slots_[id.slot].epoch != id.generation
      || slots_[id.slot].phase != pending) {
    ++stats_.unowned_replies;
    return 0;
  }
  auto& slot = slots_[id.slot];
  if (reply.write != id.write) {
    ++stats_.direction_mismatches;
    slot.suspect = true;
    return 0;
  }

  stats_.coincident_replies += issued == id.slot;
  auto& access = slot.access;
  bool failed = reply.error || slot.suspect;
  if (!id.write && !failed) {
    if (access.kind == Kind::write) {
      access.data = merge(reply.data, access.data, access.strobe);
      ++stats_.masked_merges;
    } else {
      access.data = reply.data;
    }
    if (access.kind == Kind::scrub) {
      stats_.scrub_rewrites += reply.corrected;
      stats_.clean_scrubs += !reply.corrected;
    }
    if (access.kind == Kind::write || (access.kind == Kind::scrub && reply.corrected)) {
      slot.corrected = reply.corrected;
      slot.phase = Phase::prepare_write;
      return 0;
    }
  }
  // Correction is reported only after the rewritten beat, if any,
  // commits successfully. A malformed echo suppresses all rewrites.
  slot.corrected = !failed && (id.write ? slot.corrected : reply.corrected);
  slot.error = failed;
  slot.phase = Phase::done;
  return bit(id.slot);
}

std::optional<uint32_t> Guard::advance(const std::vector<Client>& clients,
                                      bool ready, const Response* reply) {
  if (stats_.cycles == std::numeric_limits<uint64_t>::max()) {
    throw std::overflow_error("HBM guard clock exhausted");
  }
  auto choice = select(clients);
  auto identity = reply ? ownership_.decode(reply->tag) : Identity{};
  account(clients, choice);
  for (uint32_t c = 0; c < clients_.size(); ++c) {
    publish(c, clients[c].ready);
  }

  // Dispatch and client publication sample only earlier completions.
  // A proper native echo may coincide with this edge's issue.
  uint64_t local = 0;
  std::optional<uint32_t> issued;
  if (offered_) {
    issued = forward(ready);
  } else {
    local = dispatch();
  }
  uint64_t finished = reply ? complete(*reply, identity, issued) : 0;
  stats_.simultaneous_releases += local && finished;
  if (local || finished) {
    for (auto& slot : slots_) {
      slot.older &= ~(local | finished);
    }
  }
  if (choice.admitted) {
    const auto client = *choice.admitted;
    allocate(*choice.free, client, *clients[client].access);
  }
  ++stats_.cycles;
  return choice.admitted;
}

} // namespace vortex::b2::hbm
