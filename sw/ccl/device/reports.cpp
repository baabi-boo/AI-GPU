// SPDX-License-Identifier: Apache-2.0
#include "reports.hpp"
#include "../src/common.hpp"

#include <cstring>

namespace aigpu::ccl::resident::detail {
namespace {

using ccl::detail::add;
using ccl::detail::invariant;
using ccl::detail::require;

[[noreturn]] void fail(abi::Issue issue, std::uint64_t index) {
  const auto location = " at packed element " + std::to_string(index);
  switch (issue) {
  case abi::Issue::non_finite:
    throw Error(Code::non_finite, "nonfinite resident collective value" + location);
  case abi::Issue::corrupt_accumulator:
    throw Error(Code::corrupt_message, "invalid resident reduction packet" + location);
  case abi::Issue::overflow:
    throw Error(Code::overflow, "resident collective result exceeds output range" + location);
  case abi::Issue::bad_mapping:
    throw Error(Code::internal_error, "device rejected resident tensor mapping" + location);
  case abi::Issue::bad_shape:
  case abi::Issue::bad_geometry:
    throw Error(Code::internal_error, "device rejected resident dispatch");
  case abi::Issue::none:
    break;
  }
  throw Error(Code::internal_error, "unknown resident kernel status");
}

} // namespace

std::size_t inspect(const abi::Dispatch& job, const Bytes& bytes) {
  invariant(job.lanes && job.lanes <= job.elements && job.stamp,
            "invalid resident report geometry");
  require(bytes.size() == ccl::detail::multiply<std::size_t>(job.lanes, sizeof(abi::Report)),
          Code::corrupt_message, "incomplete resident status records");
  std::size_t saturated = 0;
  auto issue = abi::Issue::none;
  std::uint64_t earliest = UINT64_MAX;
  for (std::uint32_t lane = 0; lane < job.lanes; ++lane) {
    abi::Report result{};
    std::memcpy(&result, bytes.data() + sizeof(abi::Report) * lane, sizeof(result));
    require(result.stamp == job.stamp, Code::corrupt_message, "stale resident lane report");
    const auto count = (job.elements - 1 - lane) / job.lanes + 1;
    require(result.saturated <= result.elements
            && (!result.saturated || (job.phase == abi::Phase::publish
                && job.arithmetic && job.overflow == Overflow::saturate)),
            Code::corrupt_message, "incorrect resident saturation count");
    if (result.issue == abi::Issue::none) {
      require(result.elements == count && result.index == UINT64_MAX,
              Code::corrupt_message, "incomplete resident lane execution");
      saturated = add(saturated, static_cast<std::size_t>(result.saturated));
      continue;
    }
    if (result.issue == abi::Issue::bad_shape || result.issue == abi::Issue::bad_geometry) {
      fail(result.issue, result.index);
    }
    require(result.elements < count && result.index == lane + result.elements * job.lanes,
            Code::corrupt_message, "incorrect resident failure index");
    if (result.index < earliest) {
      earliest = result.index;
      issue = result.issue;
    }
  }
  if (issue != abi::Issue::none) {
    fail(issue, earliest);
  }
  return saturated;
}

void verify(const Work& expected, const Work& actual) {
  invariant(expected.pack_elements == actual.pack_elements
            && expected.publish_elements == actual.publish_elements
            && expected.accept_elements == actual.accept_elements
            && expected.combine_elements == actual.combine_elements
            && expected.launches == actual.launches, "resident execution diverged from its schedule");
  invariant(expected.send_packets == actual.send_packets
            && expected.receive_packets == actual.receive_packets
            && expected.download_bytes == actual.download_bytes
            && expected.upload_bytes == actual.upload_bytes, "resident transfer accounting mismatch");
}

} // namespace aigpu::ccl::resident::detail
