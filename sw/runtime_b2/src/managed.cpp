// SPDX-License-Identifier: Apache-2.0
#include "managed_internal.hpp"

#include <cstring>

namespace aigpu::b2::detail {

ManagedState::ManagedState(const Stream& stream, std::size_t bytes, const ManagedOptions& options)
    : domain(std::make_shared<Domain>(capture_pool(stream)))
    , stream_(stream)
    , cache_(domain->pool, bytes, options) {}

void ManagedState::check_idle() const {
  require(!executing_ && !cache_.stats().mapped, Code::busy, "managed allocation is in use");
}

ManagedStats ManagedState::stats() const {
  std::lock_guard<std::mutex> lock(mutex_);
  return cache_.stats();
}

std::vector<PageInfo> ManagedState::describe(ManagedRange range) const {
  std::lock_guard<std::mutex> lock(mutex_);
  return cache_.describe(cache_.interval(range));
}

std::uint8_t* ManagedState::map(ManagedRange range, Mode mode) {
  capture_pool(stream_);
  require(mode == Mode::read || mode == Mode::write || mode == Mode::read_write,
          Code::invalid_argument, "invalid host mapping mode");
  std::lock_guard<std::mutex> lock(mutex_);
  check_idle();
  return cache_.map(range, mode);
}

void ManagedState::unmap() noexcept {
  std::lock_guard<std::mutex> lock(mutex_);
  cache_.unmap();
}

void ManagedState::advise(ManagedRange range, Advice advice) {
  std::lock_guard<std::mutex> lock(mutex_);
  check_idle();
  cache_.advise(cache_.interval(range), advice);
}

void ManagedState::prefetch(ManagedRange range, Location target) {
  std::lock_guard<std::mutex> lock(mutex_);
  check_idle();
  cache_.prefetch(cache_.interval(range), target);
}

void ManagedState::flush(ManagedRange range) {
  std::lock_guard<std::mutex> lock(mutex_);
  check_idle();
  cache_.flush(cache_.interval(range), false);
}

void ManagedState::access(ManagedRange range, Mode mode,
                          const ManagedFunction& function, Arguments& buffers) {
  std::vector<Transfer> transfers;
  transfers.emplace_back(mode, range.size);
  auto arguments = Access::arguments(transfers);
  {
    std::lock_guard<std::mutex> lock(mutex_);
    check_idle();
    cache_.prepare(range, transfers.front());
    executing_ = true;
  }
  try {
    function(arguments, buffers);
  } catch (...) {
    std::lock_guard<std::mutex> lock(mutex_);
    executing_ = false;
    throw;
  }
  std::lock_guard<std::mutex> lock(mutex_);
  cache_.commit(range, transfers.front());
  executing_ = false;
}

} // namespace aigpu::b2::detail

namespace aigpu::b2 {

HostMapping::HostMapping(std::shared_ptr<detail::ManagedState> state, std::size_t offset,
                         std::size_t size, Mode mode)
    : state_(std::move(state))
    , data_(state_->map({offset, size}, mode))
    , size_(size)
    , mode_(mode) {}

HostMapping::HostMapping(HostMapping&& other) noexcept
    : state_(std::move(other.state_))
    , data_(std::exchange(other.data_, nullptr))
    , size_(std::exchange(other.size_, 0))
    , mode_(other.mode_) {}

HostMapping& HostMapping::operator=(HostMapping&& other) noexcept {
  if (this != &other) {
    close();
    state_ = std::move(other.state_);
    data_ = std::exchange(other.data_, nullptr);
    size_ = std::exchange(other.size_, 0);
    mode_ = other.mode_;
  }
  return *this;
}

HostMapping::~HostMapping() {
  close();
}

std::size_t HostMapping::size() const noexcept {
  return size_;
}

const std::uint8_t* HostMapping::read() const & {
  detail::require(state_ != nullptr, Code::invalid_handle, "inactive host mapping");
  detail::require(mode_ != Mode::write, Code::access_denied, "write-only host mapping");
  return data_;
}

std::uint8_t* HostMapping::write() & {
  detail::require(state_ != nullptr, Code::invalid_handle, "inactive host mapping");
  detail::require(mode_ != Mode::read, Code::access_denied, "read-only host mapping");
  return data_;
}

void HostMapping::close() noexcept {
  if (state_) {
    state_->unmap();
    state_.reset();
    data_ = nullptr;
    size_ = 0;
  }
}

ManagedBuffer::ManagedBuffer(std::shared_ptr<detail::ManagedState> state, std::size_t offset,
                             std::size_t size)
    : state_(std::move(state))
    , offset_(offset)
    , size_(size) {}

ManagedBuffer ManagedBuffer::allocate(const Stream& stream, std::size_t bytes,
                                      const ManagedOptions& options) {
  return ManagedBuffer(std::make_shared<detail::ManagedState>(stream, bytes, options), 0, bytes);
}

detail::ManagedState& ManagedBuffer::checked() const {
  detail::require(state_ != nullptr, Code::invalid_handle, "empty managed allocation");
  return *state_;
}

ManagedBuffer ManagedBuffer::slice(std::size_t offset, std::size_t size) const {
  checked();
  detail::check_range(size_, offset, size);
  return ManagedBuffer(state_, offset_ + offset, size);
}

std::size_t ManagedBuffer::offset() const noexcept {
  return state_ ? offset_ : 0;
}

std::size_t ManagedBuffer::size() const noexcept {
  return state_ ? size_ : 0;
}

bool ManagedBuffer::overlaps(const ManagedBuffer& other) const noexcept {
  return state_ && state_ == other.state_
      && offset_ < other.offset_ + other.size_ && other.offset_ < offset_ + size_;
}

ManagedStats ManagedBuffer::stats() const {
  return checked().stats();
}

std::vector<PageInfo> ManagedBuffer::pages() const {
  return checked().describe({offset_, size_});
}

HostMapping ManagedBuffer::map(Mode mode) const {
  checked();
  return HostMapping(state_, offset_, size_, mode);
}

Command ManagedBuffer::prefetch(Location target) const {
  auto& state = checked();
  detail::require(target == Location::backing || target == Location::pool,
                  Code::invalid_argument, "unknown managed location");
  return detail::Access::controlled(Kind::managed_prefetch, "managed prefetch", {},
                                    [view = *this, target](Arguments&) {
    view.state_->prefetch({view.offset_, view.size_}, target);
  }, {state.domain, true});
}

Command ManagedBuffer::advise(Advice advice) const {
  auto& state = checked();
  detail::require(advice.preferred == Preference::automatic || advice.preferred == Preference::backing
                  || advice.preferred == Preference::pool,
                  Code::invalid_argument, "unknown managed preference");
  detail::require(advice.preferred != Preference::backing || advice.read_ahead == 0,
                  Code::invalid_argument, "backing preference conflicts with read-ahead");
  return detail::Access::controlled(Kind::managed_advise, "managed advice", {},
                                    [view = *this, advice](Arguments&) {
    view.state_->advise({view.offset_, view.size_}, advice);
  }, {state.domain, true});
}

Command ManagedBuffer::flush() const {
  auto& state = checked();
  return detail::Access::controlled(Kind::managed_flush, "managed flush", {},
                                    [view = *this](Arguments&) {
    view.state_->flush({view.offset_, view.size_});
  }, {state.domain, true});
}

Command ManagedBuffer::access(std::string label, Mode mode, std::vector<Use> buffers,
                              ManagedFunction function) const {
  auto& state = checked();
  detail::require(static_cast<bool>(function), Code::invalid_argument, "missing managed callback");
  return detail::Access::controlled(Kind::managed_access, std::move(label), std::move(buffers),
                                    [view = *this, mode, fn = std::move(function)](Arguments& args) {
    view.state_->access({view.offset_, view.size_}, mode, fn, args);
  }, {state.domain, true}, {{size_, mode}});
}

Command ManagedBuffer::copy_from(Buffer source) const {
  detail::require(size() == source.size(), Code::invalid_argument, "managed copy size");
  return access("copy to managed", Mode::write, {{source, Mode::read}},
                [](Arguments& memory, Arguments& buffers) {
    std::memcpy(memory.write(0), buffers.read(0), memory.size(0));
  });
}

Command ManagedBuffer::copy_to(Buffer destination) const {
  detail::require(size() == destination.size(), Code::invalid_argument, "managed copy size");
  return access("copy from managed", Mode::read, {{destination, Mode::write}},
                [](Arguments& memory, Arguments& buffers) {
    std::memcpy(buffers.write(0), memory.read(0), memory.size(0));
  });
}

Command ManagedBuffer::fill(std::uint8_t value) const {
  return access("managed fill", Mode::write, {}, [value](Arguments& memory, Arguments&) {
    std::memset(memory.write(0), value, memory.size(0));
  });
}

} // namespace aigpu::b2
