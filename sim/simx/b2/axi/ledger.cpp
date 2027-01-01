// SPDX-License-Identifier: Apache-2.0
#include "ledger.h"

namespace vortex::b2::axi::driver {

namespace {

bool same(const Header& left, const Header& right) {
  return left.address == right.address && left.id == right.id && left.length == right.length
      && left.size == right.size && left.burst == right.burst && left.locked == right.locked;
}

} // namespace

bool Pauses::active(uint64_t cycle) {
  while (next_ < intervals_.size() && cycle >= intervals_[next_].end) {
    ++next_;
  }
  return next_ < intervals_.size() && cycle >= intervals_[next_].first;
}

Ledger::Ledger(const Stream& stream, History& report, bool writing)
    : stream_(stream)
    , report_(report)
    , writing_(writing)
    , pauses_(stream.pauses) {
  report.records.resize(stream.transfers.size());
  plans_.reserve(stream.transfers.size());
  for (size_t i = 0; i < stream.transfers.size(); ++i) {
    const auto& transfer = stream.transfers[i];
    auto& record = report.records[i];
    if (!writing) {
      record.data.resize(transfer.bytes);
    }
    const auto& plan = plans_.emplace_back(transfer.address, transfer.bytes, stream.max_burst);
    record.bursts.resize(plan.size());
    for (size_t j = 0; j < plan.size(); ++j) {
      auto segment = plan.segment(j, transfer.id);
      auto& burst = record.bursts[j];
      burst.header = segment.header;
      burst.first = segment.first;
      burst.statuses.resize(writing ? 1 : segment.header.beats());
      order_.push_back({i, j});
    }
  }
}

BurstRecord& Ledger::record(size_t index) {
  auto entry = order_.at(index);
  return report_.records[entry.transfer].bursts[entry.segment];
}

const Transaction& Ledger::transaction(size_t index) const {
  return stream_.transfers.at(order_.at(index).transfer);
}

Payload Ledger::payload(const Cursor& cursor) const {
  auto entry = order_.at(cursor.burst);
  const auto& transfer = stream_.transfers[entry.transfer];
  return plans_[entry.transfer].payload(entry.segment, cursor.beat, transfer.data, transfer.enable);
}

void Ledger::offer(uint64_t cycle, SimChannel<Header>& requests) {
  if (sent_ == order_.size() || cycle < transaction(sent_).release) {
    return;
  }
  if (requests.full()) {
    ++report_.address_stalls;
    return;
  }
  auto& item = record(sent_++);
  requests.send(item.header);
  item.timing.sent = cycle;
}

void Ledger::payload(uint64_t cycle, SimChannel<Payload>& data) {
  if (sent_data_.burst == order_.size()
      || cycle < transaction(sent_data_.burst).payload_release) {
    return;
  }
  if (data.full()) {
    ++report_.data_stalls;
    return;
  }
  auto beat = payload(sent_data_);
  data.send(beat);
  if (beat.last) {
    ++sent_data_.burst;
    sent_data_.beat = 0;
  } else {
    ++sent_data_.beat;
  }
}

void Ledger::data(uint64_t cycle, const Payload& offered, bool ready) {
  auto expected = payload(accepted_data_);
  if (expected.last != offered.last || expected.data != offered.data
      || expected.strobe != offered.strobe) {
    throw std::logic_error("AXI write payload changed");
  }
  if (!ready) {
    return;
  }
  if (accepted_data_.burst >= admitted_) {
    throw std::logic_error("AXI data accepted before write address");
  }
  auto& item = record(accepted_data_.burst);
  if (!accepted_data_.beat) {
    item.first_payload = cycle;
  }
  item.last_payload = cycle;
  if (offered.last) {
    ++accepted_data_.burst;
    accepted_data_.beat = 0;
  } else {
    ++accepted_data_.beat;
  }
}

void Ledger::retire(uint64_t cycle, uint8_t id, Response status, bool last, bool ready) {
  if (retired_.burst >= admitted_ || (writing_ && retired_.burst >= accepted_data_.burst)) {
    throw std::logic_error("AXI reply before burst admission");
  }
  auto& item = record(retired_.burst);
  if (item.header.id != id || last != (retired_.beat + 1 == item.statuses.size())) {
    throw std::logic_error("AXI reply does not match burst");
  }
  if (!ready) {
    return;
  }
  item.statuses[retired_.beat] = status;
  if (last) {
    item.timing.retired = cycle;
    ++retired_.burst;
    retired_.beat = 0;
  } else {
    ++retired_.beat;
  }
}

void Ledger::observe(uint64_t cycle, const Offer& offer, const Return& output) {
  const auto& address = writing_ ? offer.write : offer.read;
  if (address) {
    if (admitted_ >= sent_ || !same(*address, record(admitted_).header)) {
      throw std::logic_error("AXI address changed");
    }
    if (writing_ ? output.write_ready : output.read_ready) {
      record(admitted_++).timing.admitted = cycle;
    }
  }
  if (writing_) {
    if (offer.data) {
      data(cycle, *offer.data, output.data_ready);
    }
    if (output.write) {
      retire(cycle, output.write->id, output.write->status, true, offer.accept_write);
    }
  } else if (output.read) {
    auto& reply = *output.read;
    if (reply.status != Response::okay && reply.data != Beat{}) {
      throw std::logic_error("AXI read error exposed data");
    }
    retire(cycle, reply.id, reply.status, reply.last, offer.accept_read);
  }
}

void Ledger::take(uint64_t cycle, uint8_t id, Response status, bool last, const Beat* data) {
  if (received_.burst > retired_.burst
      || (received_.burst == retired_.burst && received_.beat >= retired_.beat)) {
    throw std::logic_error("AXI reply did not retire");
  }
  auto& item = record(received_.burst);
  if (item.header.id != id || last != (received_.beat + 1 == item.statuses.size())
      || item.statuses.at(received_.beat) != status) {
    throw std::logic_error("AXI retired reply changed");
  }
  if (status != Response::okay) {
    ++report_.failed;
  } else if (data) {
    auto entry = order_.at(received_.burst);
    auto& result = report_.records[entry.transfer].data;
    plans_[entry.transfer].unpack(entry.segment, received_.beat, *data, result);
  }
  if (last) {
    item.timing.received = cycle;
    ++received_.burst;
    received_.beat = 0;
  } else {
    ++received_.beat;
  }
}

void Ledger::receive(uint64_t cycle, SimChannel<ReadReply>& replies) {
  if (replies.empty()) {
    return;
  }
  if (pauses_.active(cycle)) {
    ++report_.response_stalls;
    return;
  }
  auto& reply = replies.peek();
  take(cycle, reply.id, reply.status, reply.last, &reply.data);
  replies.pop();
}

void Ledger::receive(uint64_t cycle, SimChannel<WriteReply>& replies) {
  if (replies.empty()) {
    return;
  }
  if (pauses_.active(cycle)) {
    ++report_.response_stalls;
    return;
  }
  auto& reply = replies.peek();
  take(cycle, reply.id, reply.status, true, nullptr);
  replies.pop();
}

} // namespace vortex::b2::axi::driver
