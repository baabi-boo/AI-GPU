// SPDX-License-Identifier: Apache-2.0
#include "session.hpp"

namespace aigpu::ccl::transport::internal {

Session::Session(Rank rank, Row sockets, std::uint64_t epoch, Limits limits)
    : rank(rank)
    , sockets(std::move(sockets))
    , epoch(epoch)
    , limits(limits) {}

Rank Session::size() const noexcept {
  return static_cast<Rank>(sockets.size());
}

Progress Session::progress() const {
  std::lock_guard<std::mutex> lock(mutex_);
  return {completed_, active_, aborted.load()};
}

std::uint64_t Session::begin() {
  std::lock_guard<std::mutex> lock(mutex_);
  require(!aborted, Code::aborted, "collective session has been aborted");
  require(!active_, Code::invalid_order, "another call owns this rank");
  require(completed_ != UINT64_MAX, Code::resource_limit, "collective sequence exhausted");
  active_ = true;
  return completed_ + 1;
}

void Session::commit() {
  std::lock_guard<std::mutex> lock(mutex_);
  require(!aborted, Code::aborted, "collective interrupted during final decision");
  invariant(active_, "no active transaction to complete");
  ++completed_;
  active_ = false;
}

void Session::fail() noexcept {
  abort();
  std::lock_guard<std::mutex> lock(mutex_);
  active_ = false;
}

void Session::abort() noexcept {
  {
    std::lock_guard<std::mutex> lock(mutex_);
    if (aborted.exchange(true)) {
      return;
    }
  }
  // Keep the descriptors alive. shutdown wakes pollers without allowing
  // concurrent descriptor reuse under a blocked send or receive.
  for (const auto& socket : sockets) {
    socket.interrupt();
  }
}

} // namespace aigpu::ccl::transport::internal

namespace aigpu::ccl::transport {

void Limits::validate() const {
  for (const auto value : {packet_bytes, agreement_bytes, metadata_bytes, gathered_bytes}) {
    detail::require(value > 0 && value <= UINT32_MAX && value <= PTRDIFF_MAX,
                    Code::invalid_argument, "transport limits must fit positive frame lengths");
  }
}

Communicator::Communicator(std::shared_ptr<internal::Session> session)
    : session_(std::move(session)) {}

Communicator Communicator::attach(Rank rank, const std::vector<int>& descriptors,
                                  std::uint64_t epoch, Limits limits) {
  detail::require(epoch != 0, Code::invalid_argument, "collective epoch must be nonzero");
  limits.validate();
  auto sockets = internal::duplicate(rank, descriptors);
  return Communicator(std::make_shared<internal::Session>(rank, std::move(sockets), epoch, limits));
}

const std::shared_ptr<internal::Session>& Communicator::checked() const {
  detail::require(session_ != nullptr, Code::invalid_argument, "empty communicator");
  return session_;
}

Rank Communicator::rank() const {
  return checked()->rank;
}

Rank Communicator::size() const {
  return checked()->size();
}

std::uint64_t Communicator::epoch() const {
  return checked()->epoch;
}

Limits Communicator::limits() const {
  return checked()->limits;
}

Progress Communicator::progress() const {
  return checked()->progress();
}

void Communicator::abort() const {
  checked()->abort();
}

} // namespace aigpu::ccl::transport
