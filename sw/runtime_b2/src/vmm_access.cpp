// SPDX-License-Identifier: Apache-2.0
#include "vmm_internal.hpp"

#include <cstring>
#include <sstream>

namespace aigpu::b2::detail {

namespace {

bool permitted(Permission permission, Mode mode) noexcept {
  switch (permission) {
  case Permission::none:
    return false;
  case Permission::read:
    return mode == Mode::read;
  case Permission::write:
    return mode == Mode::write;
  case Permission::read_write:
    return true;
  }
  return false;
}

void check_aliases(const std::vector<Segment>& segments, AliasPolicy policy) {
  std::vector<const Segment*> order;
  order.reserve(segments.size());
  for (const auto& segment : segments) {
    if (policy == AliasPolicy::reject || segment.mode != Mode::read) {
      order.push_back(&segment);
    }
  }
  std::sort(order.begin(), order.end(), [](const Segment* a, const Segment* b) {
    if (a->physical.allocation_id() != b->physical.allocation_id()) {
      return a->physical.allocation_id() < b->physical.allocation_id();
    }
    return a->physical.offset() < b->physical.offset();
  });
  std::uint64_t allocation = 0;
  std::size_t writer_end = 0;
  std::size_t end = 0;
  for (const auto* segment : order) {
    const auto& part = segment->physical;
    if (part.allocation_id() != allocation) {
      writer_end = end = 0;
      allocation = part.allocation_id();
    }
    const bool writes = segment->mode != Mode::read;
    require(part.offset() >= (writes ? end : writer_end), Code::invalid_argument,
            "writable virtual arguments alias physical memory");
    end = std::max(end, part.offset() + part.size());
    if (writes) {
      writer_end = end;
    }
  }
}

class AccessPlan {
public:
  AccessPlan(std::shared_ptr<AddressState> state, std::vector<VirtualUse> memory,
             VirtualFunction function, AliasPolicy alias)
      : state_(std::move(state))
      , memory_(std::move(memory))
      , function_(std::move(function))
      , alias_(alias) {}

  void run(Arguments& buffers) const {
    // The scheduler holds the domain for the entire callback and both commit passes.
    const auto segments = state_->resolve(memory_);
    check_aliases(segments, alias_);
    std::vector<Transfer> staging;
    staging.reserve(memory_.size());
    for (const auto& use : memory_) {
      staging.emplace_back(use.mode, use.range.size());
    }
    for (const auto& segment : segments) {
      if (segment.mode != Mode::write) {
        auto* output = staging[segment.argument].bytes.data() + segment.offset;
        std::memcpy(output, data(segment.physical), segment.physical.size());
      }
    }
    auto memory = Access::arguments(staging);
    function_(memory, buffers);
    for (const auto& segment : segments) {
      if (segment.mode != Mode::read) {
        const auto* input = staging[segment.argument].bytes.data() + segment.offset;
        std::memcpy(data(segment.physical), input, segment.physical.size());
      }
    }
  }

private:
  std::shared_ptr<AddressState> state_;
  std::vector<VirtualUse> memory_;
  VirtualFunction function_;
  AliasPolicy alias_;
};

Command make_access(const std::shared_ptr<AddressState>& state, Kind kind, std::string label,
                    std::vector<VirtualUse> memory, std::vector<Use> buffers,
                    VirtualFunction function, AliasPolicy alias = AliasPolicy::reject) {
  require(state != nullptr, Code::invalid_handle, "empty address space");
  require(!memory.empty() && memory.size() <= 1024, Code::invalid_argument, "virtual argument count");
  require(static_cast<bool>(function), Code::invalid_argument, "missing virtual callback");
  std::vector<DynamicUse> dynamic;
  dynamic.reserve(memory.size());
  bool writes = false;
  for (const auto& use : memory) {
    state->validate(use.range);
    writes |= use.mode != Mode::read;
    dynamic.push_back({use.range.size(), use.mode});
  }
  AccessPlan plan(state, std::move(memory), std::move(function), alias);
  return Access::controlled(kind, std::move(label), std::move(buffers),
                            [plan = std::move(plan)](Arguments& args) {
    plan.run(args);
  }, {state->domain, writes}, std::move(dynamic));
}

} // namespace

[[noreturn]] void AddressState::fault(const VirtualUse& use, std::size_t address,
                                      std::size_t argument, Code cause) {
  ++stats_.faults;
  if (!faults_.empty()) {
    AddressFault record{stats_.faults, use.range.reservation_id(), address, argument, use.mode, cause};
    if (fault_count_ == faults_.size()) {
      faults_[fault_head_] = record;
      fault_head_ = (fault_head_ + 1) % faults_.size();
      ++stats_.dropped_faults;
    } else {
      faults_[(fault_head_ + fault_count_) % faults_.size()] = record;
      ++fault_count_;
    }
  }
  std::ostringstream message;
  message << "virtual argument " << argument << " at 0x" << std::hex << address
          << " failed with " << name(cause);
  throw Error(cause, message.str());
}

std::vector<Segment> AddressState::resolve(const std::vector<VirtualUse>& uses) {
  std::lock_guard<std::mutex> lock(mutex_);
  std::vector<Segment> result;
  result.reserve(uses.size());
  for (std::size_t i = 0; i < uses.size(); ++i) {
    const auto& use = uses[i];
    const auto begin = use.range.address();
    const auto entry = lookup(use.range);
    if (entry == reservations_.end()) {
      fault(use, begin, i, Code::retired);
    }
    entry->second.mappings.visit(begin, begin + use.range.size(),
                                 [&](std::size_t first, std::size_t, Buffer memory,
                                     Permission permission) {
      if (memory.size() == 0) {
        fault(use, first, i, Code::unmapped);
      }
      if (!permitted(permission, use.mode)) {
        fault(use, first, i, Code::access_denied);
      }
      result.push_back({i, first - begin, std::move(memory), use.mode});
    });
  }
  return result;
}

} // namespace aigpu::b2::detail

namespace aigpu::b2 {

Command VirtualSpace::access(std::string label, std::vector<VirtualUse> memory,
                             std::vector<Use> buffers, VirtualFunction function) const {
  return detail::make_access(state_, Kind::vm_host, std::move(label), std::move(memory),
                             std::move(buffers), std::move(function));
}

Command VirtualSpace::fill(VirtualRange destination, std::uint8_t value) const {
  return detail::make_access(state_, Kind::vm_fill, "virtual fill", {{destination, Mode::write}}, {},
                             [value](Arguments& memory, Arguments&) {
    std::memset(memory.write(0), value, memory.size(0));
  });
}

Command VirtualSpace::copy(VirtualRange destination, VirtualRange source) const {
  detail::require(destination.size() == source.size(), Code::invalid_argument, "virtual copy size");
  return detail::make_access(state_, Kind::vm_copy, "virtual copy",
                             {{destination, Mode::write}, {source, Mode::read}}, {},
                             [](Arguments& memory, Arguments&) {
    std::memcpy(memory.write(0), memory.read(1), memory.size(0));
  }, detail::AliasPolicy::snapshot_inputs);
}

Command VirtualSpace::copy(VirtualRange destination, Buffer source) const {
  detail::require(destination.size() == source.size(), Code::invalid_argument, "virtual copy size");
  return detail::make_access(state_, Kind::vm_copy, "copy to virtual",
                             {{destination, Mode::write}}, {{source, Mode::read}},
                             [](Arguments& memory, Arguments& buffers) {
    std::memcpy(memory.write(0), buffers.read(0), memory.size(0));
  });
}

Command VirtualSpace::copy(Buffer destination, VirtualRange source) const {
  detail::require(destination.size() == source.size(), Code::invalid_argument, "virtual copy size");
  return detail::make_access(state_, Kind::vm_copy, "copy from virtual",
                             {{source, Mode::read}}, {{destination, Mode::write}},
                             [](Arguments& memory, Arguments& buffers) {
    std::memcpy(buffers.write(0), memory.read(0), memory.size(0));
  });
}

} // namespace aigpu::b2
