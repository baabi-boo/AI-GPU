// SPDX-License-Identifier: Apache-2.0
#include "session.hpp"

#include <cerrno>
#include <climits>
#include <fcntl.h>
#include <set>
#include <sys/socket.h>
#include <sys/stat.h>
#include <system_error>
#include <unistd.h>
#include <utility>

namespace aigpu::ccl::transport::internal {

[[noreturn]] void system_error(const char* operation, int error) {
  const std::error_code code(error, std::generic_category());
  throw Error(Code::transport_error, std::string(operation) + ": " + code.message());
}

Descriptor::Descriptor(int value) noexcept
    : value_(value) {}

Descriptor::Descriptor(Descriptor&& other) noexcept
    : value_(std::exchange(other.value_, -1)) {}

Descriptor& Descriptor::operator=(Descriptor&& other) noexcept {
  if (this != &other) {
    Descriptor previous(std::move(*this));
    value_ = std::exchange(other.value_, -1);
  }
  return *this;
}

Descriptor::~Descriptor() {
  // On Linux the descriptor has already been released on EINTR.
  if (value_ >= 0) {
    ::close(value_);
  }
}

int Descriptor::get() const noexcept {
  return value_;
}

void Descriptor::interrupt() const noexcept {
  if (value_ >= 0) {
    ::shutdown(value_, SHUT_RDWR);
  }
}

namespace {

void stream(int fd) {
  int type = 0;
  socklen_t length = sizeof(type);
  if (::getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &length) < 0) {
    system_error("query collective socket type", errno);
  }
  require(length == sizeof(type) && type == SOCK_STREAM, Code::invalid_argument,
          "collective transport requires stream sockets");
  sockaddr_storage address{};
  length = sizeof(address);
  if (::getpeername(fd, reinterpret_cast<sockaddr*>(&address), &length) < 0) {
    system_error("query collective peer", errno);
  }
  require(address.ss_family == AF_UNIX, Code::invalid_argument,
          "collective transport requires local sockets");
}

void capacity(int fd, int size) {
  if (!size) {
    return;
  }
  if (::setsockopt(fd, SOL_SOCKET, SO_SNDBUF, &size, sizeof(size)) < 0
      || ::setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &size, sizeof(size)) < 0) {
    system_error("set collective socket capacity", errno);
  }
}

} // namespace

Row duplicate(Rank rank, const std::vector<int>& descriptors) {
  require(!descriptors.empty() && descriptors.size() <= max_ranks,
          Code::invalid_rank, "invalid descriptor vector length");
  detail::check_rank(rank, descriptors.size());
  require(descriptors[rank] == -1, Code::invalid_argument, "local descriptor must be -1");
  Row sockets(descriptors.size());
  std::set<std::pair<dev_t, ino_t>> identities;
  for (Rank peer = 0; peer < descriptors.size(); ++peer) {
    if (peer == rank) {
      continue;
    }
    require(descriptors[peer] >= 0, Code::invalid_argument, "missing peer socket");
    const int fd = ::fcntl(descriptors[peer], F_DUPFD_CLOEXEC, 3);
    if (fd < 0) {
      system_error("duplicate collective socket", errno);
    }
    sockets[peer] = Descriptor(fd);
    stream(fd);
    struct stat status{};
    if (::fstat(fd, &status) < 0) {
      system_error("query collective socket identity", errno);
    }
    require(identities.emplace(status.st_dev, status.st_ino).second,
            Code::invalid_argument, "one socket is assigned to several ranks");
  }
  return sockets;
}

void connect_pair(Descriptor& left, Descriptor& right, int bytes) {
  int endpoints[2];
  if (::socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, endpoints) < 0) {
    system_error("create collective socket pair", errno);
  }
  left = Descriptor(endpoints[0]);
  right = Descriptor(endpoints[1]);
  capacity(left.get(), bytes);
  capacity(right.get(), bytes);
}

} // namespace aigpu::ccl::transport::internal

namespace aigpu::ccl::transport {

struct Mesh::State {
  explicit State(Rank ranks)
      : rows(ranks) {
    for (auto& row : rows) {
      row.resize(ranks);
    }
  }

  std::vector<internal::Row> rows;
};

Mesh::Mesh(std::unique_ptr<State> state)
    : state_(std::move(state)) {}

Mesh::Mesh(Mesh&&) noexcept = default;
Mesh& Mesh::operator=(Mesh&&) noexcept = default;
Mesh::~Mesh() = default;

Mesh Mesh::create(Rank ranks, std::size_t socket_bytes) {
  detail::rank_count(ranks);
  detail::require(socket_bytes <= INT_MAX, Code::invalid_argument,
                  "socket capacity must fit an int");
  auto state = std::make_unique<State>(ranks);
  for (Rank rank = 0; rank < ranks; ++rank) {
    for (Rank peer = rank + 1; peer < ranks; ++peer) {
      internal::connect_pair(state->rows[rank][peer], state->rows[peer][rank],
                             static_cast<int>(socket_bytes));
    }
  }
  return Mesh(std::move(state));
}

Rank Mesh::size() const noexcept {
  return state_ ? static_cast<Rank>(state_->rows.size()) : 0;
}

std::vector<int> Mesh::descriptors(Rank rank) const {
  detail::check_rank(rank, size());
  std::vector<int> sockets;
  sockets.reserve(size());
  for (const auto& endpoint : state_->rows[rank]) {
    sockets.push_back(endpoint.get());
  }
  return sockets;
}

void Mesh::close() noexcept {
  state_.reset();
}

} // namespace aigpu::ccl::transport

namespace aigpu::ccl::transport {

std::vector<Communicator> Communicator::local(Rank ranks, std::uint64_t epoch,
                                              Limits limits, std::size_t socket_bytes) {
  detail::require(epoch != 0, Code::invalid_argument, "collective epoch must be nonzero");
  limits.validate();
  auto mesh = Mesh::create(ranks, socket_bytes);
  std::vector<Communicator> sessions;
  sessions.reserve(ranks);
  for (Rank rank = 0; rank < ranks; ++rank) {
    // Transfer the socket rows in place to avoid doubling the process
    // descriptor requirement while constructing a dense communicator.
    auto& row = mesh.state_->rows[rank];
    auto session = std::make_shared<internal::Session>(rank, std::move(row), epoch, limits);
    sessions.push_back(Communicator(std::move(session)));
  }
  return sessions;
}

} // namespace aigpu::ccl::transport
