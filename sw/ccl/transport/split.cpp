// SPDX-License-Identifier: Apache-2.0
#include "protocol.hpp"

namespace aigpu::ccl::transport::internal {
namespace {

constexpr std::size_t selection_bytes = 20;
constexpr std::size_t assignment_bytes = 16;

std::vector<Rank> select(Transaction& transaction, std::uint64_t epoch,
                         std::optional<std::uint32_t> color, std::uint32_t key) {
  Encoder writer(selection_bytes);
  writer.u64(epoch);
  writer.u32(color.has_value());
  writer.u32(color.value_or(0));
  writer.u32(key);
  const auto local = std::move(writer).finish();
  const auto directory = share(transaction, view(local));
  std::vector<std::pair<std::uint32_t, Rank>> selected;
  for (Rank rank = 0; rank < transaction.size(); ++rank) {
    Decoder reader(directory[rank]);
    require(reader.u64() == epoch, Code::invalid_order, "subgroup epoch mismatch");
    const auto included = reader.u32();
    const auto group = reader.u32();
    const auto order = reader.u32();
    reader.finish();
    require(included <= 1 && (included || !group), Code::corrupt_message,
            "invalid subgroup membership record");
    if (included && color && group == *color) {
      selected.emplace_back(order, rank);
    }
  }
  std::sort(selected.begin(), selected.end());
  std::vector<Rank> members;
  members.reserve(selected.size());
  for (const auto& item : selected) {
    members.push_back(item.second);
  }
  return members;
}

Communicator lead(Transaction& transaction, const std::vector<Rank>& members, std::uint64_t epoch) {
  const auto size = static_cast<Rank>(members.size());
  auto mesh = Mesh::create(size);
  for (Rank peer = 1; peer < size; ++peer) {
    auto sockets = mesh.descriptors(peer);
    sockets.erase(sockets.begin() + peer);
    Encoder assignment(assignment_bytes);
    assignment.u64(epoch);
    assignment.u32(size);
    assignment.u32(peer);
    const auto packet = std::move(assignment).finish();
    transaction.send(members[peer], Message::subgroup, view(packet));
    transaction.assign(members[peer], sockets);
  }
  return Communicator::attach(0, mesh.descriptors(0), epoch, transaction.limits());
}

Communicator follow(Transaction& transaction, const std::vector<Rank>& members, std::uint64_t epoch) {
  const auto leader = members.front();
  const auto assignment = transaction.receive(leader, Message::subgroup, assignment_bytes);
  Decoder reader(assignment);
  require(reader.u64() == epoch && reader.u32() == members.size(),
          Code::invalid_order, "subgroup assignment mismatch");
  const auto rank = reader.u32();
  reader.finish();
  require(rank && rank < members.size() && members[rank] == transaction.rank(),
          Code::invalid_rank, "subgroup rank assignment mismatch");
  auto descriptors = transaction.accept(leader, members.size() - 1);
  std::vector<int> sockets(members.size(), -1);
  for (Rank peer = 0; peer < sockets.size(); ++peer) {
    if (peer != rank) {
      sockets[peer] = descriptors[peer < rank ? peer : peer - 1].get();
    }
  }
  return Communicator::attach(rank, sockets, epoch, transaction.limits());
}

} // namespace

Subgroup split(Transaction& transaction, std::uint64_t epoch, std::optional<std::uint32_t> color,
               std::uint32_t key) {
  auto members = select(transaction, epoch, color, key);
  transaction.synchronize();
  std::optional<Communicator> child;
  if (color) {
    invariant(!members.empty(), "subgroup omits the creating rank");
    child = members.front() == transaction.rank() ? lead(transaction, members, epoch)
                                                   : follow(transaction, members, epoch);
  }
  transaction.synchronize();
  return {std::move(child), std::move(members), transaction.finish()};
}

} // namespace aigpu::ccl::transport::internal

namespace aigpu::ccl::transport {

Subgroup Communicator::split(std::uint64_t epoch, std::optional<std::uint32_t> color,
                             std::uint32_t key, Call call) const {
  internal::Transaction transaction(checked(), call, internal::OperationKind::split);
  detail::require(epoch && epoch != this->epoch(), Code::invalid_argument,
                  "subgroups require a fresh nonzero epoch");
  return internal::split(transaction, epoch, color, key);
}

} // namespace aigpu::ccl::transport
