// SPDX-License-Identifier: Apache-2.0
#include "media.h"

#include <algorithm>
#include <limits>
#include <stdexcept>

namespace vortex::b2::hbm {

void MediaTiming::validate() const {
  if (!read || !write || !column_gap || !capacity || !pending || pending > 256) {
    throw std::invalid_argument("invalid HBM service capacity or timing");
  }
}

Media::Media(const Layout& layout, uint32_t channel, const MediaTiming& timing,
             const std::vector<Seed>& seeds, const std::vector<Fault>& faults)
    : layout_(layout)
    , channel_(channel)
    , timing_(timing)
    , open_(layout.geometry().banks) {
  timing.validate();
  if (channel >= layout.geometry().channels || seeds.size() > timing.capacity) {
    throw std::invalid_argument("invalid HBM image or channel");
  }
  returns_.reserve(timing.pending);
  for (const auto& seed : seeds) {
    if (layout.channel(seed.address) != channel
        || !contents_.emplace(seed.address, seed.code).second) {
      throw std::invalid_argument("duplicate or misrouted HBM seed");
    }
  }
  for (const auto& fault : faults) {
    program(fault);
  }
}

void Media::program(const Fault& fault) {
  if (layout_.channel(fault.address) != channel_) {
    throw std::invalid_argument("misrouted HBM fault");
  }
  bool upset = fault.kind == Injection::cell_upset || fault.kind == Injection::read_upset;
  if (upset != (fault.flips != Codeword{})
      || (!upset && fault.kind != Injection::read_error && fault.kind != Injection::write_error)) {
    throw std::invalid_argument("invalid HBM injection kind or bit mask");
  }
  auto& entry = faults_[fault.address];
  auto& target = fault.kind == Injection::write_error ? entry.write : entry.read;
  if (!target.emplace(fault.skip, fault).second) {
    throw std::invalid_argument("multiple faults at one HBM transfer");
  }
}

void Media::reset() {
  cycle_ = next_transfer_ = 0;
  std::fill(open_.begin(), open_.end(), std::nullopt);
  returns_.clear();
  visible_.reset();
  stats_ = {};
}

bool Media::ready(Operation op) const {
  return !transfers_data(op)
      || (cycle_ >= next_transfer_ && returns_.size() < timing_.pending);
}

const Completion* Media::completion() const {
  return visible_ ? &returns_[*visible_].record : nullptr;
}

void Media::validate(const Command& command) const {
  layout_.address(channel_, command.location);
  const auto& row = open_[command.location.bank];
  switch (command.op) {
  case Operation::activate:
  case Operation::refresh:
    if (row) {
      throw std::invalid_argument("HBM activation or refresh with active row");
    }
    break;
  case Operation::precharge:
    if (!row) {
      throw std::invalid_argument("HBM precharge without active row");
    }
    break;
  case Operation::read:
  case Operation::write:
    if (!row || *row != command.location.row) {
      throw std::invalid_argument("HBM column outside the active row");
    }
    layout_.check(Completion{command.token});
    if (layout_.slot(command.token) >= layout_.geometry().slots) {
      throw std::invalid_argument("HBM column references nonexistent reservation");
    }
    for (const auto& pending : returns_) {
      if (pending.record.token == command.token) {
        throw std::invalid_argument("HBM token already pending");
      }
    }
    break;
  default:
    throw std::invalid_argument("unknown HBM command");
  }
}

const Fault* Media::injection(uint64_t address, bool write) {
  auto found = faults_.find(address);
  if (found == faults_.end()) {
    return nullptr;
  }
  auto& entry = found->second;
  uint64_t occurrence = write ? entry.writes++ : entry.reads++;
  const auto& triggers = write ? entry.write : entry.read;
  auto it = triggers.find(occurrence);
  return it == triggers.end() ? nullptr : &it->second;
}

Completion Media::access(const Command& command) {
  uint64_t address = layout_.address(channel_, command.location);
  bool write = command.op == Operation::write;
  stats_.reads += !write;
  stats_.writes += write;
  Completion answer{command.token};
  auto it = contents_.find(address);
  auto fault = injection(address, write);
  bool missing = it == contents_.end();
  bool exhausted = missing && contents_.size() == timing_.capacity;
  stats_.injected += fault != nullptr;
  if (write) {
    if (fault || exhausted) {
      answer.error = true;
    } else {
      contents_[address] = command.payload;
      ++stats_.committed;
    }
  } else if ((missing && !timing_.zero_fill)
             || (fault && fault->kind == Injection::read_error)
             || (fault && fault->kind == Injection::cell_upset && exhausted)) {
    answer.error = true;
  } else {
    if (!missing) {
      answer.payload = it->second;
    }
    if (fault) {
      for (size_t i = 0; i < answer.payload.size(); ++i) {
        answer.payload[i] ^= fault->flips[i];
      }
      if (fault->kind == Injection::cell_upset) {
        contents_[address] = answer.payload;
      }
    }
  }
  return answer;
}

void Media::execute(const Command& command) {
  auto& row = open_[command.location.bank];
  if (command.op == Operation::activate) {
    row = command.location.row;
  } else if (command.op == Operation::precharge) {
    row.reset();
  } else if (transfers_data(command.op)) {
    auto record = access(command);
    stats_.failures += record.error;
    ++stats_.unanswered;
    uint32_t latency = command.op == Operation::read ? timing_.read : timing_.write;
    returns_.push_back({cycle_ + latency, record});
    stats_.peak_returns = std::max<uint64_t>(stats_.peak_returns, returns_.size());
    next_transfer_ = cycle_ + timing_.column_gap;
  }
}

void Media::select() {
  // Earliest due first, issue order on ties. Keep a stalled return
  // stable even if a later transfer has a shorter latency.
  for (size_t i = 0; i < returns_.size(); ++i) {
    if (returns_[i].due <= cycle_ && (!visible_ || returns_[i].due < returns_[*visible_].due)) {
      visible_ = i;
    }
  }
}

bool Media::advance(const Command* command, bool completion_ready) {
  if (cycle_ > std::numeric_limits<uint64_t>::max() - UINT32_MAX) {
    throw std::overflow_error("HBM medium clock exhausted");
  }
  bool accepted = command && ready(command->op);
  if (accepted) {
    validate(*command);
  }
  if (visible_) {
    if (completion_ready) {
      stats_.reordered += *visible_ != 0;
      returns_.erase(returns_.begin() + *visible_);
      visible_.reset();
      ++stats_.delivered;
      --stats_.unanswered;
    } else {
      ++stats_.return_stalls;
    }
  }
  if (accepted) {
    execute(*command);
  }
  ++cycle_;
  if (!visible_) {
    select();
  }
  return accepted;
}

} // namespace vortex::b2::hbm
