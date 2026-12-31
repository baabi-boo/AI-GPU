// SPDX-License-Identifier: Apache-2.0
#include "connection.hpp"

using namespace aigpu::ccl;
using namespace aigpu::ccl::capi;

aigpuCclStatus aigpuCclGatherRecords(aigpuCclComm handle, const void* input, size_t bytes,
                                     const aigpuCclCall* call, aigpuCclRecords* records) {
  return connected(handle, [&](const auto& comm) {
    auto& output = required(records);
    detail::end_address(input, bytes);
    auto data = comm.gather({input, bytes}, parameters(call));
    output = publish(std::make_shared<const transport::Metadata>(std::move(data)));
  });
}

aigpuCclStatus aigpuCclGetDirectory(aigpuCclRecords records, aigpuCclDirectory* directory) {
  return protect([&] {
    auto& output = required(directory);
    const auto data = lookup<Directory>(records);
    aigpuCclDirectory result{};
    result.size = static_cast<Rank>(data->records.size());
    for (Rank rank = 0; rank < result.size; ++rank) {
      result.lengths[rank] = data->records[rank].size();
    }
    result.report = report(data->report);
    output = result;
  });
}

aigpuCclStatus aigpuCclReadRecord(aigpuCclRecords records, uint32_t rank, void* output,
                                  size_t bytes) {
  return protect([&] {
    const auto data = lookup<Directory>(records);
    require(rank < data->records.size(), Code::invalid_rank, "collective record rank out of range");
    const auto& record = data->records[rank];
    require(bytes == record.size(), Code::invalid_shape, "incorrect collective record length");
    detail::end_address(output, bytes);
    if (bytes) {
      std::memcpy(output, record.data(), bytes);
    }
  });
}

namespace {

void extent(size_t count, size_t expected) {
  require(count == expected, Code::invalid_shape, "incorrect collective metadata array length");
}

void destination(size_t* output, size_t count, aigpuCclReport* result) {
  array(output, count);
  optional_record(result);
  disjoint(result, output, detail::multiply(count, sizeof(size_t)));
}

void store(const transport::Partitions& parts, size_t* output, size_t count, aigpuCclReport* result) {
  detail::invariant(parts.lengths.size() == count, "collective metadata result length mismatch");
  std::copy(parts.lengths.begin(), parts.lengths.end(), output);
  if (result) {
    *result = report(parts.report);
  }
}

} // namespace

aigpuCclStatus aigpuCclLengths(aigpuCclComm handle, size_t local, const aigpuCclCall* call,
                               size_t* lengths, size_t count, aigpuCclReport* result) {
  return connected(handle, [&](const auto& comm) {
    extent(count, comm.size());
    destination(lengths, count, result);
    store(comm.lengths(local, parameters(call)), lengths, count, result);
  });
}

aigpuCclStatus aigpuCclCounts(aigpuCclComm handle, const size_t* destinations, size_t count,
                              const aigpuCclCall* call, size_t* matrix, size_t entries,
                              aigpuCclReport* result) {
  return connected(handle, [&](const auto& comm) {
    extent(count, comm.size());
    extent(entries, detail::multiply(count, count));
    destination(matrix, entries, result);
    disjoint(result, destinations, detail::multiply(count, sizeof(size_t)));
    const auto row = sequence(destinations, count, max_ranks);
    store(comm.counts(row, parameters(call)), matrix, entries, result);
  });
}
