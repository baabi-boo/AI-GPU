// SPDX-License-Identifier: Apache-2.0
#include "trace.h"
#include "b2/records.h"

#include <sstream>

namespace vortex::b2::axi {

const char* decision_name(Decision status) {
  switch (status) {
  case Decision::installed:
    return "installed";
  case Decision::revoked:
    return "revoked";
  case Decision::geometry:
    return "geometry";
  case Decision::permissions:
    return "permissions";
  case Decision::conflict:
    return "conflict";
  }
  throw std::invalid_argument("unknown window decision");
}

const char* response_name(Response status) {
  switch (status) {
  case Response::okay:
    return "ok";
  case Response::slave:
    return "slave";
  case Response::decode:
    return "decode";
  }
  throw std::invalid_argument("unknown AXI response");
}

namespace {

const char* outcome_name(Outcome status) {
  constexpr std::array<const char*, 8> names = {{
      "ok", "no_window", "outside", "permission",
      "operation", "media", "protocol", "malformed"
  }};
  return names.at(static_cast<size_t>(status));
}

class Row {
public:
  Row(std::ostream& output, uint64_t cycle)
      : output_(output)
      , cycle_(cycle) {}

  void control(const Management& input, const Control& output) {
    if (input.proposal) {
      const auto& packet = *input.proposal;
      const auto& request = packet.proposal;
      const auto& grant = request.grant;
      prefix(packet.target, "config", output.ready);
      output_ << unsigned(request.tag) << ',' << grant.begin << ',' << grant.end
              << ",,,," << grant.enable << grant.read << grant.write << ",,\n";
    }
    if (output.response) {
      auto& reply = *output.response;
      prefix(reply.target, "receipt", input.accept);
      output_ << unsigned(reply.receipt.tag) << ",,,,,," << decision_name(reply.receipt.status)
              << ",,\n";
    }
  }

  void port(size_t index, const Offer& input, const DrainOutput& output) {
    auto& bus = output.host;
    if (input.write) {
      header(index, "aw", bus.write_ready, *input.write);
    }
    if (input.data) {
      auto& value = *input.data;
      prefix(index, "w", bus.data_ready);
      output_ << ",,,," << value.strobe << ',' << value.last << ",,,"
              << hex_bytes(value.data) << '\n';
    }
    if (bus.write) {
      prefix(index, "b", input.accept_write);
      output_ << unsigned(bus.write->id) << ",,,,,," << response_name(bus.write->status)
              << ",,\n";
    }
    if (input.read) {
      header(index, "ar", bus.read_ready, *input.read);
    }
    if (bus.read) {
      prefix(index, "r", input.accept_read);
      output_ << unsigned(bus.read->id) << ",,,,," << bus.read->last << ','
              << response_name(bus.read->status) << ",," << hex_bytes(bus.read->data) << '\n';
    }
    if (output.delivery) {
      auto& delivery = *output.delivery;
      prefix(index, delivery.result.kind == Kind::write ? "window_write" : "window_read", true);
      output_ << delivery.result.tag << ",,,,,," << outcome_name(delivery.status)
              << ',' << delivery.result.corrected << ",\n";
    }
  }

private:
  void prefix(size_t port, const char* stream, bool accepted) {
    output_ << cycle_ << ',' << port << ',' << stream << ',' << accepted << ',';
  }

  void header(size_t port, const char* stream, bool accepted, const Header& h) {
    prefix(port, stream, accepted);
    output_ << unsigned(h.id) << ',' << h.address << ",," << h.beats() << ",,,"
            << response_name(h.status()) << ",,\n";
  }

  std::ostream& output_;
  uint64_t cycle_;
};

} // namespace

Trace::Trace(std::ostream& output)
    : output_(output) {
  const char header[] = "cycle,port,event,transfer,id,address,end,beats,strobe,last,status,corrected,bytes\n";
  if (!output_.write(header, sizeof(header) - 1)) {
    throw std::runtime_error("could not begin AXI trace");
  }
}

void Trace::operator()(const Sample& sample) {
  uint64_t cycle = sample.native.cycle;
  if (previous_ && (*previous_ == UINT64_MAX || *previous_ + 1 != cycle)) {
    throw std::invalid_argument("nonconsecutive AXI trace");
  }
  std::ostringstream buffer;
  Row row(buffer, cycle);
  row.control(sample.input.control, sample.output.control);
  for (size_t i = 0; i < endpoints; ++i) {
    row.port(i, sample.input.ports[i], sample.output.ports[i]);
  }
  std::string text = buffer.str();
  if (!buffer || !output_.write(text.data(), text.size())) {
    throw std::runtime_error("could not write AXI trace");
  }
  previous_ = cycle;
}

} // namespace vortex::b2::axi
