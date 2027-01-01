// SPDX-License-Identifier: Apache-2.0
#include "commands.h"
#include "b2/secded.h"

namespace vortex::b2::hbm {

std::string_view Commands::next() {
  while (fields.next()) {
    if (++count_ > 1048576) {
      fields.fail("too many commands");
    }
    auto name = fields.field();
    if (name == "layout") {
      if (count_ != 1) {
        fields.fail("layout must be the first command");
      }
      geometry();
    } else if (name == "service") {
      if (service_) {
        fields.fail("repeated service configuration");
      }
      timing();
      service_ = true;
    } else if (name == "deadline") {
      if (deadline_) {
        fields.fail("repeated deadline");
      }
      deadline_ = fields.number<uint64_t>();
    } else if (name == "image" || name == "code") {
      auto beat = address();
      auto data = name == "image" ? encode(fields.bytes<Beat>()) : fields.bytes<Codeword>();
      config_.image.push_back({beat, data});
    } else if (name == "fault") {
      inject();
    } else {
      return name;
    }
  }
  return {};
}

void Commands::geometry() {
  auto& g = config_.geometry;
  g.channels = fields.number<uint32_t>();
  g.banks = fields.number<uint32_t>();
  g.groups = fields.number<uint32_t>();
  g.slots = fields.number<uint32_t>();
  g.row_bits = fields.number<uint32_t>();
  g.column_bits = fields.number<uint32_t>();
  g.generation_bits = fields.number<uint32_t>();
  g.tag_bits = fields.number<uint32_t>();
  layout_ = Layout(g);
  config_.timing.validate(g.banks);
}

void Commands::timing() {
  auto& timing = config_.service;
  timing.read = fields.number<uint32_t>();
  timing.write = fields.number<uint32_t>();
  timing.column_gap = fields.number<uint32_t>();
  timing.pending = fields.number<uint32_t>();
  timing.capacity = fields.number<uint32_t>();
  config_.depth = channel_capacity(fields.number<uint32_t>());
  auto zero_fill = fields.number<uint32_t>();
  if (zero_fill > 1) {
    fields.fail("zero-fill flag must be 0 or 1");
  }
  timing.zero_fill = zero_fill != 0;
  timing.validate();
}

uint64_t Commands::address() {
  return layout_.from_bytes(fields.number<uint64_t>());
}

void Commands::inject() {
  Fault fault{};
  fault.address = address();
  fault.skip = fields.number<uint64_t>();
  auto mode = fields.field();
  if (mode == "read") {
    fault.kind = Injection::read_error;
  } else if (mode == "write") {
    fault.kind = Injection::write_error;
  } else if (mode == "transient" || mode == "stored") {
    fault.kind = mode == "stored" ? Injection::cell_upset : Injection::read_upset;
    fault.flips = fields.bytes<Codeword>();
  } else {
    fields.fail("invalid fault kind");
  }
  config_.faults.push_back(fault);
}

Session::Session() {
  if (!SimPlatform::instance().initialize()) {
    throw std::runtime_error("could not start simulation");
  }
}

Session::~Session() {
  SimPlatform::instance().finalize();
}

} // namespace vortex::b2::hbm
