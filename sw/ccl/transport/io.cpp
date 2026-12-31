// SPDX-License-Identifier: Apache-2.0
#include "session.hpp"

#include <cerrno>
#include <climits>
#include <poll.h>
#include <sys/socket.h>

namespace aigpu::ccl::transport::internal {
namespace {

constexpr std::size_t max_piece = 256 * 1024;

bool would_block(int error) {
  return error == EAGAIN || error == EWOULDBLOCK;
}

} // namespace

Connection::Connection(Session& session, Clock::time_point deadline, Traffic& counters) noexcept
    : session_(session)
    , deadline_(deadline)
    , counters_(counters) {}

void Connection::checkpoint() const {
  require(!session_.aborted, Code::aborted, "collective interrupted");
  require(Clock::now() < deadline_, Code::timeout, "collective transaction deadline exceeded");
}

int Connection::descriptor(Rank peer) const {
  invariant(peer < session_.size() && peer != session_.rank, "invalid transport peer");
  return session_.sockets[peer].get();
}

void Connection::wait(int socket, bool writing) {
  using namespace std::chrono;
  const short event = writing ? POLLOUT : POLLIN;
  auto& waits = writing ? counters_.send_waits : counters_.receive_waits;
  for (;;) {
    checkpoint();
    const auto remaining = ceil<milliseconds>(deadline_ - Clock::now()).count();
    if (remaining <= 0) {
      continue;
    }
    const int timeout = remaining > INT_MAX ? INT_MAX : static_cast<int>(remaining);
    pollfd item{socket, event, 0};
    ++waits;
    const int status = ::poll(&item, 1, timeout);
    if (status < 0) {
      const int error = errno;
      if (error == EINTR) {
        continue;
      }
      checkpoint();
      system_error("poll collective socket", error);
    }
    if (!status) {
      continue;
    }
    checkpoint();
    // POLLHUP may accompany a last readable frame. Let recv drain
    // those bytes and report zero itself once the stream is exhausted.
    if (item.revents & event) {
      return;
    }
    require(!(item.revents & (POLLHUP | POLLERR | POLLNVAL)), Code::transport_error,
            "collective peer disconnected during transfer");
  }
}

void Connection::send(Rank peer, const void* data, std::size_t bytes) {
  const auto fd = descriptor(peer);
  const auto* first = static_cast<const std::uint8_t*>(data);
  std::size_t offset = 0;
  while (offset < bytes) {
    checkpoint();
    const auto amount = std::min(bytes - offset, max_piece);
    const auto sent = ::send(fd, first + offset, amount, MSG_DONTWAIT | MSG_NOSIGNAL);
    if (sent > 0) {
      offset += static_cast<std::size_t>(sent);
      counters_.sent_bytes += static_cast<std::uint64_t>(sent);
      continue;
    }
    const int error = errno;
    checkpoint();
    require(sent != 0, Code::transport_error, "collective socket made no write progress");
    if (would_block(error)) {
      wait(fd, true);
    } else if (error != EINTR) {
      system_error("send collective frame", error);
    }
  }
}

void Connection::receive(Rank peer, void* data, std::size_t bytes) {
  const auto fd = descriptor(peer);
  auto* first = static_cast<std::uint8_t*>(data);
  std::size_t offset = 0;
  while (offset < bytes) {
    checkpoint();
    const auto amount = std::min(bytes - offset, max_piece);
    const auto received = ::recv(fd, first + offset, amount, MSG_DONTWAIT);
    if (received > 0) {
      offset += static_cast<std::size_t>(received);
      counters_.received_bytes += static_cast<std::uint64_t>(received);
      continue;
    }
    const int error = errno;
    checkpoint();
    require(received != 0, Code::transport_error, "collective peer closed its stream");
    if (would_block(error)) {
      wait(fd, false);
    } else if (error != EINTR) {
      system_error("receive collective frame", error);
    }
  }
}

} // namespace aigpu::ccl::transport::internal
