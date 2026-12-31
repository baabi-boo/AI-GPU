// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "address.hpp"
#include <aigpu/ccl/detail/accumulator.hpp>

namespace aigpu::ccl::resident::abi {

using wire::Accumulator;
using wire::Scalar;

inline bool mapped(Phase phase) {
  return phase == Phase::pack || phase == Phase::publish;
}

inline bool valid(const Dispatch& job, const Scalar& scalar) {
  if (job.schema != version || job.reserved || !job.stamp || !job.ranks || job.ranks > max_ranks
      || !job.elements || job.elements > INT64_MAX || !job.source || !job.destination
      || !job.lanes || !scalar.width() || job.arithmetic > 1 || job.phase > Phase::publish
      || job.overflow > Overflow::reject || job.reduction > Reduction::mean) {
    return false;
  }
  if (mapped(job.phase)) {
    return job.mapping && job.entries && job.entries <= job.elements;
  }
  return job.arithmetic && !job.mapping && !job.entries
      && job.source_bytes % Accumulator::bytes == 0
      && job.source_bytes / Accumulator::bytes == job.elements
      && job.destination_bytes == job.source_bytes;
}

inline Issue convert(const Dispatch& job, const Scalar& scalar, const uint8_t* input,
                     uint8_t* output, Report& report) {
  if (!job.arithmetic) {
    // Transfers preserve all bits, including nonfinite floating codes.
    for (unsigned i = 0; i < scalar.width(); ++i) {
      output[i] = input[i];
    }
    return Issue::none;
  }
  if (job.phase == Phase::pack) {
    float value = 0;
    if (!scalar.read(input, value)) {
      return Issue::non_finite;
    }
    Accumulator::lift(value, job.reduction).store_at(output);
    return Issue::none;
  }
  const auto packet = Accumulator::read(input);
  if (!packet.valid(job.reduction)) {
    return Issue::corrupt_accumulator;
  }
  const auto result = packet.value(job.reduction, job.ranks);
  const auto code = scalar.write(result, job.overflow, output);
  if (code == wire::Conversion::overflow) {
    return Issue::overflow;
  }
  if (code == wire::Conversion::non_finite) {
    return Issue::non_finite;
  }
  report.saturated += code == wire::Conversion::saturated;
  return Issue::none;
}

inline Issue receive(const Dispatch& job, const uint8_t* input, uint8_t* output) {
  const auto incoming = Accumulator::read(input);
  if (!incoming.valid(job.reduction)) {
    return Issue::corrupt_accumulator;
  }
  if (job.phase == Phase::accept) {
    incoming.store_at(output);
    return Issue::none;
  }
  auto existing = Accumulator::read(output);
  if (!existing.valid(job.reduction)) {
    return Issue::corrupt_accumulator;
  }
  existing.merge(job.reduction, incoming);
  if (!existing.valid(job.reduction)) {
    return Issue::corrupt_accumulator;
  }
  existing.store_at(output);
  return Issue::none;
}

inline Issue element(const Dispatch& job, const Scalar& scalar, uint64_t index, Report& report) {
  const auto* source = reinterpret_cast<const uint8_t*>(job.source);
  auto* destination = reinterpret_cast<uint8_t*>(job.destination);
  if (!mapped(job.phase)) {
    const auto offset = index * Accumulator::bytes;
    return receive(job, source + offset, destination + offset);
  }
  const auto* table = reinterpret_cast<const Mapping*>(job.mapping);
  const bool packing = job.phase == Phase::pack;
  const auto tensor_bytes = packing ? job.source_bytes : job.destination_bytes;
  const auto arena_bytes = packing ? job.destination_bytes : job.source_bytes;
  const auto wire_bytes = job.arithmetic ? Accumulator::bytes : scalar.width();
  Address location{};
  if (!locate(table, job.entries, index, scalar.width(), wire_bytes,
              tensor_bytes, arena_bytes, location)) {
    return Issue::bad_mapping;
  }
  const auto input = packing ? location.tensor : location.arena;
  const auto output = packing ? location.arena : location.tensor;
  return convert(job, scalar, source + input, destination + output, report);
}

inline Report compute(const Dispatch& job, uint32_t lane, uint64_t workers) {
  Report report{0, 0, UINT64_MAX, job.stamp, Issue::none};
  const Scalar scalar(job.type);
  if (workers < job.lanes || lane >= job.lanes) {
    report.issue = Issue::bad_geometry;
    return report;
  }
  if (!valid(job, scalar)) {
    report.issue = Issue::bad_shape;
    return report;
  }
  for (uint64_t index = lane; index < job.elements; index += job.lanes) {
    const auto issue = element(job, scalar, index, report);
    if (issue != Issue::none) {
      report.issue = issue;
      report.index = index;
      break;
    }
    ++report.elements;
  }
  return report;
}

} // namespace aigpu::ccl::resident::abi
