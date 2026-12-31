// SPDX-License-Identifier: Apache-2.0
#include "scheduler.h"

#include <algorithm>
#include <limits>
#include <stdexcept>

namespace vortex::b2::hbm {

Scheduler::Scheduler(const Layout& layout, const Timing& timing)
    : layout_(layout)
    , timing_(timing)
    , banks_(layout.geometry().banks)
    , groups_(layout.geometry().groups)
    , seen_(banks_.size()) {
  timing_.validate(layout.geometry().banks);
  pending_.reserve(layout.geometry().slots);
  reset();
}

void Scheduler::reset() {
  pending_.clear();
  std::fill(banks_.begin(), banks_.end(), Bank{});
  std::fill(groups_.begin(), groups_.end(), Fences{});
  global_ = {};
  activates_.fill(0);
  next_activate_ = 0;
  read_at_ = write_at_ = 0;
  refresh_bank_ = 0;
  due_ = interval(0) - 1;
  cycle_ = 0;
  selected_index_ = 0;
  offered_.reset();
  stats_ = {};
}

uint32_t Scheduler::interval(uint32_t bank) const {
  uint32_t count = layout_.geometry().banks;
  uint32_t period = timing_.refresh_period;
  return period / count + (bank < period % count);
}

Scheduler::Reserve Scheduler::head() const {
  Reserve reserve;
  if (pending_.empty() || cycle_ - pending_.front().admitted <= timing_.age_limit) {
    return reserve;
  }
  const auto& first = pending_.front().work;
  const auto& bank = banks_[first.location.bank];
  reserve.urgent = true;
  if (!bank.refresh) {
    reserve.activate = !bank.open && cycle_ >= bank.activate_at;
    reserve.column = bank.open && *bank.open == first.location.row && cycle_ >= bank.column_at;
    reserve.write = first.write;
  }
  return reserve;
}

bool Scheduler::maintenance() {
  for (uint32_t b = 0; b < banks_.size(); ++b) {
    const auto& bank = banks_[b];
    if (!bank.refresh) {
      continue;
    }
    if (bank.open && cycle_ >= bank.precharge_at) {
      offered_ = Selected{Operation::precharge, {b, 0, 0}, 0};
      ++stats_.refresh_precharges;
      return true;
    }
    if (!bank.open && cycle_ >= bank.activate_at) {
      offered_ = Selected{Operation::refresh, {b, 0, 0}, 0};
      return true;
    }
  }
  return false;
}

std::optional<Operation> Scheduler::eligible(const Work& work, const Reserve& reserve) const {
  const auto b = work.location.bank;
  const auto& bank = banks_[b];
  const auto& group = groups_[b % groups_.size()];
  if (bank.refresh || (due_ == cycle_ && b == refresh_bank_)) {
    return {};
  }
  if (!bank.open) {
    if (!reserve.activate && cycle_ >= bank.activate_at && cycle_ >= global_.activate_at
        && cycle_ >= group.activate_at && cycle_ >= activates_[next_activate_]) {
      return Operation::activate;
    }
  } else if (*bank.open != work.location.row) {
    if (cycle_ >= bank.precharge_at) {
      return Operation::precharge;
    }
  } else if (cycle_ >= bank.column_at && cycle_ >= global_.column_at
             && cycle_ >= group.column_at && cycle_ >= (work.write ? write_at_ : read_at_)
             && (!reserve.column || reserve.write == work.write)) {
    return work.write ? Operation::write : Operation::read;
  }
  return {};
}

void Scheduler::choose() {
  if (maintenance() || pending_.empty()) {
    return;
  }
  const Reserve reserve = head();
  stats_.head_reservations += reserve.activate || reserve.column;
  std::fill(seen_.begin(), seen_.end(), false);
  // Only the oldest entry of a bank is eligible, even when another
  // would hit. Ties are resolved by the queue's current arrival order.
  for (size_t i = 0; i < pending_.size(); ++i) {
    const auto& work = pending_[i].work;
    auto bank = work.location.bank;
    if (seen_[bank]) {
      continue;
    }
    seen_[bank] = true;
    auto op = eligible(work, i ? reserve : Reserve{});
    if (!op) {
      continue;
    }
    bool urgent = i == 0 && reserve.urgent;
    bool data = transfers_data(*op);
    if (!offered_ || data) {
      offered_ = Selected{*op, work.location, work.slot};
      selected_index_ = i;
    }
    if (urgent || data) {
      stats_.urgent_selections += urgent;
      return;
    }
  }
  if (!offered_) {
    ++stats_.waiting_cycles;
  }
}

void Scheduler::activate(Bank& bank, Fences& group, uint32_t row) {
  bank.open = row;
  bank.column_at = cycle_ + timing_.activate_to_column;
  bank.precharge_at = cycle_ + timing_.row_active;
  global_.activate_at = cycle_ + timing_.activate_short;
  group.activate_at = cycle_ + timing_.activate_long;
  activates_[next_activate_] = cycle_ + timing_.four_activates;
  next_activate_ = (next_activate_ + 1) % activates_.size();
}

void Scheduler::transfer(Bank& bank, Fences& group, bool write) {
  uint32_t recovery = write ? timing_.write_recovery : timing_.read_precharge;
  bank.precharge_at = std::max(bank.precharge_at, cycle_ + recovery);
  global_.column_at = cycle_ + timing_.column_short;
  group.column_at = cycle_ + timing_.column_long;
  if (write) {
    read_at_ = cycle_ + timing_.write_to_read;
  } else {
    write_at_ = cycle_ + timing_.read_to_write;
  }
  const auto& entry = pending_.at(selected_index_);
  stats_.max_latency = std::max(stats_.max_latency, cycle_ - entry.admitted);
  stats_.reorders += selected_index_ != 0;
  ++stats_.retired;
  pending_.erase(pending_.begin() + selected_index_);
}

void Scheduler::issue(const Selected& selected) {
  auto b = selected.location.bank;
  auto& bank = banks_[b];
  auto& group = groups_[b % groups_.size()];
  ++stats_.commands[static_cast<size_t>(selected.op)];
  switch (selected.op) {
  case Operation::activate:
    activate(bank, group, selected.location.row);
    break;
  case Operation::precharge:
    bank.open.reset();
    bank.activate_at = cycle_ + timing_.precharge;
    break;
  case Operation::read:
  case Operation::write:
    transfer(bank, group, selected.op == Operation::write);
    break;
  case Operation::refresh:
    bank.refresh = false;
    bank.activate_at = cycle_ + timing_.refresh_recovery;
    break;
  }
}

void Scheduler::advance(const Work* arrival, bool command_ready) {
  if (cycle_ > std::numeric_limits<uint64_t>::max() - UINT32_MAX) {
    throw std::overflow_error("HBM clock exhausted");
  }
  if (arrival) {
    layout_.address(0, arrival->location);
    if (arrival->slot >= layout_.geometry().slots || !ready()) {
      throw std::invalid_argument("invalid or unadmitted HBM work");
    }
  }

  // A held command owns its original queue position. Dequeue only
  // on a column transfer, and leave a bubble before the next offer.
  if (!offered_) {
    choose();
  } else if (command_ready) {
    issue(*offered_);
    offered_.reset();
  } else {
    ++stats_.stalled_commands;
  }

  if (arrival) {
    pending_.push_back({*arrival, cycle_});
    ++stats_.accepted;
    stats_.peak_pending = std::max<uint64_t>(stats_.peak_pending, pending_.size());
  }

  // An old obligation paid at this edge meets its deadline. A new
  // obligation for the same bank is still created independently.
  if (due_ == cycle_) {
    ++stats_.due_refreshes;
    auto& bank = banks_[refresh_bank_];
    stats_.missed_refreshes += bank.refresh;
    bank.refresh = true;
    refresh_bank_ = (refresh_bank_ + 1) % layout_.geometry().banks;
    due_ += interval(refresh_bank_);
  }
  ++cycle_;
}

} // namespace vortex::b2::hbm
