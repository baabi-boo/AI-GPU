// SPDX-License-Identifier: Apache-2.0
#include "experiment.h"
#include "b2/records.h"

#include <iostream>
#include <string_view>

namespace vortex::b2::noc {

namespace {

constexpr size_t record_limit = 1u << 20;

Direction direction(Records& input) {
  unsigned value = input.number<uint32_t>();
  if (value >= directions) {
    input.fail("port must be 0 through 4");
  }
  return static_cast<Direction>(value);
}

bool bit(Records& input) {
  unsigned value = input.number<uint8_t>();
  if (value > 1) {
    input.fail("expected a Boolean");
  }
  return value;
}

Location location(Records& input) {
  if (!input.next() || input.field() != "router") {
    input.fail("first record must select router geometry and location");
  }
  auto width = input.number<uint32_t>();
  auto height = input.number<uint32_t>();
  auto node = input.number<uint32_t>();
  auto depth = input.number<uint32_t>();
  input.finish();
  return Location(Geometry(width, height, depth), node);
}

void policy(Records& input, Experiment& traffic) {
  for (auto& weight : traffic.policy.weight) {
    weight = input.number<uint8_t>();
  }
  traffic.policy.boost = input.number<uint8_t>();
  traffic.policy.starvation = input.number<uint16_t>();
  traffic.policy.strict = bit(input);
  traffic.escape = bit(input);
  traffic.policy.pack();
}

void inject(Records& input, Experiment& traffic) {
  ScheduledFlit entry;
  entry.release = input.number<uint64_t>();
  auto port = direction(input);
  auto body = input.number<uint64_t>();
  auto parity = input.number<uint8_t>();
  entry.data.header = Header::unpack(body, parity);
  entry.data.parity = input.number<uint8_t>();
  entry.data.payload = input.bytes<Block>();
  auto& stream = traffic.sources[number(port)];
  if (stream.size() >= record_limit) {
    input.fail("too many input flits");
  }
  stream.push_back(entry);
}

void append(Records& input, Experiment& traffic, const Geometry& geometry) {
  Segment item;
  item.release = input.number<uint64_t>();
  auto port = direction(input);
  auto& header = item.identity;
  header.network = static_cast<Network>(input.number<uint8_t>());
  header.quality = static_cast<Quality>(input.number<uint8_t>());
  header.source = geometry.point(input.number<uint32_t>());
  header.destination = geometry.point(input.number<uint32_t>());
  header.id = input.number<uint8_t>();
  header.receivers = input.number<uint16_t>();
  if (header.receivers) {
    if (header.receivers >> geometry.size() || header.network == Network::escape) {
      input.fail("invalid multicast targets or virtual network");
    }
    header.multicast = true;
    header.route = Route::multicast;
  } else if (header.network == Network::escape) {
    header.route = Route::escape;
  }
  item.length = input.number<uint32_t>();
  item.interval = input.number<uint32_t>();
  item.payload = input.bytes<Block>();
  traffic.append(port, item);
}

Experiment parse(Records& input, const Geometry& geometry) {
  Experiment traffic;
  Compass<bool> fixed{};
  bool configured = false;
  bool bounded = false;
  bool isolated = false;
  while (input.next()) {
    auto command = input.field();
    if (command == "policy" && !configured) {
      policy(input, traffic);
      configured = true;
    } else if (command == "deadline" && !bounded) {
      traffic.deadline = input.number<uint64_t>();
      bounded = true;
    } else if (command == "isolate" && !isolated) {
      traffic.isolate_multicast = bit(input);
      isolated = true;
    } else if (command == "hold") {
      auto p = number(direction(input));
      if (traffic.holds[p].size() >= record_limit) {
        input.fail("too many output holds");
      }
      auto first = input.number<uint64_t>();
      traffic.holds[p].push_back({first, input.number<uint64_t>()});
    } else if (command == "delay") {
      auto p = number(direction(input));
      if (fixed[p]) {
        input.fail("duplicate delay for this port");
      }
      fixed[p] = true;
      traffic.delay[p] = input.number<uint32_t>();
    } else if (command == "raw") {
      inject(input, traffic);
    } else if (command == "packet") {
      append(input, traffic, geometry);
    } else {
      input.fail("unknown or duplicate router control");
    }
    input.finish();
  }
  return traffic;
}

uint32_t busy(const Grid<bool>& bits) {
  uint32_t mask = 0;
  for (size_t p = 0; p < directions; ++p) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      if (bits[p][v]) {
        mask |= uint32_t{1} << (p * virtual_channels + v);
      }
    }
  }
  return mask;
}

class Recorder {
public:
  Recorder(std::ostream& output, bool verbose)
      : output_(output)
      , verbose_(verbose) {
    output_ << "edge,kind,port,credits,header,header_ecc,data_ecc,payload\n";
  }

  void operator()(uint64_t cycle, const Arrivals& input, const RouterSignals& output,
                  const Dispatch& event) {
    for (size_t p = 0; p < directions; ++p) {
      write(cycle, "input", p, input.packets[p], input.refunds[p]);
      write(cycle, "output", p, output.flits[p], output.refunds[p]);
      if (verbose_) {
        write(cycle, "launch", p, event.launched[p], 0);
      }
    }
    if (verbose_) {
      const auto& counts = output.performance;
      std::cerr << "edge " << cycle << " busy=0x" << std::hex << busy(output.occupied)
                << " complete=0x" << busy(event.completed) << std::dec
                << " allocate=" << event.channels.count
                << " fork=" << unsigned(event.multicast.launched)
                << " alert=" << output.alert << " routed=" << counts.routed
                << " stalls=" << counts.stalls << " allocation_conflicts=" << counts.allocation_conflicts
                << " switch_conflicts=" << counts.switch_conflicts << "\n";
    }
    if (!output_) {
      throw std::runtime_error("router replay output failed");
    }
  }

private:
  void write(uint64_t cycle, const char* kind, size_t port, const Link& link, uint8_t credits) {
    if (!link && !credits) {
      return;
    }
    output_ << cycle << ',' << kind << ',' << port << ',' << unsigned(credits) << ',';
    if (link) {
      output_ << "0x" << std::hex << link->header.body() << std::dec
              << ',' << unsigned(link->header.parity) << ',' << unsigned(link->parity)
              << ',' << hex_bytes(link->payload);
    } else {
      output_ << ",,,";
    }
    output_ << '\n';
  }

  std::ostream& output_;
  bool verbose_;
};

void summary(const Outcome& outcome) {
  for (size_t p = 0; p < directions; ++p) {
    const auto& port = outcome.ports[p];
    std::cerr << "port " << p << " accepted=" << port.accepted << " delayed=" << port.delayed
              << " inhibited=" << port.inhibited << " received=" << port.received
              << " withheld=" << port.withheld << "\n";
  }
  std::cerr << "isolated=" << outcome.isolated << " waiting=" << outcome.waiting_for_idle
            << " exclusive=" << outcome.exclusive_cycles << "\n";
  const auto& p = outcome.pending;
  std::cerr << "pending buffered=" << p.buffered << " active=" << p.active
            << " credits=" << p.credits_owed << " returns=" << p.due_returns
            << " leases=" << p.held_outputs << " outputs=" << p.queued_outputs << "\n";
  const auto& c = outcome.final;
  std::cerr << "totals injected=" << c.injected << " ejected=" << c.ejected
            << " routed=" << c.routed << " stalls=" << c.stalls
            << " allocation_conflicts=" << c.allocation_conflicts
            << " switch_conflicts=" << c.switch_conflicts
            << " branches=" << c.branches << " ce=" << c.correctable
            << " ue=" << c.uncorrectable << " watchdog=" << c.watchdog << "\n";
  std::cerr << "cycles=" << outcome.cycles << " alerts=" << outcome.alerts
            << " drained=" << outcome.drained;
  if (outcome.first_fault) {
    std::cerr << " fault=" << *outcome.first_fault;
  }
  std::cerr << "\n";
}

} // namespace

int replay(std::istream& stream, bool trace) {
  Records input(stream);
  Router router(location(input));
  auto traffic = parse(input, router.location().geometry());
  traffic.validate();
  auto outcome = run(router, traffic, Recorder(std::cout, trace));
  summary(outcome);
  if (!std::cout.flush()) {
    throw std::runtime_error("router replay output failed");
  }
  return outcome.drained && !outcome.first_fault ? 0 : 2;
}

} // namespace vortex::b2::noc

int main(int argc, char** argv) {
  if (argc > 2 || (argc == 2 && std::string_view(argv[1]) != "--trace")) {
    std::cerr << "usage: router_replay [--trace] < traffic\n";
    return 1;
  }
  try {
    return vortex::b2::noc::replay(std::cin, argc == 2);
  } catch (const std::exception& error) {
    std::cerr << "router_replay: " << error.what() << "\n";
    return 1;
  }
}
