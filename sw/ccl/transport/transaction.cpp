// SPDX-License-Identifier: Apache-2.0
#include "protocol.hpp"

namespace aigpu::ccl::transport::internal {
namespace {

Clock::time_point deadline(Clock::time_point start, Call call) {
  require(call.timeout.count() > 0 && call.timeout <= std::chrono::hours(24),
          Code::invalid_argument, "deadline must be between one millisecond and 24 hours");
  return start + call.timeout;
}

} // namespace

Transaction::Transaction(std::shared_ptr<Session> session, Call call, OperationKind kind)
    : session_(std::move(session))
    , operation_(kind)
    , tag_(call.tag)
    , started_(Clock::now())
    , stream_(*session_, deadline(started_, call), counters_)
    , sequence_(session_->begin()) {}

Transaction::~Transaction() {
  if (!complete_) {
    session_->fail();
  }
}

Rank Transaction::rank() const noexcept {
  return session_->rank;
}

Rank Transaction::size() const noexcept {
  return session_->size();
}

const Limits& Transaction::limits() const noexcept {
  return session_->limits;
}

const Traffic& Transaction::traffic() const noexcept {
  return counters_;
}

void Transaction::checkpoint() const {
  stream_.checkpoint();
}

Identity Transaction::identity(Rank source, Rank destination, Message message,
                               std::uint64_t event) const {
  return {message, operation_, session_->epoch, sequence_, tag_, size(), source, destination, event};
}

void Transaction::send(Rank peer, Message message, Input payload, std::uint64_t event) {
  checkpoint();
  const auto crc = checksum(payload);
  const auto header = encode(identity(rank(), peer, message, event),
                             {static_cast<std::uint32_t>(payload.bytes), crc});
  stream_.send(peer, header.data(), header.size());
  stream_.send(peer, payload.data, payload.bytes);
  ++counters_.sent_frames;
  if (message == Message::data) {
    counters_.sent_payload += payload.bytes;
  }
}

void Transaction::read(Rank peer, Message message, std::uint64_t event, Bytes& response,
                       std::size_t count, bool exact) {
  Header header{};
  stream_.receive(peer, header.data(), header.size());
  const auto body = decode(header, identity(peer, rank(), message, event));
  require(!exact || count == body.bytes, Code::corrupt_message, "incorrect framed payload length");
  require(body.bytes <= count, Code::resource_limit, "incoming record exceeds byte budget");
  response.resize(body.bytes);
  stream_.receive(peer, response.data(), response.size());
  require(checksum(view(response)) == body.checksum, Code::corrupt_message,
          "collective payload checksum mismatch");
  ++counters_.received_frames;
  if (message == Message::data) {
    counters_.received_payload += response.size();
  }
}

Bytes Transaction::receive(Rank peer, Message message, std::size_t bytes) {
  Bytes response;
  read(peer, message, 0, response, bytes, true);
  return response;
}

void Transaction::packet(Rank peer, Bytes& scratch, std::size_t bytes, std::uint64_t event) {
  read(peer, Message::data, event, scratch, bytes, true);
}

Bytes Transaction::variable(Rank peer, Message message, std::size_t limit) {
  Bytes response;
  read(peer, message, 0, response, limit, false);
  return response;
}

void Transaction::initialize() {
  if (sequence_ != 1) {
    return;
  }
  // Verify even connections that this operation never otherwise uses.
  // Every rank visits peers in ascending order. The lower endpoint
  // sends first, so the lowest outstanding pair can always progress.
  for (Rank peer = 0; peer < size(); ++peer) {
    if (rank() < peer) {
      send(peer, Message::hello);
      receive(peer, Message::hello);
    } else if (rank() > peer) {
      receive(peer, Message::hello);
      send(peer, Message::hello);
    }
  }
}

void Transaction::synchronize() {
  if (rank()) {
    send(0, Message::arrive);
    receive(0, Message::release);
    return;
  }
  for (Rank peer = 1; peer < size(); ++peer) {
    receive(peer, Message::arrive);
  }
  for (Rank peer = 1; peer < size(); ++peer) {
    send(peer, Message::release);
  }
}

Report Transaction::finish() {
  checkpoint();
  session_->commit();
  complete_ = true;
  const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - started_);
  return {session_->epoch, sequence_, tag_, static_cast<std::uint64_t>(elapsed.count()), counters_};
}

} // namespace aigpu::ccl::transport::internal

namespace aigpu::ccl::transport {

Report Communicator::barrier(Call call) const {
  internal::Transaction transaction(checked(), call, internal::OperationKind::barrier);
  transaction.initialize();
  transaction.synchronize();
  return transaction.finish();
}

} // namespace aigpu::ccl::transport
