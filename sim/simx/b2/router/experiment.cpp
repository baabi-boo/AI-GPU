// SPDX-License-Identifier: Apache-2.0
#include "experiment.h"
#include "b2/noc/protection.h"

#include <limits>

namespace vortex::b2::noc {

namespace {

constexpr size_t per_port_limit = 1u << 20;

void validate_flit(const Flit& flit) {
  flit.header.body();
  if (number(flit.header.network) >= virtual_channels) {
    throw std::out_of_range("a traffic source requires an assigned virtual channel");
  }
}

void framing(const std::vector<ScheduledFlit>& source) {
  const Header* open = nullptr;
  uint32_t length = 0;
  for (const auto& record : source) {
    auto& h = record.data.header;
    if (open) {
      if (h.starts() || h.network != open->network || h.source != open->source
          || h.destination != open->destination || h.die != open->die || h.id != open->id
          || h.route != open->route || h.multicast != open->multicast
          || h.receivers != open->receivers || h.sequence != ((open->sequence + length) & 15)
          || length >= max_packet) {
        throw std::invalid_argument("multicast isolation requires contiguous framed packets");
      }
    } else if (!h.starts()) {
      throw std::invalid_argument("missing packet head for multicast isolation");
    } else {
      open = &h;
      length = 0;
    }
    ++length;
    if (h.ends()) {
      open = nullptr;
    }
  }
  if (open) {
    throw std::invalid_argument("missing packet tail for multicast isolation");
  }
}

class Endpoint {
public:
  Endpoint(size_t port, const Geometry& geometry, const Experiment& setup)
      : source_(setup.sources[port])
      , holds_(setup.holds[port])
      , delay_(setup.delay[port]) {
    for (auto& queue : delayed_) {
      queue = RingQueue<uint64_t>(geometry.depth());
    }
  }

  bool finished() const {
    return cursor_ == source_.size() && owed_ == 0;
  }

  const Flit* offer(uint64_t tick) const {
    if (cursor_ == source_.size() || source_[cursor_].release > tick) {
      return nullptr;
    }
    return &source_[cursor_].data;
  }

  Link send(uint64_t tick, const Channels<Pool>& balances, PortEvents& activity, bool blocked) {
    auto next = offer(tick);
    if (!next) {
      return {};
    }
    if (balances[number(next->header.network)].empty()) {
      ++activity.delayed;
      return {};
    }
    if (blocked) {
      ++activity.inhibited;
      return {};
    }
    ++cursor_;
    ++activity.accepted;
    return *next;
  }

  uint8_t drain(uint64_t tick, const Link& next, PortEvents& activity) {
    while (pause_ < holds_.size() && holds_[pause_].end <= tick) {
      ++pause_;
    }
    bool hold = pause_ < holds_.size() && holds_[pause_].first <= tick;
    uint8_t refunds = 0;
    for (size_t v = 0; v < virtual_channels; ++v) {
      auto& queue = delayed_[v];
      if (queue.empty() || queue.front() > tick) {
        continue;
      }
      if (hold) {
        ++activity.withheld;
      } else {
        queue.pop();
        --owed_;
        refunds |= 1u << v;
      }
    }
    if (next) {
      auto v = number(next->header.network);
      if (v >= virtual_channels || delayed_[v].full()) {
        throw std::runtime_error("downstream credit contract violated");
      }
      delayed_[v].push(tick + delay_);
      ++owed_;
      ++activity.received;
    }
    return refunds;
  }

private:
  const std::vector<ScheduledFlit>& source_;
  const std::vector<Inhibit>& holds_;
  uint32_t delay_;
  size_t cursor_ = 0;
  size_t pause_ = 0;
  Channels<RingQueue<uint64_t>> delayed_;
  size_t owed_ = 0;
};

/// Admission is applied before offering any physical inputs. Once a
/// multicast reaches the front, finish feeding existing packets and
/// drain every downstream lease before issuing that multicast alone.
class Admission {
public:
  Stalls blocked(const Compass<Endpoint>& endpoints, bool idle, Outcome& report) {
    Stalls stop{};
    if (exclusive_ && idle) {
      exclusive_.reset();
    }
    if (exclusive_) {
      ++report.exclusive_cycles;
      stop.fill(true);
      auto offer = endpoints[*exclusive_].offer(report.cycles);
      if (offer && !offer->header.starts()) {
        stop[*exclusive_] = false;
      }
      return stop;
    }

    auto selected = multicast(endpoints, report.cycles);
    if (!selected) {
      return stop;
    }
    if (idle) {
      exclusive_ = selected;
      cursor_ = (*selected + 1) % directions;
      stop.fill(true);
      stop[*selected] = false;
      ++report.exclusive_cycles;
      ++report.isolated;
    } else {
      ++report.waiting_for_idle;
      for (size_t p = 0; p < directions; ++p) {
        auto offer = endpoints[p].offer(report.cycles);
        stop[p] = offer && offer->header.starts();
      }
    }
    return stop;
  }

private:
  std::optional<size_t> multicast(const Compass<Endpoint>& endpoints, uint64_t cycle) const {
    for (size_t i = 0; i < directions; ++i) {
      size_t p = (cursor_ + i) % directions;
      auto offer = endpoints[p].offer(cycle);
      if (offer && offer->header.starts() && offer->header.multicast) {
        return p;
      }
    }
    return {};
  }

  size_t cursor_ = 0;
  std::optional<size_t> exclusive_;
};

class Driver {
public:
  Driver(const Geometry& geometry, const Experiment& setup)
      : endpoints_{{Endpoint(0, geometry, setup),
                    Endpoint(1, geometry, setup),
                    Endpoint(2, geometry, setup),
                    Endpoint(3, geometry, setup),
                    Endpoint(4, geometry, setup)}}
      , upstream_(geometry)
      , isolate_(setup.isolate_multicast) {}

  bool finished() const {
    for (auto& endpoint : endpoints_) {
      if (!endpoint.finished()) {
        return false;
      }
    }
    return upstream_.state().balanced;
  }

  void drive(Arrivals& input, const RouterSignals& output, bool busy, Outcome& report) {
    Transfers deliveries;
    Stalls stop{};
    if (isolate_) {
      bool idle = !busy && upstream_.state().balanced;
      stop = admission_.blocked(endpoints_, idle, report);
    }
    for (size_t p = 0; p < directions; ++p) {
      auto& port = endpoints_[p];
      auto& activity = report.ports[p];
      input.packets[p] = port.send(report.cycles, upstream_.state().pools[p], activity, stop[p]);
      if (input.packets[p]) {
        deliveries.sent[p] = input.packets[p]->header.network;
      }
      deliveries.returns[p] = output.refunds[p];
      input.refunds[p] = port.drain(report.cycles, output.flits[p], activity);
    }
    upstream_.advance(deliveries);
    for (const auto& port : upstream_.state().pools) {
      for (const auto& pool : port) {
        if (pool.fault) {
          throw std::runtime_error("invalid credit return to upstream source");
        }
      }
    }
  }

private:
  Compass<Endpoint> endpoints_;
  Credits upstream_;
  bool isolate_;
  Admission admission_;
};

} // namespace

void Experiment::append(Direction input, const Segment& packet) {
  auto& stream = sources.at(number(input));
  if (!packet.length || packet.length > max_packet || packet.length + stream.size() > per_port_limit) {
    throw std::invalid_argument("invalid router segment length or excessive traffic");
  }
  uint64_t span = uint64_t{packet.length - 1} * packet.interval;
  if (!packet.interval || span > std::numeric_limits<uint64_t>::max() - packet.release
      || (!stream.empty() && stream.back().release > packet.release)) {
    throw std::invalid_argument("invalid router segment spacing or release order");
  }
  packet.identity.body();
  if (number(packet.identity.network) >= virtual_channels) {
    throw std::out_of_range("a segment requires a legal virtual channel");
  }
  auto header = packet.identity;
  for (uint32_t i = 0; i < packet.length; ++i) {
    header.form = Form::body;
    if (packet.length == 1) {
      header.form = Form::single;
    } else if (!i) {
      header.form = Form::head;
    } else if (i == packet.length - 1) {
      header.form = Form::tail;
    }
    uint64_t release = packet.release + uint64_t{i} * packet.interval;
    Flit value{header, packet.payload, 0};
    stream.push_back({release, encode(value).flit});
    header.sequence = (header.sequence + 1) & 15;
  }
}

size_t Experiment::validate() const {
  if (!deadline || deadline > (uint64_t{1} << 32)) {
    throw std::invalid_argument("invalid router experiment cycle budget");
  }
  policy.pack();
  size_t count = 0;
  for (size_t p = 0; p < directions; ++p) {
    if (!delay[p] || sources[p].size() > per_port_limit || holds[p].size() > per_port_limit) {
      throw std::invalid_argument("invalid NoC delay or record count");
    }
    if (isolate_multicast) {
      framing(sources[p]);
    }
    uint64_t last = 0;
    for (const auto& item : sources[p]) {
      if (item.release < last || item.release >= deadline) {
        throw std::invalid_argument("invalid router flit release cycle");
      }
      validate_flit(item.data);
      last = item.release;
      ++count;
    }
    last = 0;
    for (auto interval : holds[p]) {
      if (interval.first >= interval.end || interval.first < last || interval.end > deadline) {
        throw std::invalid_argument("invalid or overlapping NoC hold interval");
      }
      last = interval.end;
    }
  }
  return count;
}

Outcome run(Router& router, const Experiment& experiment, const RouterObserver& observer) {
  experiment.validate();
  Driver driver(router.location().geometry(), experiment);
  router.reset(experiment.policy);
  Arrivals input;
  input.policy = experiment.policy;
  input.escape = experiment.escape;
  Outcome report;
  while (report.cycles < experiment.deadline && (!driver.finished() || router.busy())) {
    auto output = router.signals();
    report.alerts += output.alert;
    driver.drive(input, output, experiment.isolate_multicast && router.busy(), report);
    auto event = router.advance(input);
    if (observer) {
      observer(report.cycles, input, output, event);
    }
    if (!report.first_fault && (router.intake().fault() || router.crossbar().counters().fault()
                                || router.latch().output().fault())) {
      report.first_fault = report.cycles;
    }
    ++report.cycles;
  }
  report.drained = driver.finished() && !router.busy();
  report.pending = router.balance();
  report.final = router.performance();
  return report;
}

} // namespace vortex::b2::noc
