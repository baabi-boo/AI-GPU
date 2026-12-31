// SPDX-License-Identifier: Apache-2.0
#include "program.h"

#include <algorithm>
#include <stdexcept>

namespace vortex::b2::axi {

namespace {

void check_limit(uint32_t limit) {
  if (!limit || limit > page / width) {
    throw std::invalid_argument("AXI burst limit must be 1 to 64 beats");
  }
}

void validate_stream(const Stream& stream, uint64_t deadline, bool writing, uint64_t& budget) {
  hbm::Layout layout;
  hbm::Traffic{{}, stream.pauses, deadline}.validate(layout);
  check_limit(stream.max_burst);
  uint64_t release = 0;
  uint64_t earliest = 0;
  for (const auto& transfer : stream.transfers) {
    if (transfer.release < release || transfer.release >= deadline) {
      throw std::invalid_argument("invalid AXI address release");
    }
    release = transfer.release;
    if (writing) {
      if (transfer.data.size() != transfer.bytes || (!transfer.enable.empty()
          && transfer.enable.size() != transfer.bytes) || transfer.payload_release >= deadline) {
        throw std::invalid_argument("invalid AXI payload");
      }
      for (auto enabled : transfer.enable) {
        if (enabled > 1) {
          throw std::invalid_argument("invalid AXI byte enable");
        }
      }
    } else if (!transfer.data.empty() || !transfer.enable.empty() || transfer.payload_release) {
      throw std::invalid_argument("unexpected payload on AXI read");
    }
    hbm::Span span(layout, transfer.address, transfer.bytes);
    if (span.count() > budget || transfer.bytes > hbm::Bytes{}.max_size()
        || span.count() > std::vector<BurstRecord>{}.max_size()) {
      throw std::length_error("AXI transaction report too large");
    }
    budget -= span.count();
    earliest = std::max(earliest, writing ? transfer.payload_release : transfer.release);
    if (span.count() > deadline - earliest) {
      throw std::invalid_argument("insufficient AXI data transfer cycles");
    }
    earliest += span.count();
  }
}

} // namespace

Partition::Partition(uint64_t address, uint64_t bytes, uint32_t limit)
    : span_(hbm::Layout{}, address, bytes)
    , limit_(limit) {
  check_limit(limit);
  // The leading page can begin at any beat. Every subsequent page
  // restarts the burst count, even for nondivisors of 64.
  constexpr uint32_t beats = page / width;
  first_beats_ = std::min(span_.count(), beats - (address / width) % beats);
  first_bursts_ = (first_beats_ + limit - 1) / limit;
  per_page_ = (beats + limit - 1) / limit;
  uint64_t remaining = span_.count() - first_beats_;
  count_ = first_bursts_ + remaining / beats * per_page_
         + (remaining % beats + limit - 1) / limit;
}

Segment Partition::segment(size_t index, uint8_t id) const {
  if (index >= count_) {
    throw std::out_of_range("AXI burst outside transaction");
  }
  uint64_t first = index * limit_;
  if (index >= first_bursts_) {
    index -= first_bursts_;
    first = first_beats_ + index / per_page_ * (page / width) + index % per_page_ * limit_;
  }
  uint64_t aligned = span_.locate(first).beat * width;
  uint64_t room = (page - aligned % page) / width;
  uint64_t beats = std::min({span_.count() - first, room, uint64_t{limit_}});
  return {{aligned, id, static_cast<uint8_t>(beats - 1)}, first};
}

Segment Partition::locate(size_t index, uint32_t beat) const {
  auto block = segment(index, 0);
  if (beat >= block.header.beats()) {
    throw std::out_of_range("AXI beat outside segment");
  }
  return block;
}

Payload Partition::payload(size_t index, uint32_t beat, const hbm::Bytes& data,
                           const hbm::Bytes& enable) const {
  auto block = locate(index, beat);
  auto part = span_.write(block.first + beat, 0, data, enable);
  return {part.data, part.strobe, beat == block.header.length};
}

void Partition::unpack(size_t index, uint32_t beat, const Beat& data,
                       hbm::Bytes& destination) const {
  span_.unpack(locate(index, beat).first + beat, data, destination);
}

uint64_t Program::validate() const {
  hbm::Traffic{{}, pauses, deadline}.validate(hbm::Layout{});
  if (!beat_limit || changes.size() > beat_limit) {
    throw std::length_error("invalid AXI report limit");
  }
  uint64_t budget = beat_limit - changes.size();
  uint64_t release = 0;
  for (const auto& change : changes) {
    if (change.release < release || change.release >= deadline) {
      throw std::invalid_argument("invalid AXI configuration release");
    }
    release = change.release;
  }
  for (const auto& port : ports) {
    validate_stream(port.reads, deadline, false, budget);
    validate_stream(port.writes, deadline, true, budget);
  }
  return beat_limit - budget;
}

} // namespace vortex::b2::axi
