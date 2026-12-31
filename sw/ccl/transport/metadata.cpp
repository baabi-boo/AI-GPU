// SPDX-License-Identifier: Apache-2.0
#include "protocol.hpp"

namespace aigpu::ccl::transport::internal {
namespace {

std::vector<Bytes> collect(Transaction& transaction, Input own) {
  const auto size = transaction.size();
  const auto& limits = transaction.limits();
  Encoder directory(limits.gathered_bytes);
  directory.u32(size);
  std::vector<Bytes> records(size);
  if (own.bytes) {
    records[0].resize(own.bytes);
    std::memcpy(records[0].data(), own.data, own.bytes);
  }
  directory.extent(own.bytes);
  directory.raw(own);
  std::size_t remaining = limits.gathered_bytes - 4 * (size + 1) - own.bytes;
  for (Rank rank = 1; rank < size; ++rank) {
    const auto maximum = std::min(remaining, limits.metadata_bytes);
    auto& row = records[rank];
    row = transaction.variable(rank, Message::metadata, maximum);
    remaining -= row.size();
    directory.extent(row.size());
    directory.raw(view(row));
  }
  const auto packet = std::move(directory).finish();
  for (Rank rank = 1; rank < size; ++rank) {
    transaction.send(rank, Message::directory, view(packet));
  }
  return records;
}

std::vector<Bytes> forward(Transaction& transaction, Input own) {
  const auto& limits = transaction.limits();
  transaction.send(0, Message::metadata, own);
  const auto packet = transaction.variable(0, Message::directory, limits.gathered_bytes);
  Decoder reader(packet);
  require(reader.u32() == transaction.size(), Code::corrupt_message, "directory size mismatch");
  std::vector<Bytes> records(transaction.size());
  for (auto& row : records) {
    const auto bytes = reader.u32();
    require(bytes <= limits.metadata_bytes, Code::resource_limit, "metadata record exceeds limit");
    row = reader.bytes(bytes);
  }
  reader.finish();
  const auto& local = records[transaction.rank()];
  require(local.size() == own.bytes && (!own.bytes || !std::memcmp(local.data(), own.data, own.bytes)),
          Code::corrupt_message, "returned metadata omits local contribution");
  return records;
}

} // namespace

std::vector<Bytes> share(Transaction& transaction, Input local) {
  const auto& limits = transaction.limits();
  const auto overhead = 4 * (transaction.size() + 1);
  require(local.bytes <= limits.metadata_bytes, Code::resource_limit,
          "local metadata record exceeds limit");
  require(overhead <= limits.gathered_bytes && local.bytes <= limits.gathered_bytes - overhead,
          Code::resource_limit, "metadata directory exceeds limit");
  detail::end_address(local.data, local.bytes);
  transaction.initialize();
  return transaction.rank() ? forward(transaction, local) : collect(transaction, local);
}

Partitions partition(Transaction& transaction, const Shape& local, Rank width) {
  require(local.size() == width, Code::invalid_shape, "incorrect partition record length");
  Encoder row(transaction.limits().metadata_bytes);
  for (const auto value : local) {
    row.u64(detail::addressable(value));
  }
  const auto bytes = std::move(row).finish();
  auto records = share(transaction, view(bytes));
  Shape result;
  result.reserve(transaction.size() * width);
  for (const auto& item : records) {
    Decoder reader(item);
    for (Rank i = 0; i < width; ++i) {
      result.push_back(reader.extent());
    }
    reader.finish();
  }
  transaction.synchronize();
  return {std::move(result), transaction.finish()};
}

} // namespace aigpu::ccl::transport::internal

namespace aigpu::ccl::transport {

Metadata Communicator::gather(Input record, Call call) const {
  internal::Transaction transaction(checked(), call, internal::OperationKind::gather);
  auto results = internal::share(transaction, record);
  transaction.synchronize();
  return {std::move(results), transaction.finish()};
}

Partitions Communicator::lengths(std::size_t local, Call call) const {
  internal::Transaction transaction(checked(), call, internal::OperationKind::lengths);
  return internal::partition(transaction, {local}, 1);
}

Partitions Communicator::counts(const Shape& destinations, Call call) const {
  internal::Transaction transaction(checked(), call, internal::OperationKind::counts);
  return internal::partition(transaction, destinations, transaction.size());
}

} // namespace aigpu::ccl::transport
