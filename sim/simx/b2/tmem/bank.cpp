// SPDX-License-Identifier: Apache-2.0
#include "bank.h"

#include <stdexcept>

namespace vortex::b2::tmem {

namespace {

void check_index(uint16_t index) {
  if (index >= kDepth) {
    throw std::out_of_range("tensor bank address exceeds depth");
  }
}

void sample_read(Read& current, Read requested, bool powered) {
  current.valid = requested.valid && powered;
  if (current.valid) {
    current.address = requested.address;
  }
}

Commit prepare(Source source, const Write& write, uint64_t data) {
  return {source, write.address, encode(data, write.injection)};
}

} // namespace

void BankRequest::validate() const {
  check_index(a.address);
  check_index(b.address);
  check_index(write.address);
  check_index(scrub.address);
}

BankView Bank::observe(const BankRequest& request) const {
  request.validate();
  const auto& write = request.write;
  BankView view;
  view.write_ready = request.powered && !merge_.valid;
  view.scrub_ready = view.write_ready && !write.valid && !request.b.valid &&
                     !scrub_ && !repair_.valid;
  view.a = decode(memory_[a_.address], a_.valid);
  view.b = decode(memory_[b_.address], b_.valid);
  view.auxiliary = decode(memory_[auxiliary_], merge_.valid || scrub_);
  view.scrub_valid = scrub_;
  view.merge_active = merge_.valid;
  view.merge_address = merge_.address;
  view.merges = merges_;
  view.merged_data = merge_bytes(view.auxiliary.word.data, merge_.data, merge_.enable);

  // A previously accepted merge commits even during a power transition.
  // A zero-byte write does not displace a pending scrub writeback.
  if (merge_.valid) {
    view.commit = prepare(Source::Merge, merge_, view.merged_data);
  } else if (request.powered) {
    if (write.valid && write.enable == 0xff) {
      view.commit = prepare(Source::Full, write, write.data);
    } else if ((!write.valid || !write.enable) && repair_.valid) {
      view.commit = prepare(Source::Repair, repair_, repair_.data);
    }
  }
  return view;
}

void Bank::account(const BankRequest& request, const BankView& view) {
  ++activity_.cycles;
  activity_.unpowered += !request.powered;
  activity_.write_stalls += request.write.valid && !view.write_ready;
  activity_.scrub_stalls += request.scrub.valid && !view.scrub_ready;
  activity_.complete_writes += view.commit.source == Source::Full;
  activity_.partial_writes += view.commit.source == Source::Merge;
  activity_.empty_writes += view.write_ready && request.write.valid && !request.write.enable;
  activity_.scrub_writes += view.repairing();
  activity_.injections += view.commit.value.injected;
  for (auto read : {request.a, request.b}) {
    if (request.powered && read.valid) {
      ++activity_.reads;
      activity_.bypassed += view.commit.writes(read.address);
    }
  }
  activity_.reads_checked.sample(view.a);
  activity_.reads_checked.sample(view.b);
  if (view.merge_active) {
    activity_.merge_checked.sample(view.auxiliary);
  } else if (view.scrub_valid) {
    activity_.scrub_checked.sample(view.auxiliary);
  }
}

void Bank::schedule_repair(const BankView& view) {
  if (view.repairing()) {
    repair_.valid = false;
  } else if (repair_.valid && view.commit.writes(repair_.address)) {
    repair_.valid = false;
    ++activity_.scrub_superseded;
  }
  if (!scrub_ || !view.auxiliary.corrected()) {
    return;
  }

  // The correcting read must never overwrite a newer write to its word.
  if (view.commit.writes(auxiliary_)) {
    ++activity_.scrub_superseded;
  } else {
    repair_ = {true, auxiliary_, view.auxiliary.word.data};
  }
}

void Bank::capture(const BankRequest& request, const BankView& view) {
  sample_read(a_, request.a, request.powered);
  sample_read(b_, request.b, request.powered);
  const auto& write = request.write;
  bool partial = view.write_ready && write.valid && write.enable && write.enable != 0xff;
  scrub_ = view.scrub_ready && request.scrub.valid;
  if (partial) {
    merge_ = write;
    auxiliary_ = write.address;
  } else {
    merge_.valid = false;
    if (scrub_) {
      auxiliary_ = request.scrub.address;
    }
  }
}

BankView Bank::advance(const BankRequest& request, bool reset) {
  auto view = observe(request);
  if (reset) {
    // The synchronous memory retains or samples the read addresses even
    // while validity, stored words and controller state are cleared.
    capture(request, view);
    clear();
    return view;
  }

  account(request, view);
  schedule_repair(view);
  if (view.commit.source != Source::None) {
    memory_[view.commit.address] = view.commit.value.word;
  }
  if (view.merge_active) {
    ++merges_;
  }
  capture(request, view);
  return view;
}

void Bank::clear() {
  memory_.fill({});
  a_.valid = false;
  b_.valid = false;
  merge_ = {};
  merge_.enable = 0;
  repair_ = {};
  scrub_ = false;
  merges_ = 0;
  activity_ = {};
}

void Bank::reset() {
  a_ = {};
  b_ = {};
  auxiliary_ = 0;
  clear();
}

} // namespace vortex::b2::tmem
