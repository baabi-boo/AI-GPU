// SPDX-License-Identifier: Apache-2.0
#include "traffic.h"

namespace vortex::b2::noc {

namespace {

template <class Packet>
void validate(const std::vector<Event<Packet>>& packets, uint64_t deadline) {
  uint64_t last = 0;
  for (auto& event : packets) {
    if (event.cycle < last || event.cycle >= deadline) {
      throw std::invalid_argument("invalid NoC release cycle");
    }
    last = event.cycle;
    pack(std::optional<Packet>(event.packet));
  }
}

template <class Packet>
class Stream {
public:
  Stream(const std::vector<Event<Packet>>& sends, std::vector<Event<Packet>>& receives,
         Activity& stats, size_t count)
      : sends_(sends)
      , receives_(receives)
      , stats_(stats)
      , expected_(count) {
    receives_.reserve(count);
  }

  void drive(uint64_t cycle, SimChannel<Packet>& sink, SimChannel<Packet>& source, bool take) {
    if (!source.empty()) {
      if (!take) {
        ++stats_.withheld;
      } else {
        if (receives_.size() == expected_) {
          throw std::logic_error("extra NoC delivery");
        }
        receives_.push_back({cycle, source.peek()});
        source.pop();
      }
    }
    if (next_ < sends_.size() && sends_[next_].cycle <= cycle) {
      ++stats_.offered;
      if (sink.try_send(sends_[next_].packet)) {
        ++next_;
      } else {
        ++stats_.stalls;
      }
    }
  }

  bool done() const {
    return next_ == sends_.size() && receives_.size() == expected_;
  }

private:
  const std::vector<Event<Packet>>& sends_;
  std::vector<Event<Packet>>& receives_;
  Activity& stats_;
  size_t expected_;
  size_t next_ = 0;
};

class Driver {
public:
  Driver(const Schedule& sends, const Schedule& receives, const std::vector<Hold>& holds,
         Record& stats)
      : holds_(holds)
      , stats_(stats)
      , requests_(sends.requests, stats.delivered.requests, stats.requests, receives.requests.size())
      , snoops_(sends.snoops, stats.delivered.snoops, stats.snoops, receives.snoops.size())
      , responses_(sends.responses, stats.delivered.responses,
                   stats.responses, receives.responses.size()) {}

  bool drive(uint64_t cycle, Terminal& node) {
    while (hold_ < holds_.size() && cycle >= holds_[hold_].end) {
      ++hold_;
    }
    Ready block;
    if (hold_ < holds_.size() && cycle >= holds_[hold_].first) {
      block = holds_[hold_].streams;
    }
    requests_.drive(cycle, node.ingress.requests, node.egress.requests, !block.request);
    snoops_.drive(cycle, node.ingress.snoops, node.egress.snoops, !block.snoop);
    responses_.drive(cycle, node.ingress.responses, node.egress.responses, !block.response);
    return requests_.done() && snoops_.done() && responses_.done();
  }

  void observe(const Sample& sample, const Transmitter& tx) {
    const auto& input = sample.input.host;
    const auto& output = sample.transmitted;
    const auto& received = sample.received;
    stats_.requests.admitted += output.ready.request && input.request;
    stats_.snoops.admitted += output.ready.snoop && input.snoop;
    stats_.responses.admitted += output.ready.response && input.response;
    stats_.ingress += sample.arrivals.incoming.has_value();
    stats_.egress += output.outgoing.has_value();
    stats_.corrected += received.corrected;
    stats_.uncorrectable += received.uncorrectable;
    stats_.header_errors += monitor(output.outgoing).error;
    for (size_t c = 0; c < virtual_networks; ++c) {
      if (tx.queued(c) && !tx.credits(c)) {
        ++stats_.credit_stalls;
        break;
      }
    }
  }

private:
  const std::vector<Hold>& holds_;
  Record& stats_;
  Stream<Request> requests_;
  Stream<Snoop> snoops_;
  Stream<Response> responses_;
  size_t hold_ = 0;
};

void validate_duplex(const Duplex& pair, const Workload& workload) {
  workload.validate();
  auto& platform = SimPlatform::instance();
  if (!platform.idle() || pair.busy() || !pair.balanced()) {
    throw std::logic_error("NoC workload needs a drained platform with all credits returned");
  }
  if (platform.cycles() > UINT64_MAX - workload.deadline - 4) {
    throw std::overflow_error("NoC run exceeds clock range");
  }
  for (size_t i = 0; i < 2; ++i) {
    pair[i].ingress.check_free();
    pair[i].egress.check_free();
  }
}

} // namespace

void Workload::validate() const {
  if (!deadline || deadline > UINT32_MAX) {
    throw std::invalid_argument("invalid NoC execution deadline");
  }
  for (size_t i = 0; i < transmit.size(); ++i) {
    noc::validate(transmit[i].requests, deadline);
    noc::validate(transmit[i].snoops, deadline);
    noc::validate(transmit[i].responses, deadline);
    uint64_t last = 0;
    for (const auto& hold : backpressure[i]) {
      const auto& streams = hold.streams;
      if (hold.first < last || hold.first >= hold.end || hold.end > deadline
          || !(streams.request || streams.snoop || streams.response)) {
        throw std::invalid_argument("invalid NoC backpressure interval");
      }
      last = hold.end;
    }
  }
}

Report run(Duplex& pair, const Workload& workload, const Observer& observer) {
  validate_duplex(pair, workload);
  Report report;
  const auto& sources = workload.transmit;
  std::array<Driver, 2> drivers = {{
      {sources[0], sources[1], workload.backpressure[0], report.ports[0]},
      {sources[1], sources[0], workload.backpressure[1], report.ports[1]}
  }};
  auto& platform = SimPlatform::instance();
  std::array<Sample, 2> samples;
  for (uint64_t cycle = 0; cycle < workload.deadline; ++cycle) {
    bool done = true;
    for (size_t i = 0; i < drivers.size(); ++i) {
      done &= drivers[i].drive(cycle, pair[i]);
    }
    if (done && !pair.busy() && platform.idle()) {
      if (!pair.balanced()) {
        throw std::logic_error("NoC credit conservation failure");
      }
      report.elapsed = cycle;
      return report;
    }
    for (size_t i = 0; i < drivers.size(); ++i) {
      samples[i].capture(pair[i]);
      drivers[i].observe(samples[i], pair[i].tx());
    }
    if (observer) {
      observer(cycle, samples);
    }
    platform.tick();
  }
  throw std::runtime_error("NoC workload exceeded its deadline");
}

} // namespace vortex::b2::noc
