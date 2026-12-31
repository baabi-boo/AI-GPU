// SPDX-License-Identifier: Apache-2.0
#include "vmm_internal.hpp"

namespace aigpu::b2::detail {

namespace {

bool power_of_two(std::size_t value) noexcept {
  return value != 0 && (value & (value - 1)) == 0;
}

std::size_t first_fit(std::size_t lower, std::size_t upper, std::size_t alignment,
                      std::size_t leading, std::size_t required, std::size_t fixed) {
  if (upper - lower < required) {
    return 0;
  }
  const auto first = lower + leading;
  const auto available = upper - lower - required;
  if (fixed) {
    return fixed >= first && fixed - first <= available ? fixed : 0;
  }
  const auto remainder = first % alignment;
  const auto padding = remainder == 0 ? 0 : alignment - remainder;
  return padding <= available ? first + padding : 0;
}

} // namespace

AddressState::AddressState(const Stream& stream, const SpaceOptions& options)
    : options(options)
    , domain(std::make_shared<Domain>(capture_pool(stream)))
    , stream_(stream) {
  require(power_of_two(options.page_size) && options.page_size >= Slab::alignment,
          Code::invalid_argument, "page size must be a power of two of at least 256 bytes");
  require(options.base > 0 && options.base % options.page_size == 0,
          Code::invalid_argument, "address space requires a nonzero page-aligned base");
  check_length(options.bytes);
  checked_add(options.base, options.bytes);
  require(options.mapping_limit > 0 && options.reservation_limit > 0,
          Code::invalid_argument, "address space limits must be positive");
  require(options.fault_capacity <= 1048576, Code::invalid_argument, "fault capacity too large");
  faults_.resize(options.fault_capacity);
}

void AddressState::check_length(std::size_t bytes) const {
  require(bytes && bytes % options.page_size == 0,
          Code::invalid_argument, "expected a positive whole-page byte count");
}

SpaceStats AddressState::stats() const {
  std::lock_guard<std::mutex> lock(mutex_);
  return stats_;
}

std::vector<AddressFault> AddressState::take_faults() {
  std::lock_guard<std::mutex> lock(mutex_);
  std::vector<AddressFault> result;
  result.reserve(fault_count_);
  for (std::size_t i = 0; i < fault_count_; ++i) {
    result.push_back(faults_[(fault_head_ + i) % faults_.size()]);
  }
  fault_count_ = 0;
  fault_head_ = 0;
  return result;
}

std::size_t AddressState::locate(std::size_t bytes, std::size_t alignment, std::size_t leading,
                                 std::size_t trailing, std::size_t fixed) const {
  const auto required = checked_add(checked_add(bytes, leading), trailing);
  const auto end = options.base + options.bytes;
  if (fixed) {
    require(first_fit(options.base, end, alignment, leading, required, fixed) != 0,
            Code::out_of_range, "fixed reservation exceeds address space");
    auto next = reservations_.lower_bound(fixed);
    auto lower = next == reservations_.begin() ? options.base : std::prev(next)->second.upper;
    auto upper = next == reservations_.end() ? end : next->second.lower;
    require(first_fit(lower, upper, alignment, leading, required, fixed) != 0,
            Code::busy, "fixed reservation overlaps a reservation or guard");
    return fixed;
  }
  auto lower = options.base;
  for (const auto& item : reservations_) {
    const auto& prior = item.second;
    const auto address = first_fit(lower, prior.lower, alignment, leading, required, 0);
    if (address) {
      return address;
    }
    lower = prior.upper;
  }
  const auto address = first_fit(lower, end, alignment, leading, required, 0);
  require(address != 0, Code::out_of_memory, "no contiguous virtual range available");
  return address;
}

VirtualRange AddressState::reserve(std::size_t bytes, const ReserveOptions& request) {
  capture_pool(stream_);
  check_length(bytes);
  const auto alignment = request.alignment == 0 ? options.page_size : request.alignment;
  require(power_of_two(alignment) && alignment >= options.page_size,
          Code::invalid_argument, "invalid virtual alignment");
  require(request.address % alignment == 0, Code::invalid_argument, "unaligned fixed address");
  const auto leading = checked_multiply(options.page_size, request.leading_guard_pages);
  const auto trailing = checked_multiply(options.page_size, request.trailing_guard_pages);
  std::lock_guard<std::mutex> lock(mutex_);
  require(stats_.reservations < options.reservation_limit,
          Code::out_of_memory, "reservation limit reached");
  require(last_reservation_ < std::numeric_limits<std::uint64_t>::max(),
          Code::out_of_range, "reservation identity space exhausted");
  const auto address = locate(bytes, alignment, leading, trailing, request.address);
  const auto id = last_reservation_ + 1;
  auto result = VmAccess::range(shared_from_this(), id, address, bytes);
  Reservation record{id, address - leading, address + bytes + trailing, bytes, {}};
  auto inserted = reservations_.emplace(address, std::move(record));
  require(inserted.second, Code::internal_error, "duplicate virtual base");
  last_reservation_ = id;
  ++stats_.reservations;
  stats_.reserved_bytes += bytes;
  stats_.guard_bytes += leading + trailing;
  stats_.peak_reserved_bytes = std::max(stats_.peak_reserved_bytes, stats_.reserved_bytes);
  return result;
}

PhysicalMemory AddressState::allocate(std::size_t bytes) const {
  capture_pool(stream_);
  check_length(bytes);
  return VmAccess::memory(domain, Access::buffer(domain->pool->allocate(bytes)));
}

AddressState::Reservations::const_iterator AddressState::lookup(const VirtualRange& range) const {
  auto it = reservations_.find(VmAccess::base(range));
  if (it == reservations_.end() || it->second.id != range.reservation_id()) {
    return reservations_.end();
  }
  return it;
}

bool AddressState::active(const VirtualRange& range) const {
  std::lock_guard<std::mutex> lock(mutex_);
  return lookup(range) != reservations_.end();
}

void AddressState::validate(const VirtualRange& range) const {
  require(VmAccess::state(range) != nullptr, Code::invalid_handle, "empty virtual range");
  require(VmAccess::state(range).get() == this, Code::wrong_context, "foreign virtual address");
  require(active(range), Code::retired, "released reservation");
}

void AddressState::validate_release(const VirtualRange& range) const {
  validate(range);
  std::lock_guard<std::mutex> lock(mutex_);
  const auto entry = lookup(range);
  require(entry != reservations_.end(), Code::retired, "released reservation");
  require(range.address() == entry->first && range.size() == entry->second.bytes,
          Code::invalid_argument, "release requires the whole reservation");
}

void AddressState::release(const VirtualRange& range, ReleaseMode mode) {
  std::lock_guard<std::mutex> lock(mutex_);
  const auto entry = lookup(range);
  require(entry != reservations_.end(), Code::retired, "released reservation");
  const auto& reservation = entry->second;
  require(mode == ReleaseMode::discard_mappings || reservation.mappings.count() == 0,
          Code::busy, "reservation still mapped");
  stats_.guard_bytes -= reservation.upper - reservation.lower - reservation.bytes;
  stats_.reserved_bytes -= reservation.bytes;
  stats_.mapped_bytes -= reservation.mappings.bytes();
  stats_.mappings -= reservation.mappings.count();
  --stats_.reservations;
  reservations_.erase(entry);
}

std::vector<MappingInfo> AddressState::inspect(const VirtualRange& range) const {
  validate(range);
  std::lock_guard<std::mutex> lock(mutex_);
  const auto entry = lookup(range);
  require(entry != reservations_.end(), Code::retired, "released reservation");
  std::vector<MappingInfo> result;
  entry->second.mappings.visit(range.address(), range.address() + range.size(),
                               [&](std::size_t first, std::size_t size,
                                   Buffer memory, Permission permission) {
    result.push_back({first, size, memory.allocation_id(), memory.offset(), permission});
  });
  return result;
}

} // namespace aigpu::b2::detail

namespace aigpu::b2 {

VirtualRange::VirtualRange(std::shared_ptr<detail::AddressState> state, std::uint64_t reservation,
                           std::size_t base, std::size_t address, std::size_t length)
    : state_(std::move(state))
    , reservation_(reservation)
    , base_(base)
    , address_(address)
    , length_(length) {}

VirtualRange VirtualRange::slice(std::size_t offset, std::size_t size) const {
  detail::require(state_ != nullptr, Code::invalid_handle, "empty virtual range");
  detail::require(active(), Code::retired, "released reservation");
  detail::check_range(length_, offset, size);
  return VirtualRange(state_, reservation_, base_, address_ + offset, size);
}

std::uint64_t VirtualRange::reservation_id() const noexcept {
  return state_ ? reservation_ : 0;
}

std::size_t VirtualRange::address() const noexcept {
  return state_ ? address_ : 0;
}

std::size_t VirtualRange::size() const noexcept {
  return state_ ? length_ : 0;
}

bool VirtualRange::active() const {
  return state_ && state_->active(*this);
}

bool VirtualRange::overlaps(const VirtualRange& other) const noexcept {
  return state_ && state_ == other.state_ && reservation_ == other.reservation_
      && address_ < other.address_ + other.length_ && other.address_ < address_ + length_;
}

PhysicalMemory::PhysicalMemory(std::shared_ptr<const detail::Domain> domain, Buffer buffer)
    : domain_(std::move(domain))
    , buffer_(std::move(buffer)) {}

PhysicalMemory PhysicalMemory::slice(std::size_t offset, std::size_t size) const {
  return PhysicalMemory(domain_, buffer_.slice(offset, size));
}

std::uint64_t PhysicalMemory::allocation_id() const noexcept {
  return buffer_.allocation_id();
}

std::size_t PhysicalMemory::offset() const noexcept {
  return buffer_.offset();
}

std::size_t PhysicalMemory::size() const noexcept {
  return buffer_.size();
}

VirtualSpace::VirtualSpace(const Stream& stream, const SpaceOptions& options)
    : state_(std::make_shared<detail::AddressState>(stream, options)) {}

detail::AddressState& VirtualSpace::checked() const {
  detail::require(state_ != nullptr, Code::invalid_handle, "empty address space");
  return *state_;
}

SpaceOptions VirtualSpace::options() const {
  return checked().options;
}

SpaceStats VirtualSpace::stats() const {
  return checked().stats();
}

std::vector<AddressFault> VirtualSpace::take_faults() const {
  return checked().take_faults();
}

VirtualRange VirtualSpace::reserve(std::size_t bytes, const ReserveOptions& options) const {
  return checked().reserve(bytes, options);
}

PhysicalMemory VirtualSpace::allocate(std::size_t bytes) const {
  return checked().allocate(bytes);
}

std::vector<MappingInfo> VirtualSpace::inspect(const VirtualRange& range) const {
  return checked().inspect(range);
}

Command VirtualSpace::release(VirtualRange range, ReleaseMode mode) const {
  checked().validate_release(range);
  detail::require(mode == ReleaseMode::require_unmapped || mode == ReleaseMode::discard_mappings,
                  Code::invalid_argument, "unknown virtual release mode");
  return detail::Access::controlled(Kind::vm_release, "release reservation", {},
                                    [state = state_, range, mode](Arguments&) {
    state->release(range, mode);
  }, {state_->domain, true});
}

} // namespace aigpu::b2
