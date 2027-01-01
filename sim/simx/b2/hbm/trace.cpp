// SPDX-License-Identifier: Apache-2.0
#include "experiment.h"
#include "b2/records.h"

#include <limits>
#include <stdexcept>
#include <string>

namespace vortex::b2::hbm {

namespace {

const char* operation(Operation op) {
  switch (op) {
  case Operation::activate:
    return "activate";
  case Operation::precharge:
    return "precharge";
  case Operation::refresh:
    return "refresh";
  case Operation::read:
    return "read";
  case Operation::write:
    return "write";
  }
  throw std::invalid_argument("unknown HBM command in trace");
}

const char* admission(Admission status) {
  switch (status) {
  case Admission::ready:
    return "ready";
  case Admission::duplicate:
    return "duplicate";
  case Admission::full:
    return "full";
  }
  throw std::invalid_argument("unknown HBM admission in trace");
}

// String fields avoid inheriting caller-selected integer formatting.
void row(std::ostream& stream, uint64_t cycle, const char* event,
         const std::string& port, bool transferred, const char* kind,
         const std::string& tag, const std::string& address,
         const std::optional<Location>& location, const char* status,
         const std::string& payload) {
  std::string line = std::to_string(cycle) + "," + event + "," + port;
  line += transferred ? ",1," : ",0,";
  line += std::string(kind) + "," + tag + "," + address + ",";
  if (location) {
    line += std::to_string(location->bank) + "," + std::to_string(location->row)
          + "," + std::to_string(location->column);
  } else {
    line += ",,";
  }
  line += std::string(",") + status + "," + payload + "\n";
  stream.write(line.data(), line.size());
}

} // namespace

Trace::Trace(std::ostream& output)
    : output_(output) {
  const char header[] = "cycle,event,channel,transfer,kind,identity,beat,bank,row,column,status,bytes\n";
  if (!output_.write(header, sizeof(header) - 1)) {
    throw std::runtime_error("could not begin HBM trace");
  }
}

void Trace::request(const Sample& sample) {
  if (sample.request) {
    const auto& entry = *sample.request;
    row(output_, sample.cycle, "request", "", sample.admission == Admission::ready,
        entry.write ? "write" : "read", std::to_string(entry.tag), std::to_string(entry.address),
        {}, admission(sample.admission), entry.write ? hex_bytes(entry.data) : "");
  }
}

void Trace::response(const Sample& sample) {
  if (sample.response) {
    const auto& entry = *sample.response;
    row(output_, sample.cycle, "response", "", sample.response_ready,
        entry.write ? "write" : "read", std::to_string(entry.tag), "", {},
        entry.error ? "error" : entry.corrected ? "corrected" : "ok", hex_bytes(entry.data));
  }
}

void Trace::physical(uint64_t cycle, size_t index, const Signals& port) {
  if (port.command) {
    const auto& entry = *port.command;
    row(output_, cycle, "command", std::to_string(index), port.input.ready,
        operation(entry.op), transfers_data(entry.op) ? std::to_string(entry.token) : "",
        "", entry.location, "", entry.op == Operation::write ? hex_bytes(entry.payload) : "");
  }
  if (port.input.completion) {
    const auto& entry = *port.input.completion;
    row(output_, cycle, "completion", std::to_string(index), true, "",
        std::to_string(entry.token), "", {}, entry.error ? "error" : "ok", hex_bytes(entry.payload));
  }
}

void Trace::status(uint64_t cycle, size_t index, const Signals& port) {
  uint8_t current = (port.protocol_fault ? 1 : 0) | (port.overdue ? 2 : 0);
  uint8_t changes = current ^ flags_[index];
  if (changes & 1) {
    row(output_, cycle, "fault", std::to_string(index), false, "protocol",
        "", "", {}, port.protocol_fault ? "set" : "clear", "");
  }
  if (changes & 2) {
    row(output_, cycle, "fault", std::to_string(index), false, "refresh",
        "", "", {}, port.overdue ? "set" : "clear", "");
  }
  flags_[index] = current;
}

void Trace::operator()(const Sample& sample) {
  process(sample, false);
}

void Trace::finish(const Device& device) {
  finish(device.view());
}

void Trace::finish(const Controller& model) {
  Sample sample;
  sample.cycle = model.stats().cycles;
  sample.channels.resize(model.layout().geometry().channels);
  for (uint32_t c = 0; c < sample.channels.size(); ++c) {
    sample.channels[c].protocol_fault = model.protocol_fault(c);
    sample.channels[c].overdue = model.refresh_overdue(c);
  }
  process(sample, true);
}

void Trace::process(const Sample& sample, bool terminal) {
  if (finished_) {
    throw std::logic_error("HBM trace already finalized");
  }
  if (sample.channels.empty()) {
    throw std::invalid_argument("HBM trace sample without channels");
  }
  if (previous_) {
    if (*previous_ == std::numeric_limits<uint64_t>::max() || *previous_ + 1 != sample.cycle
        || flags_.size() != sample.channels.size()) {
      throw std::invalid_argument("nonconsecutive HBM trace samples");
    }
  } else {
    flags_.resize(sample.channels.size());
  }
  if (!terminal) {
    request(sample);
    response(sample);
  }
  for (size_t c = 0; c < flags_.size(); ++c) {
    if (!terminal) {
      physical(sample.cycle, c, sample.channels[c]);
    }
    status(sample.cycle, c, sample.channels[c]);
  }
  if (!output_) {
    throw std::runtime_error("could not write HBM trace");
  }
  previous_ = sample.cycle;
  finished_ = terminal;
}

} // namespace vortex::b2::hbm
