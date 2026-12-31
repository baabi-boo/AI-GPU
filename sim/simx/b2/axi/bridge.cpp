// SPDX-License-Identifier: Apache-2.0
#include "bridge.h"

namespace vortex::b2::axi {

void Bridge::reset() {
  *this = Bridge(policy_);
}

bool Bridge::busy() const {
  return write_.phase != Phase::idle || read_.phase != Phase::idle;
}

Return Bridge::signals() const {
  Return out;
  out.write_ready = write_.phase == Phase::idle;
  out.data_ready = write_.phase == Phase::payload;
  out.read_ready = read_.phase == Phase::idle;
  if (write_.phase == Phase::respond) {
    out.write = WriteReply{write_.id, write_.status};
  }
  if (read_.phase == Phase::respond) {
    out.read = ReadReply{read_.id, read_status_, read_.data, !read_.remaining};
  }
  return out;
}

void Bridge::Burst::start(const Header& header, Phase next) {
  status = header.status();
  id = header.id;
  address = header.address / width;
  remaining = header.length;
  data = {};
  strobe = 0;
  phase = next;
}

bool Bridge::Burst::next(Phase next) {
  if (remaining == 0) {
    return false;
  }
  --remaining;
  ++address;
  phase = next;
  return true;
}

void Bridge::payload(const Payload& beat) {
  bool partial = beat.strobe && beat.strobe != UINT64_MAX;
  bool malformed = (beat.last != !write_.remaining)
                || (partial && policy_ == Writes::full);
  // Keep the first error, including a decode error on the address.
  if (malformed && write_.status == Response::okay) {
    write_.status = Response::slave;
  }
  if (write_.status != Response::okay || !beat.strobe) {
    if (!write_.next(Phase::payload)) {
      write_.phase = Phase::respond;
    }
    return;
  }
  write_.data = beat.data;
  write_.strobe = beat.strobe;
  write_.phase = Phase::issue;
}

void Bridge::issue(bool accepted) {
  if (accepted) {
    bool writing = request_->kind == Kind::write;
    (writing ? write_ : read_).phase = Phase::wait;
    prefer_write_ = !writing;
    request_.reset();
    return;
  }
  if (request_) {
    return;
  }
  if (write_.phase == Phase::issue && (read_.phase != Phase::issue || prefer_write_)) {
    request_ = Access{Kind::write, write_.address, 1, write_.data, write_.strobe};
  } else if (read_.phase == Phase::issue) {
    request_ = Access{Kind::read, read_.address, 0, {}, 0};
  }
}

void Bridge::complete(const Result& reply, bool write_due, bool read_due) {
  if (reply.kind != Kind::write && reply.kind != Kind::read) {
    fault_ = true;
  }
  if (reply.tag == 1 && write_due) {
    if (reply.kind != Kind::write || reply.error) {
      write_.status = Response::slave;
    }
    fault_ |= reply.kind != Kind::write;
    if (!write_.next(Phase::payload)) {
      write_.phase = Phase::respond;
    }
  } else if (reply.tag == 0 && read_due) {
    fault_ |= reply.kind != Kind::read;
    bool error = reply.error || reply.kind != Kind::read;
    read_status_ = error ? Response::slave : Response::okay;
    read_.data = error ? Beat{} : reply.data;
    read_.phase = Phase::respond;
  } else {
    fault_ = true;
  }
}

void Bridge::advance(const Offer& offer, bool ready, const std::optional<Result>& reply) {
  offer.validate();
  validate_reply(reply);
  Return before = signals();
  issue(request_ && ready);
  bool write_due = write_.phase == Phase::wait;
  bool read_due = read_.phase == Phase::wait;
  if (before.write_ready && offer.write) {
    write_.start(*offer.write, Phase::payload);
  } else if (before.data_ready && offer.data) {
    payload(*offer.data);
  } else if (before.write && offer.accept_write) {
    write_.phase = Phase::idle;
  }

  if (before.read_ready && offer.read) {
    read_.start(*offer.read, Phase::issue);
    read_status_ = read_.status;
    if (read_status_ != Response::okay) {
      read_.phase = Phase::respond;
    }
  } else if (before.read && offer.accept_read) {
    // Invalid headers emit their full declared number of zero replies.
    auto phase = read_.status == Response::okay ? Phase::issue : Phase::respond;
    if (!read_.next(phase)) {
      read_.phase = Phase::idle;
    }
  }
  if (reply) {
    complete(*reply, write_due, read_due);
  }
}

} // namespace vortex::b2::axi
