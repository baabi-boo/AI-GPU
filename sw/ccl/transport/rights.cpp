// SPDX-License-Identifier: Apache-2.0
#include "protocol.hpp"

#include <cerrno>
#include <sys/socket.h>

namespace aigpu::ccl::transport::internal {
namespace {

constexpr std::uint8_t marker = 0xc1;
constexpr auto capacity = CMSG_SPACE(max_ranks * sizeof(int));

/// Receive into fixed storage first. Every installed descriptor must
/// be owned before validating the record or allocating a result vector.
class Received final {
public:
  void collect(msghdr& message) noexcept {
    for (auto* record = CMSG_FIRSTHDR(&message); record;
         record = CMSG_NXTHDR(&message, record)) {
      if (record->cmsg_level != SOL_SOCKET || record->cmsg_type != SCM_RIGHTS
          || record->cmsg_len < CMSG_LEN(0)) {
        valid_ = false;
        continue;
      }
      const auto bytes = record->cmsg_len - CMSG_LEN(0);
      valid_ = valid_ && bytes % sizeof(int) == 0 && count_ == 0;
      for (std::size_t i = 0; i < bytes / sizeof(int); ++i) {
        int fd = -1;
        std::memcpy(&fd, CMSG_DATA(record) + i * sizeof(int), sizeof(fd));
        Descriptor owned(fd);
        if (count_ == descriptors_.size()) {
          valid_ = false;
        } else {
          descriptors_[count_++] = std::move(owned);
        }
      }
    }
    valid_ = valid_ && !(message.msg_flags & (MSG_CTRUNC | MSG_TRUNC));
  }

  Row release(std::size_t expected) {
    require(valid_ && count_ == expected, Code::corrupt_message,
            "unexpected subgroup descriptor count");
    Row row;
    row.reserve(count_);
    for (std::size_t i = 0; i < count_; ++i) {
      row.push_back(std::move(descriptors_[i]));
    }
    return row;
  }

private:
  std::array<Descriptor, max_ranks> descriptors_;
  std::size_t count_ = 0;
  bool valid_ = true;
};

} // namespace

void Connection::send_descriptors(Rank peer, const std::vector<int>& sockets) {
  invariant(!sockets.empty() && sockets.size() < max_ranks, "invalid subgroup descriptor row");
  const auto fd = descriptor(peer);
  const auto bytes = sockets.size() * sizeof(int);
  alignas(cmsghdr) std::array<std::uint8_t, capacity> control{};
  std::uint8_t value = marker;
  iovec body{&value, 1};
  msghdr message{};
  message.msg_iov = &body;
  message.msg_iovlen = 1;
  message.msg_control = control.data();
  message.msg_controllen = CMSG_SPACE(bytes);
  auto* record = CMSG_FIRSTHDR(&message);
  invariant(record != nullptr, "subgroup control buffer too small");
  record->cmsg_level = SOL_SOCKET;
  record->cmsg_type = SCM_RIGHTS;
  record->cmsg_len = CMSG_LEN(bytes);
  std::memcpy(CMSG_DATA(record), sockets.data(), bytes);
  for (;;) {
    checkpoint();
    const auto sent = ::sendmsg(fd, &message, MSG_NOSIGNAL | MSG_DONTWAIT);
    if (sent == 1) {
      ++counters_.sent_bytes;
      return;
    }
    const int error = errno;
    checkpoint();
    require(sent < 0, Code::transport_error, "subgroup descriptor transfer made no progress");
    if (error == EAGAIN || error == EWOULDBLOCK) {
      wait(fd, true);
    } else if (error != EINTR) {
      system_error("send subgroup descriptors", error);
    }
  }
}

Row Connection::receive_descriptors(Rank peer, std::size_t expected) {
  invariant(expected && expected < max_ranks, "invalid subgroup size");
  const auto fd = descriptor(peer);
  alignas(cmsghdr) std::array<std::uint8_t, capacity> control{};
  for (;;) {
    checkpoint();
    std::uint8_t value = 0;
    iovec body{&value, 1};
    msghdr message{};
    message.msg_iov = &body;
    message.msg_iovlen = 1;
    message.msg_control = control.data();
    message.msg_controllen = control.size();
    const auto received = ::recvmsg(fd, &message, MSG_CMSG_CLOEXEC | MSG_DONTWAIT);
    if (received >= 0) {
      Received row;
      row.collect(message);
      checkpoint();
      require(received == 1, Code::transport_error, "subgroup leader closed its stream");
      require(value == marker, Code::corrupt_message, "invalid subgroup descriptor marker");
      ++counters_.received_bytes;
      return row.release(expected);
    }
    const int error = errno;
    checkpoint();
    if (error == EAGAIN || error == EWOULDBLOCK) {
      wait(fd, false);
    } else if (error != EINTR) {
      system_error("receive subgroup descriptors", error);
    }
  }
}

void Transaction::assign(Rank peer, const std::vector<int>& sockets) {
  invariant(operation_ == OperationKind::split, "descriptor assignment outside subgroup creation");
  stream_.send_descriptors(peer, sockets);
}

Row Transaction::accept(Rank peer, std::size_t expected) {
  invariant(operation_ == OperationKind::split, "descriptor import outside subgroup creation");
  return stream_.receive_descriptors(peer, expected);
}

} // namespace aigpu::ccl::transport::internal
