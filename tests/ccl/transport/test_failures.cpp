// SPDX-License-Identifier: Apache-2.0
#include "../check.hpp"
#include <aigpu/ccl/transport.hpp>

#include <fcntl.h>
#include <filesystem>
#include <future>
#include <sys/socket.h>
#include <thread>
#include <unistd.h>
#include <zlib.h>

namespace {

using namespace suite;
using namespace aigpu::ccl::transport;
using namespace std::chrono_literals;

void startup() {
  FAILS(Code::invalid_rank, Mesh::create(0));
  FAILS(Code::invalid_rank, Mesh::create(max_ranks + 1));
  FAILS(Code::invalid_argument, Mesh::create(2, SIZE_MAX));
  FAILS(Code::invalid_argument, Communicator::local(1, 0));
  FAILS(Code::invalid_argument, Communicator::attach(0, {-1}, 0));
  FAILS(Code::invalid_argument, Communicator::attach(0, {0}, 5));
  FAILS(Code::invalid_argument, Communicator::attach(1, {-1, -1}, 5));
  FAILS(Code::invalid_rank, Communicator::attach(1, {-1}, 4));
  FAILS(Code::invalid_rank, Communicator::attach(0, {}, 4));
  FAILS(Code::invalid_argument, (Limits{0}).validate());
  FAILS(Code::invalid_argument, (Limits{1, 1, 1, 0}).validate());

  int pipefd[2];
  CHECK(::pipe(pipefd) == 0);
  FAILS(Code::transport_error, Communicator::attach(0, {-1, pipefd[0]}, 1));
  ::close(pipefd[0]);
  ::close(pipefd[1]);
  int datagrams[2];
  CHECK(::socketpair(AF_UNIX, SOCK_DGRAM, 0, datagrams) == 0);
  FAILS(Code::invalid_argument, Communicator::attach(0, {-1, datagrams[0]}, 1));
  ::close(datagrams[0]);
  ::close(datagrams[1]);

  auto mesh = Mesh::create(3);
  auto first = mesh.descriptors(0);
  CHECK(first[0] == -1);
  CHECK(::fcntl(first[1], F_GETFD) & FD_CLOEXEC);
  auto borrowed = ::dup(first[2]);
  CHECK(borrowed >= 0);
  FAILS(Code::invalid_argument, Communicator::attach(0, {-1, first[2], borrowed}, 13));
  CHECK(::close(borrowed) == 0);
  const auto flags = ::fcntl(first[1], F_GETFL);
  {
    auto member = Communicator::attach(0, first, 71);
    CHECK(::fcntl(first[1], F_GETFL) == flags);
    CHECK(!member.progress().active);
  }
  CHECK(::fcntl(first[1], F_GETFL) == flags);
  auto second = std::move(mesh);
  CHECK(mesh.size() == 0 && second.size() == 3);
  FAILS(Code::invalid_rank, second.descriptors(3));
  second.close();
  FAILS(Code::invalid_rank, second.descriptors(0));
}

void lifecycle() {
  auto group = Communicator::local(2, 77);
  auto rank = group[0];
  FAILS(Code::invalid_argument, rank.barrier({1, 0ms}));
  FAILS(Code::invalid_argument, rank.barrier({1, 25h}));
  CHECK(!rank.progress().aborted);
  auto pending = std::async(std::launch::async, [=] {
    FAILS(Code::aborted, rank.barrier({12, 10s}));
  });
  const auto until = std::chrono::steady_clock::now() + 5s;
  while (!group[0].progress().active && std::chrono::steady_clock::now() < until) {
    std::this_thread::yield();
  }
  CHECK(group[0].progress().active);
  FAILS(Code::invalid_order, group[0].barrier());
  CHECK(rank.progress().active && !rank.progress().aborted);
  group[0].abort();
  group[0].abort();
  pending.get();
  CHECK(!rank.progress().active && rank.progress().aborted && !rank.progress().completed);
  FAILS(Code::aborted, group[0].barrier());
  FAILS(Code::transport_error, group[1].barrier({12, 3s}));
  CHECK(group[1].progress().aborted);

  auto idle = Communicator::local(3, 78);
  FAILS(Code::timeout, idle[1].barrier({55, 15ms}));
  CHECK(idle[1].progress().aborted && idle[1].progress().completed == 0);

  auto recovered = Communicator::local(2, 79);
  auto remote = std::async(std::launch::async, [&] { return recovered[1].barrier({123, 5s}); });
  CHECK(recovered[0].barrier({123, 5s}).epoch == 79);
  CHECK(remote.get().sequence == 1);
  CHECK(recovered[0].progress().completed == 1);
  recovered[1].abort();
  FAILS(Code::transport_error, recovered[0].barrier());
  CHECK(recovered[0].progress().completed == 1);
  CHECK(recovered[0].progress().aborted);
}

template <typename Function>
Code failure(Function call) {
  try {
    call();
  } catch (const Error& error) {
    return error.code();
  }
  CHECK(false);
  return Code::internal_error;
}

template <typename Left, typename Right>
void mismatch(Communicator a, Communicator b, Code expected, Left left, Right right) {
  auto worker = std::async(std::launch::async, [&] { return failure([&] { right(b); }); });
  auto first = failure([&] { left(a); });
  auto second = worker.get();
  CHECK(first == expected || second == expected);
  CHECK(first == expected || first == Code::transport_error);
  CHECK(second == expected || second == Code::transport_error);
  CHECK(a.progress().aborted && b.progress().aborted);
  CHECK(!a.progress().active && !b.progress().active);
  CHECK(!a.progress().completed && !b.progress().completed);
}

void disagreement() {
  auto mesh = Mesh::create(2);
  auto first = Communicator::attach(0, mesh.descriptors(0), 7);
  auto second = Communicator::attach(1, mesh.descriptors(1), 8);
  mesh.close();
  auto barrier = [](const auto& rank) { rank.barrier({1, 5s}); };
  mismatch(first, second, Code::invalid_order, barrier, barrier);
  auto pair = Communicator::local(2, 9);
  mismatch(pair[0], pair[1], Code::invalid_order, barrier,
           [](const auto& rank) { rank.barrier({2, 5s}); });
  pair = Communicator::local(2, 10);
  mismatch(pair[0], pair[1], Code::invalid_order, barrier,
           [](const auto& rank) { rank.gather({}, {1, 5s}); });

  auto network2 = network(2);
  const auto plan = TensorPlan::compile(network2, TensorRequest::all_reduce(Type::i8, {2, 6}));
  const Bytes data(12, 5);
  auto run = [&](const auto& rank) { rank.execute(plan, {data.data(), data.size()}, {4, 5s}); };
  for (const auto& other : {
        TensorPlan::compile(network2, TensorRequest::all_reduce(Type::i8, {3, 4})),
        TensorPlan::compile(network2, TensorRequest::all_reduce(Type::i8, {2, 6}, Reduction::mean)),
        TensorPlan::compile(network2, plan.request(), {Algorithm::ring, 16}),
        TensorPlan::compile(Topology::uniform(2, remote), plan.request())}) {
    pair = Communicator::local(2, 23);
    mismatch(pair[0], pair[1], Code::invalid_order, run, [&](const auto& node) {
      node.execute(other, {data.data(), data.size()}, {4, 5s});
    });
  }
  pair = Communicator::local(2, 33);
  mismatch(pair[0], pair[1], Code::invalid_shape, run, [&](const auto& node) {
    node.execute(plan, {}, {4, 5s});
  });
  pair = Communicator::local(2, 34);
  const auto strict = TensorPlan::compile(network2, TensorRequest::all_reduce(
      Type::i8, {12}, Reduction::sum, Overflow::reject));
  const Bytes large(12, 72);
  auto overflow = [&](const auto& rank) { rank.execute(strict, {large.data(), large.size()}, {8, 5s}); };
  mismatch(pair[0], pair[1], Code::overflow, overflow, overflow);
}

void budgets() {
  auto plan = TensorPlan::compile(network(2), TensorRequest::all_reduce(Type::f32, {12}));
  auto complete = Program::prepare(plan);
  CHECK(complete.largest_packet() >= 16);
  FAILS(Code::resource_limit, Program::prepare(plan, complete.agreement_bytes() - 1));
  FAILS(Code::invalid_argument, Program::prepare(plan, 0));
  auto tiny = Communicator::local(2, 1, {15});
  FAILS(Code::resource_limit, tiny[1].execute(complete, {}));
  auto small = Communicator::local(2, 1, {400, 11});
  FAILS(Code::resource_limit, small[1].execute(plan, {}));
  auto one = Communicator::local(1, 2);
  FAILS(Code::invalid_rank, one[0].execute(plan, {}));
  one = Communicator::local(1, 3);
  FAILS(Code::invalid_shape, one[0].counts({1, 2}));
  one = Communicator::local(1, 4);
  FAILS(Code::overflow, one[0].lengths(SIZE_MAX));
  one = Communicator::local(1, 5);
  FAILS(Code::invalid_argument, one[0].gather({nullptr, 1}));
  const Bytes data(9, 0);
  one = Communicator::local(1, 6, {1, 1, 8, 40});
  FAILS(Code::resource_limit, one[0].gather({data.data(), data.size()}));
  auto pair = Communicator::local(2, 7, {1, 1, 9, 28});
  auto gather = [&](const auto& rank) { rank.gather({data.data(), data.size()}, {99, 5s}); };
  mismatch(pair[0], pair[1], Code::resource_limit, gather, gather);
}

// Build independent framing fixtures at the socket boundary. Each packet
// has its own header checksum and payload checksum.
using Header = std::array<std::uint8_t, 64>;

void u32(Header& packet, std::size_t offset, std::uint32_t value) {
  for (unsigned i = 0; i < 4; ++i) {
    packet[offset + i] = static_cast<std::uint8_t>(value >> (i * 8));
  }
}

void seal(Header& frame) {
  u32(frame, 44, 0);
  u32(frame, 44, ::crc32(0, frame.data(), frame.size()));
}

Header header(std::uint8_t kind, const Bytes& data = {}) {
  Header packet{'A', 'G', 'C', 'L', 1, 0, kind, 2};
  packet[8] = 55;
  packet[16] = 1;
  packet[24] = 7;
  packet[32] = 2;
  packet[40] = 1;
  u32(packet, 56, data.size());
  u32(packet, 60, ::crc32(0, data.data(), data.size()));
  seal(packet);
  return packet;
}

template <typename Function>
void invalid_peer(Code expected, Function inject) {
  auto mesh = Mesh::create(2);
  auto endpoint = Communicator::attach(1, mesh.descriptors(1), 55, {8192, 8192, 1024, 4096});
  int fd = mesh.descriptors(0)[1];
  auto put = [fd](const auto& bytes) {
    CHECK(::send(fd, bytes.data(), bytes.size(), MSG_NOSIGNAL) == static_cast<ssize_t>(bytes.size()));
  };
  inject(put, fd);
  FAILS(expected, endpoint.gather({}, {7, 5s}));
  CHECK(endpoint.progress().aborted && !endpoint.progress().completed);
}

void stalled_writer() {
  // Supply the initial hello, but never read the peer's outgoing row.
  // The 64 KiB row exceeds the requested 1 KiB socket buffer.
  auto mesh = Mesh::create(2, 1024);
  auto endpoint = Communicator::attach(1, mesh.descriptors(1), 55);
  auto packet = header(1);
  int fd = mesh.descriptors(0)[1];
  CHECK(::send(fd, packet.data(), packet.size(), MSG_NOSIGNAL)
        == static_cast<ssize_t>(packet.size()));
  Bytes payload(64 * 1024, 0x89);
  FAILS(Code::timeout, endpoint.gather({payload.data(), payload.size()}, {7, 50ms}));
  CHECK(endpoint.progress().aborted && !endpoint.progress().completed);
}

void descriptors(std::uint8_t marker, std::size_t count) {
  auto mesh = Mesh::create(2);
  auto endpoint = Communicator::attach(1, mesh.descriptors(1), 55);
  const auto fd = mesh.descriptors(0)[1];
  auto send = [fd](std::uint8_t kind, const Bytes& data = {}) {
    auto packet = header(kind, data);
    packet[7] = 6; // split
    seal(packet);
    CHECK(::send(fd, packet.data(), packet.size(), MSG_NOSIGNAL)
          == static_cast<ssize_t>(packet.size()));
    if (!data.empty()) {
      CHECK(::send(fd, data.data(), data.size(), MSG_NOSIGNAL)
            == static_cast<ssize_t>(data.size()));
    }
  };
  Bytes directory(52);
  directory[0] = 2;
  for (int i : {4, 28}) {
    directory[i] = 20;     // bytes in selection record
    directory[i + 4] = 56; // epoch
    directory[i + 12] = 1; // participating
    directory[i + 16] = 1; // color
  }
  Bytes assignment(16);
  assignment[0] = 56;
  assignment[8] = 2;
  assignment[12] = 1;
  send(1);
  send(10, directory);
  send(3);
  send(11, assignment);
  alignas(cmsghdr) std::array<unsigned char, CMSG_SPACE(2 * sizeof(int))> control{};
  const int handles[2] = {fd, fd};
  CHECK(count <= 2);
  iovec byte{&marker, 1};
  msghdr message{};
  message.msg_iov = &byte;
  message.msg_iovlen = 1;
  if (count) {
    message.msg_control = control.data();
    message.msg_controllen = CMSG_SPACE(count * sizeof(int));
    auto record = CMSG_FIRSTHDR(&message);
    CHECK(record != nullptr);
    record->cmsg_level = SOL_SOCKET;
    record->cmsg_type = SCM_RIGHTS;
    record->cmsg_len = CMSG_LEN(count * sizeof(int));
    std::memcpy(CMSG_DATA(record), handles, count * sizeof(int));
  }
  CHECK(::sendmsg(fd, &message, MSG_NOSIGNAL) == 1);
  namespace fs = std::filesystem;
  const auto open_descriptors = [] {
    return std::distance(fs::directory_iterator("/proc/self/fd"), fs::directory_iterator());
  };
  const auto before = open_descriptors();
  FAILS(Code::corrupt_message, endpoint.split(56, 1, 0, {7, 5s}));
  CHECK(endpoint.progress().aborted);
  CHECK(open_descriptors() == before);
}

void framing() {
  invalid_peer(Code::corrupt_message, [](auto put, int) {
    auto bad = header(1);
    bad[20] ^= 8;
    put(bad);
  });
  invalid_peer(Code::unsupported, [](auto put, int) {
    auto bad = header(1);
    bad[4] = 2;
    seal(bad);
    put(bad);
  });
  invalid_peer(Code::invalid_rank, [](auto put, int) {
    auto bad = header(1);
    bad[40] = 0;
    seal(bad);
    put(bad);
  });
  invalid_peer(Code::corrupt_message, [](auto put, int) { put(header(1, {8})); });
  invalid_peer(Code::invalid_order, [](auto put, int) { put(header(2)); });
  invalid_peer(Code::transport_error, [](auto put, int fd) {
    put(Bytes{'A', 'G', 'C'});
    CHECK(::shutdown(fd, SHUT_WR) == 0);
  });
  invalid_peer(Code::corrupt_message, [](auto put, int) {
    put(header(1));
    put(header(10, {2, 0, 0, 0}));
    put(Bytes{2, 0, 0, 1});
  });
  invalid_peer(Code::resource_limit, [](auto put, int) {
    put(header(1));
    put(header(10, Bytes(4097)));
  });
  for (const Bytes& record : {Bytes{}, Bytes{3, 0, 0, 0}, Bytes{2, 0, 0, 0, 3, 0, 0, 0},
                              Bytes{2, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 5},
                              Bytes{2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 5}}) {
    invalid_peer(Code::corrupt_message, [&](auto put, int) {
      put(header(1));
      put(header(10, record));
      if (!record.empty()) {
        put(record);
      }
    });
  }
}

} // namespace

int main() {
  startup();
  lifecycle();
  disagreement();
  budgets();
  framing();
  stalled_writer();
  descriptors(0xc1, 0);
  descriptors(0xc1, 2);
  descriptors(0xff, 1);
  return suite::done("transport failure and recovery");
}
